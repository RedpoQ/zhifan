# F-D02 教练讲解与无 Provider 边界

工作台里的教练面板在没有任何 Provider 时，必须给出真实的不可用状态，而不是装作能回答。

## Sub-features

- `F-D02-open`：`[aria-label="打开教练"]` 打开右侧面板。
- `F-D02-unavailable`：面板里出现 `[data-testid="agent-readiness-state"]`，文本「Agent 暂不可用」，并给出原因码与下一步指引。
- `F-D02-no-call`：整个过程 `provider_calls` 保持 0。
- `F-D02-model-reply`：真实模型讲解与回复 —— `UNVERIFIABLE WITHOUT PROVIDER`，默认不跑。

## How to get to it (user POV)

- 进入任一学习线程 → 右上角「教练」按钮 → 面板从右侧展开。
- 没有配置 Provider 时面板直接说「Agent 暂不可用」，并指向设置页。

## Driving it with WebKitWebDriver

`material-journey` 的第 8 步已经覆盖：`[aria-label="打开教练"]` → 等待文本「Agent 暂不可用」→ 断言
`counts-coach-open.json` 的 `provider_calls` 为 0。

## Gotchas

- 「暂不可用」的原因来自能力接口，不是前端猜的；断言可见文案即可，不要断言具体 reason 字段（那是契约字段，另有后端测试）。
- 默认隔离环境不继承 `DEEPSEEK_API_KEY` 一类变量，也不含 provider 行；如果 `provider_calls` 不为 0，说明隔离被绕过，先停。
