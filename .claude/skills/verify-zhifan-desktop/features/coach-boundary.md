# F-D02 教练讲解与无 Provider 边界

工作台里的教练面板在没有任何 Provider 时，必须给出真实的不可用状态，而不是装作能回答。

## Sub-features

- `F-D02-open`：`[aria-label="打开教练"]` 打开右侧面板。
- `F-D02-unavailable`：面板里出现 `[data-testid="agent-readiness-state"]`，文本「教练暂不可用」，并给出原因码与下一步指引。
- `F-D02-no-call`：整个过程 `provider_calls` 保持 0。
- `F-D02-model-reply`：真实模型讲解与回复 —— `BLOCKED`（无 Provider 凭据，默认不跑）。
- `F-D02-correction-and-actions`：题包/挑战答错纠正与迁移提示、对话流工件卡展开、Agent 草稿/确认/重放、目标与计划工具提示 —— `NOT RUN`（目前只有前端组件与后端测试）。
- `F-D02-nomodel-entry-gating`：无模型时线程页与工作区讲解/练习标签隐藏模型生成/换组/问教练入口，保留原文阅读与手动练习 —— `NOT RUN`。

## How to get to it (user POV)

- 进入任一学习线程 → 右上角「教练」按钮 → 面板从右侧展开。
- 没有配置 Provider 时面板直接说「教练暂不可用」，并指向设置页。

## Driving it（MyGo 宿主 / mygo-automation）

状态：`PARTIAL`。

本轮 `VERIFIED` 的部分（`acceptance` 旅程，`acceptance-coach-two-turn-context`）：两轮教练经过经
`POST /api/study-threads/<id>/checkpoints` 落进 `study_thread_checkpoints`（`1:learning_record`、
`2:correction`），thread revision `1→2→3`，第二轮的 `checkpointSummary` 带着第一轮的知识点，bundle 与只读
SQLite 两边读到同一串。它证明的是**对话记录与上下文持久化**，不是模型回复。

`NOT RUN` 的部分：教练回复本身（`POST /api/agent/runs`）需要模型，本进程没有 runtime，
同一次运行的 `acceptance-nomodel-model-gate` 实测是 `503 MODEL_NOT_CONFIGURED`（`reason=no_runtime`）；
页面的「教练暂不可用」文案也还没在新通道上跑。

页面级迁移记录（原文保留）：这条断言原先挂在 `material-journey` 的第 8 步。

迁移时用 `eval`：`document.querySelector('[aria-label="打开教练"]').click()` → 轮询
`document.querySelector('[data-testid="agent-readiness-state"]').innerText` 含「教练暂不可用」→
`window.mygo.call("Desktop.IpcSend", …)` 或只读 SQLite 读 `provider_calls`。全链路可见文案仍归浏览器轨道
（`.claude/skills/verify/SKILL.md` 的教练功能）覆盖。

## Gotchas

- 「暂不可用」的原因来自能力接口，不是前端猜的；断言可见文案即可，不要断言具体 reason 字段（那是契约字段，另有后端测试）。
- 默认隔离环境不继承 `DEEPSEEK_API_KEY` 一类变量，也不含 provider 行；如果 `provider_calls` 不为 0，说明隔离被绕过，先停。
