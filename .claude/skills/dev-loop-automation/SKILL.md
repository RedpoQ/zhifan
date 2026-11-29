---
name: dev-loop-automation
description: 开工、收取子代理交付、准备 PR 描述或派发任务前，提取 Herdr、Git、已有候选和验证证据中的可核对事实。
---

# 开发循环自动化

三个脚本使用本机的 Bash、Python 3 和 Git。收工命令还需要 Herdr CLI。

## 收工时核对交付

```bash
scripts/agent-handoff.sh <terminal>
```

先看最后一行 `结论`。`有脏文件不能收` 时核对 `脏文件` 清单，`没有提交不能收` 时请 Owner 核对交付分支。两种情况同时出现时，优先报告脏文件。

`可以收` 表示工作树干净且有相对本地 `main` 的提交。接着核对 `终端` 行的 `state` 和 `status`，用 `HEAD`、`tree` 与 `最近验证日志` 核对交付范围和验证证据。最新日志按修改时间选择，复用证据前确认它覆盖交付的 tree。收工脚本接受本机终端或 `wsl/<terminal>`，查询失败时以 stderr 的错误为准。交付和证据复用规则见 [Git Workflow](../../../docs/GIT_WORKFLOW.md#evidence-reuse)。

## 开 PR 时准备描述

```bash
scripts/pr-body.sh chore 261
```

在候选分支的 worktree 中执行。先核对 `候选范围` 的两端、`提交列表` 和 `Diff 统计`，再补充改动意图。统计取本地 `main` 与 `HEAD` 的共同基点到 `HEAD` 的已提交差异。填写 `验证证据` 的实际命令、用例数、耗时、退出码和日志路径。再填 `已知缺口` 与 `需要主代理决策的事`，没有就写「无」。

## 开工或派发前查已有实现

```bash
scripts/task-brief.sh --issue 218 frontend/src/pages/TodayDeskPage.tsx frontend/src/lib/clients/release.ts
```

先读主线提交和未合入候选的差异。候选有重叠时，把可沿用的代码和剩余行为写进任务包，再开始实施。候选扫描使用本地 refs 和 Issue 编号命名。再核对 Issue 已关联的 PR，并用 `gh pr list --state all --search "218 in:title,body"` 查提到议题的 PR。

将 Markdown 卡片贴进任务包的 `背景事实（已测，别重做）`。先看 `所有者` 确定改动归属，再看 `G11` 是否已登记。`物理行数` 取当前文件，`近 90 天改动` 取当前分支可达的提交历史。`同目录测试` 只列与目标同级的测试文件，选验证范围时按门禁计划。任务包的范围、资源与汇报写法见 [派工任务包](../herdr-task-package/SKILL.md)。
