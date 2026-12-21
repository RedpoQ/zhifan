# 生成式 HTML 导出页离线验证与反模板/视觉一致性评审清单

> 状态：ACTIVE（2026-12-21，#1114）。范围：`buildStudyThreadExplainerHtml` 产出的单页
> 学习线程图解 HTML（模板与导出边界见 [EXPLAINER_HTML_EXPORT.md](EXPLAINER_HTML_EXPORT.md)）。
> 本清单是 L1/L2 的零模型确定性验收：本地浏览器、合成夹具与人工逐项复核，不调用 Provider。

## 1. 可重复的离线真机基线

入口（仓库根目录，经 `scripts/frontend-node.sh` 固定 Node 版本）：

```bash
bash scripts/frontend-node.sh node scripts/explainer-export-baseline.mjs
```

脚本复用 `frontend/package.json` 已有的 `@playwright/test` 开发依赖与本机
`~/.cache/ms-playwright` 里已安装的 Chromium（也可用 `CHROMIUM_BIN` 显式指定），不安装依赖、
不下载浏览器、不访问外网。默认输入是已被 `visual-explainer-html.fixture.test.ts` 钉住的真实模板
产物 `desktop/internal/preview/testdata/study-thread-explainer.html`，也可用 `--html <path>` 指定同形状夹具。

运行产物只写任务 worktree 的 `.logs/explainer-export-baseline/<run-id>/`：

| 产物 | 内容 |
| --- | --- |
| `evidence.json` | 候选 SHA/树、夹具 sha256、浏览器版本、全部检查项、网络请求、失败详情 |
| `report.md` | 人读摘要与检查表 |
| `screenshots/desktop-viewport.png` / `desktop-full.png` | 1280×900 固定视口与整页截图 |
| `screenshots/narrow-viewport.png` / `narrow-full.png` | 390×844 固定视口与整页截图 |
| `failure-*.html` / `failure-*.txt` | 仅在失败时保留的 DOM 与可见文本快照 |

基线断言分为四组：

1. **离线加载与请求拦截**：浏览器上下文 `offline: true`，拦截并拒绝所有
   `http/https/ws/ftp` 请求；`file://` 文档加载成功；浏览器请求事件、失败请求事件、
   `fetch`/XHR/WebSocket/EventSource/sendBeacon 注入钩子与资源计时均为零外部尝试。
2. **关键结构**：doctype、`lang="zh-CN"`、charset/viewport、唯一 `h1`、五个有序 `h2` 与对应
   `section.card`、认知路径节点与三枚状态 pill、两条纠偏对比、作品草稿、题目选项与已选 B、
   未判定口径、折叠态 `<details>` 参考解、转义后的 `<script>` 字面量、零脚本/媒体/链接元素、
   零 `on*`/`href`/`src`/`style` 属性、内联样式无 `url(`/`@import`/`image-set(` 等资源面。
3. **视觉断言**：两个固定视口均无横向溢出、六张主卡片均在视口水平边界内且互不重叠、
   标题/正文字号与行高梯度成立、所有可见文本按 WCAG AA 计算对比度（正文 >= 4.5:1，
   大字号 >= 3:1）、截图 PNG 尺寸与固定视口一致、桌面视口二次加载截图哈希一致。
4. **失败可定位**：任一检查失败退出码为 `1`，`evidence.json` 记录检查 ID 与细节，
   同时保留失败视口的截图、DOM 与可见文本；缺失夹具/依赖/浏览器报 `BLOCKED`（退出码 `2`）。

边界：截图哈希只证明**本次运行内**合成输入可重复，不是跨字体/跨平台的像素级承诺；
截图用于人工视觉复核与漂移线索，不把像素差当作门禁。模板改动后现有 fixture 测试会先要求
fixture 同步，再跑本基线。

纯逻辑回归（不启动浏览器）在 Vitest：

```bash
bash scripts/frontend-node.sh ./node_modules/.bin/vitest run src/lib/study-thread/explainer-export-baseline.test.ts
```

## 2. 反模板评审（A 组）

对照上方截图与 DOM，逐项判定；任一项不通过须在 PR 说明理由或修复后再交付。

- **A1 内容先于容器**：页面首先回答「学习线程卡在哪、纠正了什么、下一步做什么」；
  没有营销式 hero、装饰性标语、空泛说明文字或占位卡片。
- **A2 无 AI 模板脸**：不使用紫色渐变、发光阴影、玻璃拟态、装饰性 3×N 图标卡网格、
  模板化插画或无信息量的徽章；视觉服务于图解内容而不是装饰。
- **A3 具体证据在场**：对比区必须同时出现学习者原话与依据/结论修正，不能只剩抽象总结；
  题目、选项、判定与模型点评各自可辨，不互相伪装。
- **A4 克制配色**：中性画布 + 单一强调蓝；强调仅用于结构标签、当前选项、主标题等分层，
  不使用多色霓虹堆叠或高饱和背景块。
- **A5 折叠不隐藏关键结论**：迁移题参考解默认折叠，但题面、摘要与「已提交后可展开」语义可见；
  未提交时不得泄漏参考解正文。

## 3. 层级与布局（H 组）

- **H1 单主标题**：整页仅一个 `h1`，为线程标题；五个 `h2` 按 1→5 编号递进，无跳级。
- **H2 信息带清晰**：头部摘要（断点/下一步/排期）与正文卡片分离，卡片内标题、标签、
  正文、辅助文字形成稳定梯度；标签是辅助层，不承担唯一关键信息。
- **H3 间距节奏**：主容器居中、卡片间距一致；无大框套小框、无无意义分割线堆叠。
- **H4 响应式不破版**：1280×900 与 390×844 均无横向滚动、无卡片出界、无纵向重叠，
  中文长句正常换行不被截断。
- **H5 折叠区可识别**：`<details>` 的 `<summary>` 可点击、可聚焦、有明确文案；
  折叠时正文不可见，展开后按阅读顺序出现。

## 4. 对比与可读性（C 组）

- **C1 WCAG AA 对比**：正文与次要文字 >= 4.5:1，大号文字 >= 3:1；脚本逐文本节点计算并记录
  最低对比度，人工复核截图确认计算色与实际背景一致。
- **C2 不靠颜色单独传意**：已选项同时有 `✓`、`picked` 样式、键名与文本；状态 pill 有文字前缀
  （断点/下一步/复查排期）；未判定口径写明 `unverified` 而不是只换颜色。
- **C3 字号与行高**：正文不小于 14px，行高 >= 1.4 倍；`h1` 明显大于 `h2` 与正文；
  标签/辅助文字虽小但保持可读对比度，不承载唯一关键信息。
- **C4 中文阅读长度**：主容器有最大宽度，单行段落不过长；中英混排、箭头、标点在窄视口下不溢出。
- **C5 长内容不挤压**：长题干、长依据与长点评换行后不遮挡相邻卡片或选项。

## 5. 文字替代与语义（T 组）

- **T1 零图片依赖**：导出页不含 `img`/`svg`/`canvas`/`video`/`audio`/`iframe`/`object`/`embed`，
  所有信息以可选中文本呈现；未来若加入视觉元素，必须同时提供纯文字替代与降级。
- **T2 文档语义**：`<!doctype html>`、`<html lang="zh-CN">`、非空 `<title>`、唯一 `h1`、
  分节 `h2`；`<summary>` 有可读名称，折叠区有标题语境。
- **T3 用户文本只作字面量**：题干/草稿/点评中的 `<script>`、`&`、引号以文本原样显示，
  不生成可执行元素；页面无内联事件与导航/资源属性。
- **T4 状态文字自解释**：选项 ✓/○ 与「本题选项 · 单选题（✓ 为本次选择）」配套；
  判定写明正式判定来源与 `unverified`；提示状态写明作答前是否查看过提示。
- **T5 证据可追溯**：失败或复核时能定位到 `evidence.json` 的检查 ID、截图、DOM/文本快照与夹具 sha256。

## 6. 通过标准与证据等级

一次离线真机基线通过 = 脚本退出码 `0`、无失败检查、`evidence.json` 中
`network.externalAttempts` 与 `network.failedRequests` 为空、两个固定视口截图存在且尺寸匹配、
人工按 A/H/C/T 四组逐项复核无不通过项（复核结论写进 PR 证据或复核记录）。

- L1（确定性夹具/静态规则）与 L2（合成输入的真实浏览器行为）：由本脚本、Vitest 契约测试与人工清单覆盖。
- L3（真实模型生成内容质量）与 L4（真实学习者长期成效）：`NOT RUN`，不在本清单与 #1114 的范围内。
