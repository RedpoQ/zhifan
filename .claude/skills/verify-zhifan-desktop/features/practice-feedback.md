# F-D03 练习、作答回执与反馈

巩固测验视图里的题包与独立检验入口（`#333`）。

## Sub-features

- `F-D03-pack-boundary`：有来源线程的题包区在无 Provider 时停在**未生成态**（「尚未生成本节练习题。」）；
  点「生成本节练习」后给出明确的缺模型文案（`[data-testid="practice-failure"][data-failure-kind="model"]`）；
  失败后依旧是没有选项、没有判定区的未生成态，`provider_calls=0`、`answer_attempts=0`、
  `learning_observations` 0 行——没有为了跑通旅程静默造题包（`VERIFIED`）。
- `F-D03-pack-content`：题包本体——提示「查看提示 → 收起提示」、选项选择、提交、判定与解释、复查回执、
  单题「记入笔记」——只有生成题包后才有；无 Provider 环境到不了（`NOT RUN`，另走 `#75`）。
- `F-D03-manual`：独立检验区的「手动出题继续」→ 记录提示（`review_session_hints`）→ 提交作答 → 服务端持久化 `review_session_responses (hint_used=1)` 与 `study_thread_checkpoints` → 重启后恢复（`VERIFIED`）。
- `F-D03-receipt`：手动出题无冻结标准时显式呈现「作答已保存」「作答前查看了提示」「未自动判定（`no_frozen_rubric`）」；无 Provider 请求「生成 AI 点评」显式失败且 `provider_calls=0`（`VERIFIED`）。
- `F-D03-no-source`：无来源线程不挂题包，只留能力目标区与 `practice-pack-needs-source` 说明（`NOT RUN`；自由探索入口由 `free-journey` 覆盖）。
- `F-D03-timed-self-test`：练习页资料卡片的定时自测（服务端计时、标疑/跳过、幂等交卷）—— `NOT RUN`。
- `F-D03-practice-draft`：刷新或重开后保留未提交的选择/简答草稿与提示状态，换组前先确认 —— `NOT RUN`。

## How to get to it (user POV)

- 进入有来源的学习线程 → 视图 2「巩固测验」。
- 先用「看懂了，测一下这一节 →」（`[data-testid="workbench-go-quiz"]`）切到测验视图，再选题包或「手动出题继续」。

## Driving it（MyGo 宿主 / mygo-automation）

状态：`PARTIAL`。

本轮 `VERIFIED` 的部分（`acceptance` 旅程，`acceptance-practice-manual-verdict`）：手动题面 → 作答 →
读回快照三步都是 200；无冻结标准时判定是规则给的 `unknown/not_judged/no_frozen_rubric`；作答写进
`review_session_responses`，challenge 变 `submitted`，同时在 `study_thread_checkpoints` 留一条
`challenge_result` 经过。模型入口按名失败（`acceptance-nomodel-model-gate`：模型出题 `503
MODEL_GENERATION_FAILED`、模型点评 `503 MODEL_COMMENTARY_FAILED`），作答不因点评失败而丢。

`NOT RUN` 的部分：题包本体（`F-D03-pack-content`）与冻结标准的选择题判分需要先有 `questions` 行，
而标准题由模型生成；按用户裁决不消耗真实额度。

这条功能原先由 `practice-journey`（`practice-journey.mjs`，22 项检查，已随本轮删除）在
WebDriver 通道上覆盖。迁移对照见 [`driver-mapping.md`](./driver-mapping.md) §4。

迁移时这几条是纯 `eval` + 只读 SQLite，代价不大：`[data-testid="workbench-go-quiz"]` 切视图、
`[data-testid="practice-failure"][data-failure-kind="model"]` 的文案、`provider_calls` /
`answer_attempts` / `learning_observations` 的计数、`review_session_responses (hint_used=1)`。
`input[type=file]` 那条（导入资料）在 page 窗口不适用，见 [`driver-mapping.md`](./driver-mapping.md) §1。

`F-D03-*` 状态词仍是**旧通道在候选 `583ab142` 上**的结论（运行目录 `20261205-155737-333-practice`，
22 项全过、`provider_calls=0`）。那是历史证据，不是本轮重跑，本轮没有可复跑的入口。

## Gotchas

- 题包区**没有** `data-testid` 容器；未生成态的说明段落也不是可交互节点，`ui.txt` 里读不到它
  （快照只收可交互元素、标题与带 testid 的节点）。这条断言读 `[data-testid="workbench-view-body"]` 的
  `innerText`，是屏幕事实，不注入状态。
- 题包与题目不落库，所以「没静默造数据」拿得到的事实是：`provider_calls`、`answer_attempts` 与
  `learning_observations` 全为 0，加上屏幕上仍停在未生成态。
- 「用本单元标准题检验」需要单元已有存下来的标准题；隔离运行里没有，所以界面回「本单元暂时没有可绑定的标准题」。
- 独立检验手动出题的提示写入 `review_session_hints`，作答写入 `review_session_responses (hint_used=1)` 与
  `study_thread_checkpoints`，**不写** `answer_attempts` / `learning_observations`；`learning_observations.hint_used`
  只能由题包作答路径产生，因此无题包时它不可达，不写成通过。
- 独立检验区没有「收起提示」控件（只有「再看一条提示」）；「展开 → 收起」只在题包区，随 `F-D03-pack-content` 一起 `NOT RUN`。
- 「看懂了，测一下这一节 →」是切视图，不是出题；两者别混。
