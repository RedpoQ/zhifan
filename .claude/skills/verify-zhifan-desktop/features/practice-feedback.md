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

## How to get to it (user POV)

- 进入有来源的学习线程 → 视图 2「巩固测验」。
- 先用「看懂了，测一下这一节 →」（`[data-testid="workbench-go-quiz"]`）切到测验视图，再选题包或「手动出题继续」。

## Driving it with WebKitWebDriver

状态：`PARTIAL`（题包未生成态与失败文案、手动出题/提示/回执/笔记出处 `VERIFIED`；题包内容需模型 `NOT RUN`）。

- 场景：`practice-journey`（`scripts/drive/practice-journey.mjs`），22 项检查。
- 复跑：`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run practice-journey --label practice --record`
- 本轮运行：候选 `583ab1429ae57b8ad0c399a82c18b473c9e9708d`（分支 `feat/333-practice-journey`，
  worktree `/home/redpoq/code/wt-333-practice`），运行目录 `20261205-155737-333-practice`，
  22 项检查全部通过（`checks.json` 里 22 条 `pass: true`），10 组图文证明（`NN-<name>.png` + `NN-<name>.ui.txt`），`provider_calls=0`、
  `answer_attempts=0`、`db-learning-observations.json` 0 行。
- 台架来源：该 worktree 没有 `frontend/src-tauri/target`，release 二进制与
  `.logs/verify-desktop/toolchain`（WebKitWebDriver）从主 checkout `/home/redpoq/code/zhifan-learning`
  复制；两者同一提交，本场景不改 app 代码，所以构建产物等价。证据仍落在本 worktree 的 `.logs/`。
- 证据：`run` 打印的 `.logs/verify-desktop/<run-id>/evidence/`；`<run-id>` 是运行时的时间戳加 `--label`，
  `.logs/` 被 `.gitignore:69` 忽略，不进仓库，要证据就当场重跑。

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
