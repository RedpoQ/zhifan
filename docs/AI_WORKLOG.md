# AI Worklog

## 记录规则

每次修改后追加一条记录。

字段：

- Date
- Executor
- Task
- Scope
- Files changed
- Behavior changed
- Docs updated
- Validation
- Risks / Follow-up

Executor 只允许使用：

- `codex`
- `claude`
- `mimo`
- `human`

Scope 可组合使用：

- `docs`
- `frontend`
- `backend`
- `tests`
- `config`
- `design`

## 2026-06-11 — codex — docs: prepare agent memory and change audit workflow

- Scope: `docs`
- Files changed:
  - `AGENTS.md`
  - `CLAUDE.md`
  - `docs/AI_WORKLOG.md`
  - `docs/HANDOFF.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed: none
- Docs updated:
  - added shared agent memory and change audit workflow
  - clarified executor, scope, validation, and worklog requirements
  - aligned handoff facts with current product boundary and P1 direction
- Validation:
  - ran `Get-Location`
  - ran `git status`
  - docs-only change; no product code changed
- Risks / Follow-up:
  - future frontend or backend work must append a new record after each change

## 2026-06-11 — codex — P1-frontend-foundation: stabilize document context and align navigation naming

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/Sidebar.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/lib/document-session.ts`
  - `frontend/src/lib/use-current-document-id.ts`
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `frontend/src/pages/WeaknessPage.tsx`
  - `frontend/src/pages/WeaknessDetailPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - reset `StudyWorkbenchPage` unit/question context when `documentId` changes to avoid cross-document unit reuse
  - keep `WeaknessPage` document context synchronized with URL or local fallback instead of freezing it in initial state
  - preserve current document context on weakness detail pages for global navigation fallback
  - rename frontend navigation and page copy from `资料分析 / 未掌握点 / 当前资料` to `学习地图 / 复习队列 / 学习工作台`
- Docs updated:
  - appended this worklog entry
  - updated development changelog for the frontend foundation pass
- Validation:
  - ran `Get-Location`
  - ran `git status`
  - pending: `cd D:\zhifan\frontend && npm run lint`
  - pending: `cd D:\zhifan\frontend && npm run build`
- Risks / Follow-up:
  - `StudyWorkbenchPage` training flow UI is intentionally unchanged in this round
  - weakness detail navigation fallback still depends on the latest known current document when opened directly without prior context
