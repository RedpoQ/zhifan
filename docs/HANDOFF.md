# 历史交接快照

> 状态：`ARCHIVED`（2026-11-27）。本文是 2026-11-22 的历史接手快照，不再作为当前开工入口。
> 当前事实见 Git、GitHub Issue/PR/CI；执行状态见 Herdr task board。规则见 `docs/GIT_WORKFLOW.md`。

更新：2026-11-22（文档治理）。本文件只回答「接手时先确认什么」，不复制路线图或任务队列。

## 1. 基线

本次核实：`main = origin/main = cb714061`（2026-11-19，PR #134）。实现事实见
[CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)，不在此重复。

## 2. 接手先做五件事

1. `git log -1`、`git status`、`git worktree list`：确认 HEAD 与本机未提交/未推送工作，不覆盖他人改动。
2. 读 [AGENTS.md](../AGENTS.md) 选本任务要读的规范，再读 [文档地图](README.md)。
3. 看 [ACTIVE_DEVELOPMENT_ROADMAP](ACTIVE_DEVELOPMENT_ROADMAP.md) 定阶段与授权边界。
4. 看 GitHub 的开放 PR/Issue 了解在途工作（下表只给入口，不抄状态）。
5. 需要推断「当前能力」时先看 [CURRENT_PRODUCT_SCOPE](CURRENT_PRODUCT_SCOPE.md) 对应条目，再核对源码。

## 3. 在途工作（状态以 GitHub 为准）

| 主题 | 入口 |
| --- | --- |
| 产品/教练/工作台 UX 文档 | [PR #135](https://github.com/RedpoQ/zhifan-learning/pull/135) |
| Native Agent 读权限 | [PR #136](https://github.com/RedpoQ/zhifan-learning/pull/136) |
| V2 开发流程与 Task Owner | [PR #137](https://github.com/RedpoQ/zhifan-learning/pull/137) |
| 文档治理（已完成） | 提交 `a97b36ac`（分支 `docs/documentation-governance-20261122`，worktree `../wt-documentation-governance-20261122`） |

**合并顺序（栈）**：#136 → `fix/owner-document-reprocess-20261121` →
`fix/owner-native-artifact-idempotency-20261121`。最后一条包含 #136 的提交，属栈：
#136 用 merge commit 合入且**不要 squash**，否则那条提交会以新 patch 在栈上重放
（规则见 [GIT_WORKFLOW](GIT_WORKFLOW.md) §Stacked branches）。合并候选 `d8f12292` / `0d26e9a2`
已用标签 `preserve/owner-combined-20261122` 保护（无分支引用，只靠 reflog 会过期）。

未合并的代码修复分支与实验分支不在此列举；用 `git branch -vv` 与 `git worktree list` 现查。

## 4. 已知未决事项

- 审查规则冲突（AGENTS ↔ REVIEW_POLICY）与导航形态冲突：见 [文档地图 §7](README.md#7-仍未裁决的冲突不要私自选边)。
- 产品语义未定项：`R1-005` 的 `validated` 长期展示方式；其余见 [DECISIONS](DECISIONS.md)。
- 接手时若发现新的未决冲突，写进「文档地图 §7」或 [DECISIONS](DECISIONS.md)，不要只在会话里口头处理。
