# F-D03 练习、作答回执与反馈

巩固测验视图里的题包与独立检验入口；本轮**没有**跑通这条场景，只登记入口与应验的结束状态。

## Sub-features

- `F-D03-practice-pack`：有来源线程的按单元题包（`[data-testid="thread-practice-pack"]`）。
- `F-D03-manual`：独立检验区的「手动出题继续」。
- `F-D03-receipt`：提交作答后的判定与回执。
- `F-D03-no-source`：无来源线程不挂题包，只留能力目标区与 `practice-pack-needs-source` 说明。

## How to get to it (user POV)

- 进入有来源的学习线程 → 视图 2「巩固测验」。
- 先用「看懂了，测一下这一节 →」（`[data-testid="workbench-go-quiz"]`）切到测验视图，再选题包或「手动出题继续」。

## Driving it with WebKitWebDriver

状态：`NOT RUN`。补齐时按 `material-journey` 的方式新建场景 `practice-feedback`：开始学习 → 切测验视图 →
手动出题 → 作答 → 断言回执与 `answer_attempts` 增长，并断言 `provider_calls` 仍为 0（或明确标记为需要模型）。

## Gotchas

- 题包生成可能走模型（内容寻址、可回放），在没有 Provider 的环境里只能验证「未生成」这一态；不要把它写成通过。
- 「看懂了，测一下这一节 →」是切视图，不是出题；两者别混。
