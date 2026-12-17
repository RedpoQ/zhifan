# ADR：A11 12 题实测归档与 B04 可视化路线选型

- **状态：ACCEPTED（已裁决/已采纳，2026-12-17）**
- 决策日期：2026-12-17
- 决策者：产品负责人（用户在 2026-12-17 对话中确认「都按照建议来吧」）
- 授权范围：产品路线与实测归档记录。**本 ADR 不是 B04/B05 架构开发授权，也不修改业务代码、测试、schema、依赖或冻结工作簿。**
- 受影响文档：[文档地图](../README.md)、[PRD](../PRD.md)、[CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)、[ACTIVE_DEVELOPMENT_ROADMAP](../ACTIVE_DEVELOPMENT_ROADMAP.md)、[EXPLAINER_HTML_EXPORT](../EXPLAINER_HTML_EXPORT.md)
- 不受影响：GitHub Issue #876 状态（保持 OPEN，由 Root/用户决定）、业务代码、数据、冻结 V4 工作簿

---

## 1. 背景

冻结的《知返整体开发计划 V4》在 A11「同图修改、状态与回看」要求：末期实测对标页 12 题并记录路线裁决；在 B04「可视化对标分批实施」前必须核对 A11 实测与选型记录。A11 功能 PR #877 已合并；随后在 2026-12-17 完成首轮真实 MyGo 隔离实测，暴露的问题已拆成 #884（前端面板 UI/UX）、#885（受限模板局部 bug）与 #886（受限模板能力缺口）并分别由 PR #887、#888、#892 合并修复（基线 `ae885b3a` 已包含三者）。本 ADR 归档该轮实测、选型比较与用户已确认的路线裁决。

## 2. A11 12 题实测归档

### 2.1 范围与环境

- 实跑日期：2026-12-17（数据生成时间 01:57–02:10 UTC / 本地 09:55–10:14；MyGo 宿主日志见证据目录）。
- 基线：`main@842bfd98bc1fba56daa6dae52b0b9bce6c1b7e05`（含 PR #877 的 A11 修订/交互能力；早于 #887/#888/#892）。
- 环境：隔离 MyGo 开发宿主与独立 Vite（`127.0.0.1:5173`）、独立 `HOME`/数据目录/缓存目录、独立 MyGo automation socket 与 session（`a11-bench`）；未触碰真实 `data/`、`~/.zhifan` 或证据目录之外的业务数据。
- 模型：Provider profile `magpie-gateway` → `auto/deepseek-v4.1-flash`。12 题各一条真实生成请求，结果写入 `kind=lesson` / `renderer_kind=interactive_html` 工件并渲染在 `ThreadExplainPane` 的 `sandbox="allow-scripts"` iframe；不是 OpenUI v2 组件树。

### 2.2 逐题结果

| # | 题目 | demoShape（降级） | 耗时 s | provider 调用 | tokens（prompt/completion/total） |
| --- | --- | --- | --- | --- | --- |
| 01 | 二次函数 | relation | 42.0 | 1 | 2470/3242/5712 |
| 02 | 正弦波相位 | relation | 31.0 | 1 | 2476/2311/4787 |
| 03 | 向量 | steps（降级：`scene:relation:plot`） | 49.1 | 1 | 2473/3988/6461 |
| 04 | 单摆 | relation | 37.0 | 1 | 2467/2490/4957 |
| 05 | 网络时序 | process | 21.7 | 1 | 2467/1709/4176 |
| 06 | 二分查找 | trace | 31.0 | 1 | 2458/2583/5041 |
| 07 | 快速排序 | trace | 76.8 | 2 | 4990/10168/15158 |
| 08 | SQL JOIN | process | 43.1 | 1 | 2459/3455/5914 |
| 09 | 并发事务 | process | 39.1 | 1 | 2460/4763/7223 |
| 10 | 缓存失效 | process | 35.1 | 1 | 2464/2720/5184 |
| 11 | 英语句子结构 | trace | 26.0 | 1 | 2464/2813/5277 |
| 12 | 供需关系 | relation | 50.1 | 1 | 2460/3875/6335 |

汇总（按 `provider_calls.id` 去重后与 `state.json` 一致）：

- 生成：12/12 成功产出工件；形状 relation 4（#01/#02/#04/#12）、process 4（#05/#08/#09/#10）、trace 3（#06/#07/#11）、fallback 1（#03 向量，`demoFallbackReason='scene:relation:plot'`，降级 `steps`）。
- 调用与用量：13 次 provider 调用（#07 首次因 `AI 返回的 JSON 无效`、`finish_reason=length`、6000 completion tokens 触发同合同重试 1 次后成功；其余各 1 次），按调用 id 去重后全部 `status=ok`；累计 32,108 prompt + 44,117 completion = 76,225 tokens。
- 耗时：总耗时 482.0 s，平均 40.2 s/题（含 #07 的重试）。
- 交互：12/12 滑块/步进改变后输出变化，恢复初值后文本与路径还原；#01/#02/#04/#12 有 3/3/2/3 个 range 控件，其余为 1 个步进 range。验证方式为把已持久化的同一份工件 HTML 重放到同源预览 iframe（`sandbox="allow-scripts allow-same-origin"`）中读取 DOM/读数/路径；生产 iframe 为不透明来源，父页面无法直接读取其 DOM，因此这不是生产沙箱 iframe 内的像素级自动操作。
- 修订：12/12 经 Desktop IPC API 验证：编辑生成 rev2（`200`，内容含编辑标记）、恢复 rev1 追加为 rev3（`200`，内容还原）、历史为 `[1,2,3]`、`GET ?revision=1` 返回 rev1 原内容（`200`）、畸形编辑返回 `422 INVALID_OBSERVATION` 且修订仍为 `[1,2,3]`。这是 API 层验证，不包含旧修订只读 UI 渲染的像素级核验。

### 2.3 问题归因与修复结论

| 问题类别 | 实测表现 | 修复与结论 |
| --- | --- | --- |
| 前端面板 UI/UX（#884） | iframe 固定 720px 导致短内容留白/长内容双滚动、#10 状态面板被挤出首屏；降级提示在演示卡下方；顶栏「演示状态记入笔记」用摘要切片冒充实时快照 | PR #887（已合并）改为动态高度与容器自适应、降级/摘要提示前置、真实快照 postMessage 请求与超时回退、可访问性与重新生成入口；保留 `sandbox="allow-scripts"` 与消息 source 校验。未改后端模板 |
| 受限模板局部 bug（#885） | #01 曲线越界被夹到顶部形成水平假线；#02 滑块 `min/step/value` 漂移（φ 初始显示 `-0.04` 而值为 `0`）；#08/#09/#10 硬编码网络「报文」文案；#10 状态面板 DOM 顺序靠后；#07 多指针标签叠字；缺少通用上一步/下一步/重置与键盘/ARIA 支持；摘要可能承诺不存在的控件 | PR #888（已合并）修正曲线裁剪、刻度/零轴/轴标签与滑块对齐、通用步骤文案与状态卡 DOM 顺序、多指针错层与标签、按钮/键盘/ARIA、摘要能力约束；保留 `demoFallbackReason` 供前端展示。未改前端或沙箱/CSP |
| 受限模板能力缺口（#886） | #03 向量因 `relation` 只支持 `y=f(x)` 校验失败降级 steps；#04 单摆只能画静态 `T(L)` 曲线、无摆长/摆角联动或动画；#08/#09/#10 `process` 缺少连接类型/隔离级别/TTL 等模式切换；#12 供需关系缺多曲线/图例/交点；#07 `trace` 每步数组不变、只在文字描述交换 | PR #892（已合并）在受信任模板内扩展：relation 多曲线/图例/交点（确定性采样+二分）、vector 2D 子形态、process `modes`、trace 可变数组/`swap`；旧字段兼容、未新增 sandbox/CSP/外部库。#04 单摆连续动画/联动未实现，见下节路线裁决 |

### 2.4 证据位置与不可外推边界

- 证据目录（仓外、只读，不随仓库分发）：`~/.cache/zf/20261217/a11-12-bench/`，含 `state.json`、`logs/host.log`、`logs/vite.log`、逐题 `evidence/scenarioNN{.json,-document.json,-checks.json,.html}` 与 27 张 `shots/` 截图（各题首轮与交互各 2 张，加初始/线程页/首题生成 3 张）。
- 不可外推：
  - 仅单一 Provider/模型、单轮 12 条固定 prompt 的一次隔离实测；不等同 100 题验收，也不宣称达到 95% 对标目标或任何真实学习成效。
  - 12/12 是 #887/#888/#892 合并前的基线结果；**修复后真实 12 题重测 `NOT RUN`**。
  - 交互与修订结论限于 2.2 所述自动化方式；Windows WebView2、MyGo 桌面 L2/L3 真机验收、长期保持/迁移与真实学习成效均 `NOT RUN`。
  - #04 单摆连续动画/拖拽 `NOT RUN`。

## 3. B04 路线对比

冻结 V4 计划要求优先评估受限模板扩展；若存在反复出现的表达缺口，再验证无同源权限的 sandbox iframe + 本地离线图形库 + postMessage 状态桥，并从以下维度比较。本表仅基于本轮 12 题实测与 #885/#886 实施证据，不是 sandbox 路线原型测试报告。

| 维度 | 受限模板扩展（已实现基线） | 无同源权限 sandbox iframe + 本地离线图形库 + postMessage 状态桥（未实施） |
| --- | --- | --- |
| 正确性 | 声明式字段 + 确定性公式/渲染/状态，可写确定性 fixture 与单测；已验证 relation/process/trace/vector 子形态；无连续时间物理联动 | 可表达真实物理动画与复杂几何，但需另建数值/视觉正确性验证与独立核验；本轮无原型 |
| 交互 | 滑块、预设、步进/上一步/下一步/重置与模式切换；无拖拽与连续动画 | 可支持拖拽与连续动画，但需受限消息协议与状态同步 |
| 编辑 | 复用现有 document JSON、修订与恢复所有者（A11 已验证） | 需新增资产/消息/状态 schema 与校验面，并重新绑定工件/修订/交互对象 |
| 隔离 | 沿用现有冻结 iframe、冻结脚本哈希与 CSP 边界 | 需新增 sandbox/CSP 与跨帧攻击面审查；仍不得开放同源权限或任意脚本 |
| 离线 | 纯本地内联，无外部依赖 | 需离线打包图形库并纳入桌面 CSP/供应链与许可审查 |
| 维护成本 | 复用双生公式/渲染测试，成本低；每增能力需扩模板合同与测试 | 新增协议版本、库升级、状态桥与跨帧调试维护，成本显著更高 |
| 未覆盖项 | #04 单摆连续动画/联动/拖拽；100 题与 3D 未做 | 全部未实现；无对比小样、无性能/隔离验证 |
| 回退条件 | 能力外场景降级为 `steps`/静态卡并带明确 `demoFallbackReason`；不得伪造控件/动画 | 仅当动画/复杂直接操纵成为必须且对比小样证明收益时单独立项评估；试验失败保留受限模板基线可回退 |

## 4. 已裁决（2026-12-17）

用户于 2026-12-17 确认「都按照建议来吧」，采纳以下建议并记为已裁决：

1. **B04 先以受限模板扩展为基线**：推进二维正确性、首轮可用与多轮编辑小样；不开放任意脚本/CSP，不引入外部运行库或 3D 预选。
2. **sandbox + 离线图形库路线不预选**：只有动画/复杂直接操纵成为必须，且对比小样证明收益时，才单独立项评估无同源权限 sandbox iframe + 本地离线图形库 + postMessage 状态桥；届时仍需比较正确性、交互、编辑、隔离、离线、维护成本并记录未覆盖项与回退条件。
3. **#04 保持 `NOT RUN`**：单摆连续动画/联动与拖拽在另行批准前不做，不以降级或摘要文字伪装已实现。
4. **B04/B05 均未开始**（截至 2026-12-17）：
   - B04「可视化对标分批实施」（V4 2b）：依赖 A10、A11 与选型记录；本次归档补齐选型记录，但正式架构开发仍需按 [GIT_WORKFLOW](../GIT_WORKFLOW.md) 单独建票/授权。进入条件为按此路线先验证二维正确性、首轮可用与多轮编辑小样，再扩充既定 100 场景；3D 按覆盖差距评审，95% 目标保留但当前无实测比例。
   - B05「延迟保持和迁移」（V4 2c）：依赖 B02、B03、B04；进入条件为基于真实用户的隔天独立回忆与陌生情境独立应用，记录提示、退出与原始结果；不得用模型表扬、模拟时钟或测试数宣称学习提升。当前未开始。
5. 本裁决不改写冻结 V4 工作簿（`~/Documents/知返整体计划-db42ee41-v4-冻结版.xlsx`），也不关闭 Issue #876。

## 5. 关联证据与文档

- 实测证据：`~/.cache/zf/20261217/a11-12-bench/`（只读，仓外）。
- 相关 Issue/PR：[#876](https://github.com/RedpoQ/zhifan-learning/issues/876)（保持 OPEN）、PR [#877](https://github.com/RedpoQ/zhifan-learning/pull/877)、Issue [#884](https://github.com/RedpoQ/zhifan-learning/issues/884) / PR [#887](https://github.com/RedpoQ/zhifan-learning/pull/887)、Issue [#885](https://github.com/RedpoQ/zhifan-learning/issues/885) / PR [#888](https://github.com/RedpoQ/zhifan-learning/pull/888)、Issue [#886](https://github.com/RedpoQ/zhifan-learning/issues/886) / PR [#892](https://github.com/RedpoQ/zhifan-learning/pull/892)。
- 现行边界：[CURRENT_PRODUCT_SCOPE](../CURRENT_PRODUCT_SCOPE.md)、[EXPLAINER_HTML_EXPORT](../EXPLAINER_HTML_EXPORT.md)、[文档地图](../README.md)。
