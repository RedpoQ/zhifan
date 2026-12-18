# 教练对话与教学工作台

## Drive entry

- `entry_linux`: `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`
- `verify_case`: `.claude/skills/verify/scripts/lib/journey.mjs#coach-now-start-returns-thread`

用户围绕一个学习线程查看资料、写作品草稿、请求教练反馈，并在讲解、笔记、练习分栏间切换。真实教练回复与模型生成依赖可用 Provider。

## Sub-features

- `F-02-thread-workspace`：`/threads/:threadId` 展示课题目标、来源、讲解、笔记和练习状态。
- `F-02-draft-edit`：编辑作品笔记标题/正文，自动保存或立即保存。
- `F-02-source-read`：有绑定资料时点击「查看原文对照」展开来源；没有绑定时通过「去绑定资料」设置来源。
- `F-02-coach-panel`：「打开教练」展开 `aside[aria-label="Agent"]`，显示上下文与真实可用性。
- `F-02-coach-now`：`/coach/now` 的「现在」页——把今天**真实存在**的到期复查、手动复查与线程下一步排成一次 30 分钟内的动作清单；每条动作的「开始」落到它自己的深链。入口是命令面板里的 `nav-coach-now` 条目。已由完整 Playwright primary 旅程（56/0/0）验证快速跳转、计划显示和同线程回跳，证据在 `.logs/verify-backend-flow/20261211-152701-2885554/`；记录为 `browser_profile_isolated=NO`，不是 Ego profile 或原生 MyGo 证据。同一运行没有 restart 阶段的 Coach Now 步骤（那 16 条只覆盖草稿/线程重启恢复）。
- `F-02-coach-chat`：发送消息、跟踪 run、恢复持久对话、确认工具动作。
- `F-02-teaching-modes`：先诊后教、直接拆解、直接考我及独立练习出口。
- `F-02-model-content`：精讲、交互演示、AI 出题/点评、教练回复。讲解工作区标签使用 `GET /api/artifacts/{id}?revision=N` 回读保存的版本；重新生成后保留旧版。
- `F-02-central-workspace`：`/learning` 的标签、分屏、阅读、笔记和复习只读预览。

- `F-02-thread-continuity`：线程内记录/搁置疑问、返回主线、收尾保留主线下一步（#852）；同一时间只允许一条搁置疑问。本地图暂无真实运行记录：`NOT RUN`（目前只有组件测试）。
- `F-02-coach-artifact-cards`：对话流内显示已存工件卡，默认收起、可展开并在中央工作区打开（#762）。`NOT RUN`（只有组件测试）。
- `F-02-agent-action-states`：Agent 动作区分草稿、待确认与已提交，只重放安全步骤；目标与计划工具经既有所有者做提案/修订（#859、#861）。`NOT RUN`。
- `F-02-nomodel-entry-gating`：无模型时隐藏生成/换组/问教练入口，保留原文阅读与本地手动练习；线程页与工作区讲解/练习标签共用同一能力状态（#946、#966）。`NOT RUN`（组件测试覆盖）。
## How to get to it (user POV)

- 从资料中心导入资料后在学习地图点「组织教学」再点单元上的「开始学习」，或从 `/` 今日学习台、`/threads` 问题表单创建线程；两条旅程进入同一个 `/threads/:threadId` 与同一个教练面板。
- 线程页点击「讲解 / 笔记 / 练习」切换分栏；窄屏使用 `role="tablist" aria-label="学习视图切换"`。
- 右栏图解入口：`data-testid="agent-artifact-anchors"` 里每份会话工件一行（`data-artifact-id`），点击让中央「1. 建模理解」定位到**这一份**工件；入口集合来自会话事实（`artifactIds`），刷新后仍在，切线程不串。
- 「现在」（`/coach/now`）：从顶栏「快速跳转」按钮或 `Ctrl+K` 打开命令面板，点导航组里的「现在 / 一次坐下的 30 分钟计划与当前交互卡」（条目 id `nav-coach-now`，标题取 `pageTitleForPath('/coach/now')`，与页面 H1「现在」同词）。页面标题是「现在」，计划落在 `section[aria-label="30 分钟计划"]` 里。每条计划动作的链接可见文字都是「开始」，可访问名是 `开始：<动作标题>`；按可访问名定位时必须带那段标题，否则只会拿到第一条（到期复查那条）。
- 点击「打开教练」；面板内使用「给教练的消息」「发送」「停止」。
- 有可点评的作答时点击「请教练看这次作答」请求教练点评；它不检查笔记草稿。
- `/learning` 通过「打开内容」「向右分屏」「关闭分区」管理工作区。

## Driving it with Playwright

Preconditions:

- F-01 已创建真实线程并绑定学习单元。
- 默认隔离环境没有 Agent runtime/Provider/凭据。
- 真实模型回复验证需要单独授权 Provider、预算与合成数据；不得读取用户凭据。

- **核对线程身份。** 等待 `/threads/:threadId` 和标题一致。记录线程 ID，核对课题问题、来源状态与「讲解 / 笔记 / 练习」按钮，保存 `05-workbench-from-explicit-start.png`。
- **编辑并保存。** 在「坑点笔记正文」输入合成内容。等待 `data-testid="draft-save-status"` 显示「已自动保存」，保存 `07-draft-saved.png`。
- **刷新恢复。** 刷新线程页，再次读取同一正文。保存 `08-draft-restored.png`；数据库最新 `note_revisions.body_markdown` 必须一致。
- **读取来源。** 点击「查看原文对照」，观察绑定单元的来源面板；记录跳转路由和单元 ID，不只检查按钮存在。
- **无 Provider 边界。** 点击 `aria-label="打开教练"`，等待 `aside[aria-label="Agent"]`。当前隔离构建应显示「教练暂不可用」；读取 `/api/agent/capability`，保存 `agent-capability.json` 与 `09-coach-no-provider.png`。
- **有 Provider 的对话。** 仅在授权环境打开面板，填写合成问题并发送。等待终态，记录 run/conversation ID、用户消息、assistant 回复、工具确认与错误；刷新后从 `/api/conversations/:id/messages` 重读。默认驱动不执行此步。
- **模型生成。** 分别点击「生成本节讲解」「生成本节练习」「AI 出题检验」「生成 AI 点评」。每个动作需保存前后状态、artifact/pack ID 和失败信息；无 Provider 时结果是 `NOT RUN`，不可用提示不等于生成通过。
- **中央工作台。** 从真实内容入口打开 `/learning`，新建分屏/标签、刷新并核对服务端快照；复习 tab 明确为只读预览，不能在那里提交答案。
- **现在（`/coach/now`）。** 前置：主资料旅程已经在 `/threads/:threadId` 建好线程，并用工作台里可见的「修改目标」表单把**下一步约定**填成一句合成文本（`#meta-next` → 「保存目标」）。计划里那条「继续「…」」只来自这个字段，没有它只会排出一条「打开一份资料或一个学习线程」，计划里的「开始」就不会落回线程。
  - 入口必须是用户能点的控件：点顶栏 `aria-label="快速跳转"`，在 `data-testid="command-palette"` 里点可访问名含「一次坐下的 30 分钟计划」的那个 `role="option"` 条目。面板条目没有 `data-testid`，所以按可访问名定位，不按 id、不按下标，也不用深链。
  - 断言路由 `/coach/now`、标题「现在」、`section[aria-label="30 分钟计划"]` 与 `data-testid="coach-now-plan"`；断言计划里出现「继续「<线程标题>」」。
  - 三个只读来源都读到时，页面上 `data-testid="coach-now-error"` 与 `data-testid="coach-now-partial"` 都不存在（存在说明读失败或被点名缺失，不能当成「今天没事」）。
  - 点「继续线程」那条动作里的「开始」（`data-testid="coach-now-action-continue-thread"` 内可访问名为 `开始：继续「<线程标题>」` 的 `link`），断言回到**同一个** `/threads/:threadId`，线程标题仍在。
  - 这一页只读：往返前后按公开 bundle 重读笔记 id 与 `revision` 必须不变，`study_threads` 行数仍为 1。
  - 证据：`08b-coach-now-plan.png` 与 `.aria.txt`、`08c-coach-now-start-returns.png` 与 `.aria.txt`，以及 `browser-actions.jsonl` 里的 `coach-now-opened`、`coach-now-start-returns-thread` 两条（带 `entry`、`route`、`planBudgetMinutes`、`threadId`）。前置那次编辑自己留一份 `06b-thread-next-action.png` 与 `thread-next-action-saved`。
- **图解锚点。** 有已存工件时，逐行点击 `[data-testid^="agent-artifact-anchor-"]`，核对中央 `data-view="model"` 且显示的是该行 `data-artifact-id` 对应的内容（交互卡走 OpenUI 渲染器，讲解工件走讲解正文）；再点另一行确认两张图可以分别打开。刷新线程后入口仍在且可再次定位；切换到另一条线程再回来，定位不串。Tab 聚焦 + Enter 与鼠标点击等效。入口多时（28 份）列表自己有界可滚（`[data-testid="agent-artifact-anchor-list"]`）：滚轮与 Tab 都要能到**最后一行**，面板标题与下方教练正文始终可见。

## Gotchas

- 默认环境 capability 为 `reason: no_runtime`，面板不渲染消息输入框。验证“面板可用”必须包含真实不可用文案，不能伪造 textarea。
- 「教练暂不可用」只证明无运行时边界，不证明 Coach 对话、工具授权或模型质量。
- 未生成讲解时 `GET /api/artifacts/explainers` 返回 404，前端回到「未生成」；这是空状态，不是页面异常。
- 讲解/练习生成和 Coach 回复需要模型。默认 Skill 不调用真实 Provider，相关条目保持 `NOT RUN`。
- 默认隔离环境没有已存工件（`artifacts` 为空、无 `artifact_ready` 事件），右栏图解入口整体不渲染；真实工件需要 Provider 生成，默认驱动的「真实模型生成」是 `NOT RUN`。已存工件可以从隔离数据目录里的夹具重现，入口本身不依赖 Agent 就绪态（不依赖模型的入口不应随模型不可用而消失）。
- 工作台 `practice` renderer 当前没有普通 UI producer，只有旧快照可能打开；不能把 renderer 存在写成用户入口已实现。
- 检验题横幅的「查看图解」只切到讲解视图、不带工件定位，仍标 `PARTIAL`；带定位的入口是右栏图解入口。
- 「现在」不拥有任何学习事实：到期卡归 FSRS/`release` 投影，手动复查归「新复习会话」，线程下一步归学习线程域。它只经既有 client 读这三处，不新建接口、不写库；计划本身是 `frontend/src/lib/coach/now-plan.ts` 的纯派生。
- 「现在」的教练会话不在本页：`lib/agent/session-store` 与 `AgentDock` 仍是唯一所有者，本页只给「问教练」入口。所以在这页看不到对话、草稿或 run 状态，也不能拿它证明教练对话可用。
- 「现在」不重复渲染交互卡（`ThreadOpenUICard` 只在常驻 `WorkspaceHost` 挂载一次）：工作区里开着卡时，本页只给一个「去工作区看这张卡」的入口。
- 计划没有「最少几个动作」的下限：真实事项不足时它只排一条 `onboarding` 动作，指向 `/threads`。因此在只有一条线程、且该线程没有 `nextAction` 时，「开始」**不会**回到那条线程；驱动因此先经「修改目标」写入下一步，再断言同线程回跳。
- 三个来源任一读失败时页面给出 `data-testid="coach-now-partial"` 并点名缺了哪一块，计划只含读到的那部分；不能把这个状态写成「今天没有事项」。
- `/coach/now` 浏览器步骤已验证：运行 `20261211-152701-2885554`，Playwright **primary 56/0/0**（restart 阶段 16/0/0 只覆盖线程/草稿的后端重启恢复，不包含本页的步骤，不能当作 Coach Now 的证据）；通过顶部「快速跳转」打开 `nav-coach-now`，计划里「继续线程」那条的「开始」返回同一 `threadId`，线程数保持 1。截图与 ARIA 证据为 `08b-coach-now-plan.*`、`08c-coach-now-start-returns.*`。测试在隔离数据目录里通过可见的「修改目标」表单填入下一步约定；真实库未使用。运行记录 `browser_profile_isolated=NO`，不替代原生 Windows MyGo 验收。
- Linux 浏览器验证不替代 Windows MyGo/WebView2 原生桌面验收。
