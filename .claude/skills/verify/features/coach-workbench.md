# 教练对话与教学工作台

用户围绕一个学习线程查看资料、写作品草稿、请求教练反馈，并在讲解、笔记、练习分栏间切换。真实教练回复与模型生成依赖可用 Provider。

## Sub-features

- `F-02-thread-workspace`：`/threads/:threadId` 展示课题目标、来源、讲解、笔记和练习状态。
- `F-02-draft-edit`：编辑作品笔记标题/正文，自动保存或立即保存。
- `F-02-source-read`：「看原文」读取绑定资料；「调整位置」「绑定资料」修改来源。
- `F-02-coach-panel`：「打开教练」展开 `aside[aria-label="Agent"]`，显示上下文与真实可用性。
- `F-02-coach-chat`：发送消息、跟踪 run、恢复持久对话、确认工具动作。
- `F-02-teaching-modes`：先诊后教、直接拆解、直接考我及独立练习出口。
- `F-02-model-content`：精讲、交互演示、AI 出题/点评、教练回复。讲解工作区标签使用 `GET /api/artifacts/{id}?revision=N` 回读保存的版本；重新生成后保留旧版。
- `F-02-central-workspace`：`/learning` 的标签、分屏、阅读、笔记和复习只读预览。

## How to get to it (user POV)

- 从资料中心导入资料后在学习地图点「组织教学」再点单元上的「开始学习」，或从 `/` 今日学习台、`/threads` 问题表单创建线程；两条旅程进入同一个 `/threads/:threadId` 与同一个教练面板。
- 线程页点击「讲解 / 笔记 / 练习」切换分栏；窄屏使用 `role="tablist" aria-label="学习视图切换"`。
- 右栏图解入口：`data-testid="agent-artifact-anchors"` 里每份会话工件一行（`data-artifact-id`），点击让中央「1. 建模理解」定位到**这一份**工件；入口集合来自会话事实（`artifactIds`），刷新后仍在，切线程不串。
- 点击「打开教练」；面板内使用「给教练的消息」「发送」「停止」。
- 点击「请教练检查这稿」请求基于已保存草稿的教练检查。
- `/learning` 通过「打开内容」「向右分屏」「关闭分区」管理工作区。

## Driving it with Playwright

Preconditions:

- F-01 已创建真实线程并绑定学习单元。
- 默认隔离环境没有 Agent runtime/Provider/凭据。
- 真实模型回复验证需要单独授权 Provider、预算与合成数据；不得读取用户凭据。

- **核对线程身份。** 等待 `/threads/:threadId` 和标题一致。记录线程 ID，核对课题问题、来源状态与「讲解 / 笔记 / 练习」按钮，保存 `05-workbench-from-explicit-start.png`。
- **编辑并保存。** 在「作品笔记正文」输入合成内容。等待 `data-testid="draft-save-status"` 显示「已自动保存」，保存 `07-draft-saved.png`。
- **刷新恢复。** 刷新线程页，再次读取同一正文。保存 `08-draft-restored.png`；数据库最新 `note_revisions.body_markdown` 必须一致。
- **读取来源。** 点击「看原文」，观察绑定单元的真实正文或来源面板；记录跳转路由和单元 ID，不只检查按钮存在。
- **无 Provider 边界。** 点击 `aria-label="打开教练"`，等待 `aside[aria-label="Agent"]`。当前隔离构建应显示「Agent 暂不可用」；读取 `/api/agent/capability`，保存 `agent-capability.json` 与 `09-coach-no-provider.png`。
- **有 Provider 的对话。** 仅在授权环境打开面板，填写合成问题并发送。等待终态，记录 run/conversation ID、用户消息、assistant 回复、工具确认与错误；刷新后从 `/api/conversations/:id/messages` 重读。默认驱动不执行此步。
- **模型生成。** 分别点击「生成本节讲解」「生成本节练习」「AI 出题检验」「生成 AI 点评」。每个动作需保存前后状态、artifact/pack ID 和失败信息；无 Provider 时结果是 `NOT RUN`，不可用提示不等于生成通过。
- **中央工作台。** 从真实内容入口打开 `/learning`，新建分屏/标签、刷新并核对服务端快照；复习 tab 明确为只读预览，不能在那里提交答案。
- **图解锚点。** 有已存工件时，逐行点击 `[data-testid^="agent-artifact-anchor-"]`，核对中央 `data-view="model"` 且显示的是该行 `data-artifact-id` 对应的内容（交互卡走 OpenUI 渲染器，讲解工件走讲解正文）；再点另一行确认两张图可以分别打开。刷新线程后入口仍在且可再次定位；切换到另一条线程再回来，定位不串。Tab 聚焦 + Enter 与鼠标点击等效。入口多时（28 份）列表自己有界可滚（`[data-testid="agent-artifact-anchor-list"]`）：滚轮与 Tab 都要能到**最后一行**，面板标题与下方教练正文始终可见。

## Gotchas

- 默认环境 capability 为 `reason: no_runtime`，面板不渲染消息输入框。验证“面板可用”必须包含真实不可用文案，不能伪造 textarea。
- 「Agent 暂不可用」只证明无运行时边界，不证明 Coach 对话、工具授权或模型质量。
- 未生成讲解时 `GET /api/artifacts/explainers` 返回 404，前端回到「未生成」；这是空状态，不是页面异常。
- 讲解/练习生成和 Coach 回复需要模型。默认 Skill 不调用真实 Provider，相关条目保持 `NOT RUN`。
- 默认隔离环境没有已存工件（`artifacts` 为空、无 `artifact_ready` 事件），右栏图解入口整体不渲染；真实工件需要 Provider 生成，默认驱动的「真实模型生成」是 `NOT RUN`。已存工件可以从隔离数据目录里的夹具重现，入口本身不依赖 Agent 就绪态（不依赖模型的入口不应随模型不可用而消失）。
- 工作台 `practice` renderer 当前没有普通 UI producer，只有旧快照可能打开；不能把 renderer 存在写成用户入口已实现。
- 检验题横幅的「查看图解」只切到讲解视图、不带工件定位，仍标 `PARTIAL`；带定位的入口是右栏图解入口。
- Linux 浏览器验证不替代 Windows Tauri/WebView2 原生桌面验收。
