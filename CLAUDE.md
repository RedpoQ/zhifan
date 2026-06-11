@AGENTS.md

# Claude Code Specific Instructions

## 1. Read Order

- 先阅读 `AGENTS.md`
- 再阅读 `docs/HANDOFF.md`
- 需要前端任务时阅读 `docs/FRONTEND_SPEC.md` 和 `docs/DESIGN.md`
- 需要产品判断时阅读 `docs/PRD.md` 和 `docs/DECISIONS.md`
- 需要开发计划时阅读 `docs/DEV_PLAN.md`

Claude Code 必须先遵守 `AGENTS.md`，再按当前任务补读相关文档。

## 2. Working Rules

- 开始工作前先确认当前路径是 `D:\zhifan`
- 开始工作前先执行 `Get-Location` 和 `git status`
- 每次修改后必须更新 `docs/AI_WORKLOG.md`
- 如果是 Claude Code 修改，`AI_WORKLOG` 中 `Executor` 写 `claude`
- 如果是 mimo 修改，`AI_WORKLOG` 中 `Executor` 写 `mimo`
- 如果是 Codex 修改，`AI_WORKLOG` 中 `Executor` 写 `codex`

## 3. Scope Control

- 不要重复抄写 `AGENTS.md` 的全部内容
- 只读取完成当前任务所需的文件
- 如果任务超出当前阶段边界，先指出冲突，再决定是否实施
