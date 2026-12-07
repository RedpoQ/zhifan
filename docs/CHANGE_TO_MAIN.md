# 改代码到进 main（一页）

这是索引，不是新规则。冲突时以 [GIT_WORKFLOW](GIT_WORKFLOW.md)、[TEST_GATE](TEST_GATE.md)、
[REVIEW_POLICY](REVIEW_POLICY.md) 为准；本页只把散在四处的必做步骤收成一张表。

## 必做步骤

| # | 做什么 | 命令 | 谁强制 | 跳过的后果 |
| --- | --- | --- | --- | --- |
| 1 | 建分支与 worktree | `bash scripts/worktree-switch.sh <branch> <path>` | 约定 | 与其它代理抢同一个工作树 |
| 2 | 本地门禁 Tier 1 | `bash scripts/verify.sh changed --base origin/main` | 我自己跑 | CI 红，多一轮循环 |
| 3 | 提交 | `git add -A && git commit` | 约定 | 脏工作树不享受任何复用 |
| 4 | 推送并开 PR | `git push -u origin <branch>`、`gh pr create` | 人 | 无法审查、无法合并 |
| 5 | 等 CI | `gh pr checks <PR> --watch` | 自动 | 用 `sleep` 轮询会白等 |
| 6 | 独立审查并留记录 | PR 评论里一行 `<!-- zhifan-review-record: {...} -->` | 约定，记录由第 7 步读 | 合并门禁报 BLOCKED |
| 7 | 合并裁决 | `bash scripts/pr-merge-gate.sh <PR>` | 脚本强制 | 无证据合并 |
| 8 | 取得授权后合并 | `gh pr merge <PR> --merge` | 人 | 未授权合并 |
| 9 | main 的 CI（自动） | `gh run list --branch main --limit 1` | 自动 | 坏树进主干 |

审查记录必须是 PR 评论，不能是提交进分支的文件：写进分支就改了 head，而记录绑定的是 head 的 SHA。

## 让一个 PR 在 25 分钟内合并的三条

- **一次 push 一次门禁。** 本地只跑 targeted，约 35 秒；全量交给 CI。开发中反复跑全量是本项目最大的单笔浪费。
- **一个 PR 一件事。** 目标是一两个文件、一两百行。改动面越大，审查轮数和补漏越多。
- **push 最多两次。** 初版一次，审查整改后一次。发现要扩面就缩小范围或关掉重开，不要拖到第三轮。

## CI 与本机争用（实测）

四个 job 默认都跑在本机的自托管 runner 上，与本地测试抢同一批核。

| 场景 | 空载 | CI 并行时 |
| --- | --- | --- |
| `verify.sh changed` | 35.1s | 64.5s |
| `verify.sh backend --full` | 65.3s | 103.5s |

错峰：push 之后不在本地跑全套；等 CI 的时间用来读代码或写文档。

## 强制力的边界

GitHub 上没有分支保护（私有库免费版不支持），所以 CI 红叉不阻止合并。唯一机械拦截是
`scripts/pr-merge-gate.sh`，它检查审查记录是否绑定当前 head、CI 是否通过、PR 是否仍打开。
其余靠纪律。

协调者本机还有一个包装命令 `zf-merge <PR>`：它内部跑 `pr-health.sh` 与 `pr-merge-gate.sh`、合并、
`git pull --ff-only`，再回收该分支的 worktree 与终端。用它和用第 7、8 两步等价，只是不会漏掉回收。
