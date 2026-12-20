# 模型显性可视化计划与静态 SVG 图解

> 状态：ACTIVE（2026-12-19，#1017；2026-12-20 按 #1026 接入验收调整）。范围与验收以 issue #1026 为准；本文件只固定当前合同边界。

## 1. 模型显性决定可视化

讲解模型响应必须显性给出 `visualization` 计划，而不是由代码按主题名词套固定枚举：

```json
{
  "visualization": {
    "needed": true,
    "type": "inline_svg",
    "medium": "inline_svg",
    "genre": "树/层级关系图",
    "rationale": "节点连线比纯文字更清楚。",
    "learningIntent": "看懂父子结点关系。"
  }
}
```

- `needed` 是布尔值；`type` 与 `medium` 至少给一个，服务端规范化后两者都写入。
- `genre`（表达类型）、`rationale`（理由）、`learningIntent`（学习意图）都必须是非空有界字符串。
- 生成侧提示词（材料/无线程材料、普通/短答、steps-only 重试与通用场景）都强制顶层
  `visualization` 字段，并在输出形状中同时列出 `visualization` 与顶层 `svg` 选项。
  是否画图由模型根据学习目标、内容难度和读者需要显性决定，不按主题关键词路由到固定图形
  模板：模型可以返回 `needed=false` 并写明理由（例如纯定义、一句话结论或文字已足够），
  此时不得返回 `svg`/`scene`，可用 `static_card + steps` 或文字讲解；需要图解时返回
  `needed=true` 并提供一种受支持载荷。提示词明确区分“禁止可执行脚本/外部资源/普通
  HTML/CSS/JS 演示”与“允许静态自包含内联 SVG”，避免旧禁令与 SVG 冲突。
- 新回答还需顶层 `textAlternative`（<=400 字的轻量纯文字替代，覆盖图解/演示的关键概念）；
  缺失或空白的旧响应保持只读兼容，但解析诊断会记录 `textAlternative` 缺失和完整性未达标。
  `backend/app/services/explainer_fallback.py` 把文本替代投影到 `document.fallbackBlocks`
  的可读 markdown 块，并在解析结果中给出 `fallbackComplete` / `fallbackRecall` /
  `fallbackMissingConcepts` / `fallbackDiagnostic`；完整性门槛为语义概念召回 >=0.9。
  纯定义 `needed=false` 且无视觉载荷时，summary/steps 本身即可作为文字替代。
- 计划由 `backend/app/services/explainer_visualization_plan.py` 校验与读取，写入
  `interactive_html` 工件的 `document.visualization`，经 `GET /api/artifacts/{id}` 与
  `GET /api/artifacts/explainers` 原样投影回查；前端 `decodeExplainerArtifact` 解码到
  `artifact.visualization`。旧工件没有该字段时投影为 `null`。
- `needed=false` 时模型不得同时返回 `svg` 或 `scene`。
- 新回答若带显性计划还必须与载荷一致：`needed=true` 至少要有 `svg`、`scene` 或
  `mechanism`/`param` `demo` 之一（存在但畸形的 `mechanism`/`param` demo 视为可降级载荷），
  只有 steps 会被拒绝；`needed=false` 带 `svg`/`scene` 会被拒绝。无 `visualization` 的旧
  响应/旧工件继续只读兼容。
- 降级与重试策略由 `backend/app/services/explainer_retry.py` 统一判定：安全拒绝/降级
  （`svg:rejected`、`scene:<code>`、畸形 demo）永不触发第二次模型调用；降级结果文本替代完整时
  直接接受；仅 `INVALID_MODEL_RESPONSE` 协议错误、Provider 拒绝或健康视觉载荷缺少文本替代时
  整个调用链最多重试一次（协议重试后不再叠加文本替代重试），重试原因记录为 `fallbackRetryReason`，重试后降级则写入 `demoFallbackReason`
  （`retry:*`），且始终只持久化单个工件。
- 载荷安全校验失败（例如非法 SVG 标签/属性/外链/注释）不写入危险 HTML，而是安全降级为
  文字讲解（`demoShape: "steps"`、`demoFallbackReason: "svg:rejected"`，不保留 SVG 载荷和
  自相矛盾的 `needed=true` 计划）；`mechanism`/`param` demo 存在但契约校验失败（如参与者
  不足、缺 `family`、参数越界、`domain` 反转）降级为文字讲解，保留 `summaryMarkdown` 与
  可用 steps（无 steps 时落到 summary 文字卡），保留 `mechanism:<code>` / `param:<code>`
  原因码，并同样不保留自相矛盾的 `needed=true` 计划。计划字段/长度/一致性等协议错误仍返回
  `INVALID_MODEL_RESPONSE`，不写库。

## 2. 静态自包含 SVG

模型判断需要静态图解时可直接返回单个内联 SVG 顶层字段 `svg`，同时必须带
`needed=true` 的 `visualization` 计划；不按主题关键词强制选择 SVG。

安全边界：

- 后端在包装前由 `backend/app/services/explainer_svg_visualization.py` 按严格 allowlist
  校验并规范化：只允许静态 SVG 标签（`svg/g/rect/circle/ellipse/line/polyline/polygon/path/text/tspan/title/desc`）
  与安全呈现属性，必须给出 `viewBox`（或数值 `width`/`height`）。持久化的第二道 HTML 校验
  复用同一 `SVG_ALLOWED_TAGS`/`SVG_ALLOWED_ATTRS`，因此 `<g>` 等 SVG 容器可携带
  `font-size`、`text-anchor`、`font-family`、`fill` 等继承呈现属性而不被重复白名单拒绝。
- 拒绝 `<script>`、`<foreignObject>`、`on*` 事件属性、`href`/`xlink:href`、`style` 属性、
  `url(`、`javascript:`、`data:`、`http(s)://` 外链、图片/字体/网络资源、DOCTYPE、注释与 XML 声明；
  不引入外部 CDN 或网络访问。
- 校验后的 SVG 由后端套入固定受信外壳：固定 CSP、固定冻结样式（与既有讲解 iframe 同一份
  `trusted_style()`）、固定高度上报与笔记快照桥脚本（`SVG_VISUALIZATION_SCRIPT`）；
  模型不写外壳、样式、CSP 或脚本。
- 渲染复用既有 `ExplainerSandboxFrame`，iframe 固定 `sandbox="allow-scripts"`（无
  `allow-same-origin`），消息只允许发给父窗且只接受既有 `zhifan:explainer-height`、
  `zhifan:explainer-snapshot`、`zhifan:explainer:snapshot`、`zhifan:explainer:request-snapshot`
  类型；线程页与工作区按同一解码与沙箱规范展示。

## 3. 兼容与非范围

- 旧七种形态（`steps/mechanism/param/process/trace/relation/vector`）与无 `visualization`
  的旧响应、旧缓存工件继续只读兼容；新 SVG 形态记为 `demoShape: "svg"`。声明式通用场景
  （`scene.kind`：`process/trace/relation/vector/tree`）与 `mechanism`/`param` demo 仍由各自
  的显性合同解析；新增 `tree` 用于层级/树结构（`nodes` 2..12、`edges` 0..24，确定性分层
  布局并渲染为受信静态 SVG），按主题关键词硬编码映射仍被禁止。
- 本票不实现模型生成的交互式 HTML/CSS/JS、动画或网络能力（留给 #1018）；
  不放宽 sandbox、不给生成内容宿主 API、不给外部 CDN/网络；不改旧工件数据与 #1015 围栏规则。
- #1019 才收敛/退场旧默认响应路径。
- 分支 `feat/1026-model-visualization` 复用 #1017 候选
  （`feat/1017-model-svg-visualization`）的可视化计划、SVG 白名单/受信外壳与前后端测试，
  并按 #1026 验收移除主题关键词硬路由、补充非法 SVG 载荷降级为文字讲解。
- 真实模型调用、真实 Provider 与真实桌面验收：`NOT RUN`（本票无模型调用预算）。

## 4. 证据入口

- 后端契约与安全测试：`backend/tests/test_explainer_svg_visualization.py`
- 文本替代与 fallback 完整性门槛：`backend/tests/test_explainer_fallback.py`
- 降级接受与一次重试策略：`backend/tests/test_explainer_retry.py`
- L3 可视化评测入口与预算门禁：`backend/tests/test_visualization_l3_eval.py`
  （计划入口 `scripts/ci/visualization-l3-eval.py --plan`，默认 `NOT RUN`）
- 层级树通用场景：`backend/tests/test_explainer_generic_tree.py`
- 既有兼容与渲染测试：`backend/tests/test_interactive_explainer.py`、
  `backend/tests/test_interactive_explainer_generic_service.py`、
  `backend/tests/test_explainer_generic_contract.py`、
  `backend/tests/test_explainer_generic_document.py`、
  `backend/tests/test_explainer_generic_render.py`
- 前端解码与两处渲染测试：`frontend/src/lib/workspace/explainer-artifact.test.ts`、
  `frontend/src/components/study-thread/ThreadExplainPane.test.tsx`、
  `frontend/src/components/workspace-host/ExplainerView.test.tsx`
