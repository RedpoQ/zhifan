# F-D03 练习、作答回执与反馈

巩固测验视图里的题包与独立检验入口（`#333`）。

## Sub-features

- `F-D03-practice-pack`：有来源线程的按单元题包（`[data-testid="thread-practice-pack"]`）。无 Provider 时显式报缺模型引导且 `provider_calls=0`（`VERIFIED`）；自动出题、`learning_observations.hint_used` 与题包单题「记入笔记」需要 Provider（`NOT RUN`）。
- `F-D03-manual`：独立检验区的「手动出题继续」→ 记录提示（`review_session_hints`）→ 提交作答 → 服务端持久化 `review_session_responses (hint_used=1)` 与 `study_thread_checkpoints` → 重启后恢复（`VERIFIED`）。
- `F-D03-receipt`：手动出题无冻结标准时显式呈现「作答已保存」「作答前查看了提示」「未自动判定（`no_frozen_rubric`）」；无 Provider 请求「生成 AI 点评」显式失败且 `provider_calls=0`（`VERIFIED`）。
- `F-D03-no-source`：无来源线程不挂题包，只留能力目标区与 `practice-pack-needs-source` 说明（`NOT RUN`；自由探索入口由 `free-journey` 覆盖）。

## How to get to it (user POV)

- 进入有来源的学习线程 → 视图 2「巩固测验」。
- 先用「看懂了，测一下这一节 →」（`[data-testid="workbench-go-quiz"]`）切到测验视图，再选题包或「手动出题继续」。

## Driving it with WebKitWebDriver

状态：`PARTIAL`（无模型手动出题主链路 + 边界提示 `VERIFIED`；需模型题包生成 `NOT RUN`）。

- 场景：`practice-journey`（`scripts/drive/practice-journey.mjs`）
- 复跑：`node .claude/skills/verify-zhifan-desktop/scripts/harness.mjs run practice-journey --label practice --record`
- 候选 SHA：`f377bf4c792699da077a604ac70e8f2d751d0fac`
- 证据：`run` 打印的 `.logs/verify-desktop/<run-id>/evidence/`；`<run-id>` 是运行时的时间戳加 `--label`，`.logs/` 被 `.gitignore:69` 忽略，不进仓库，要证据就当场重跑。
- 历史运行：该候选上跑过一次 18 项检查全过的运行（记录在 `b9b52dd2`），产物是 8 张截图 + `.ui.txt`、`db-challenge-hints.json`、`db-challenge-responses.json`、`db-challenge-checkpoints.json`、`db-note-revisions.json`、`checks.json`，`provider_calls=0`。那次的证据目录同样是本地临时产物，仓库里没有原件；这组数字属于那次运行，不当作重跑结论。

## Gotchas

- 题包生成与 `learning_observations.hint_used` 需模型或已有 `questions` 行；无 Provider 环境只能验证「未生成 + 明确拒绝 + 0 次模型调用」，不能假造题库数据。
- 独立检验手动出题的提示写入 `review_session_hints`，作答写入 `review_session_responses (hint_used=1)` 与 `study_thread_checkpoints`，不含 `answer_attempts` / `learning_observations`。
- 「看懂了，测一下这一节 →」是切视图，不是出题；两者别混。
