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

## 2026-06-11 — mimo — docs: sync P1 active learning flow decisions before implementation

- Scope: `docs`
- Files changed:
  - `docs/PRD.md`
  - `docs/FRONTEND_SPEC.md`
  - `docs/DESIGN.md`
  - `docs/DEV_PLAN.md`
  - `docs/DECISIONS.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - PRD: added training hierarchy, question type boundaries, StudyWorkbenchPage positioning, last-question "complete round" logic, review queue generation, learning records P1 hidden
  - FRONTEND_SPEC: rewrote StudyWorkbenchPage section with 3 states (pre-answer / post-answer / last-question), button state rules, current unit entry, QuestionRenderer reservation
  - DESIGN: added training state visual distinctions, anti-dashboard constraints, anti-clue-leak constraints, unit entry vs learning map separation
  - DEV_PLAN: rewrote P1 task breakdown for StudyWorkbenchPage active learning flow, clarified do-not items
  - DECISIONS: appended 6 decisions (training hierarchy, last-question complete round, learning records hidden, question type target vs real pipeline, StudyWorkbenchPage single responsibility)
  - CHANGELOG_DEV: appended TASK 037 record
- Validation:
  - ran `Get-Location` → D:\zhifan
  - ran `git status --short`
  - docs-only change; no product code changed
- Risks / Follow-up:
  - next round (Codex 5.4) should implement the StudyWorkbenchPage frontend refactor based on these decisions
  - question type renderer is reserved but not wired to real multi-type backend generation

## 2026-06-11 — human — Add StudyWorkbenchPage P1 design assets

- Scope: design, docs
- Files changed:
  - docs/design-assets/study-workbench/p1-active-learning-flow/
- Behavior changed: none
- Docs updated:
  - added Stitch design references for StudyWorkbenchPage P1 active learning flow
- Validation:
  - design assets copied into docs/design-assets
  - no product code changed
- Risks / Follow-up:
  - Codex 5.4 should use these assets as references only, not copy Stitch HTML directly into production frontend code

## 2026-06-11 — codex — frontend: implement StudyWorkbenchPage P1 active learning flow

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - rewrote `StudyWorkbenchPage` from a three-column information panel into a state-driven active learning flow bound to real `LearningUnit -> Question -> AnswerAttempt -> WeaknessItem` data
  - added clear internal states for loading, answering, submitted-not-final, submitted-final, and completed redirect
  - switched question handling from "only first question" to real per-unit question round progress with `下一题` and final-question `完成本轮`
  - hid feedback, source refs, weakness output, and final actions before submission
  - fetched weakness detail by `weaknessItemId` after submission and rendered readable source refs / weakness empty states
  - added resilient empty/error handling for no unit, no question, question load failure, submit failure, source refs empty, and weakness empty
- Docs updated:
  - appended this worklog entry
  - appended TASK 038 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short --branch` → `## main...origin/main`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - this round does not add LLM / DeepSeek / OCR / multi-document / RAG / FSRS
  - completion currently returns to `/analysis/:documentId`; no separate learning-records page is introduced

## 2026-06-12 — codex — docs: repair Codex Windows launch entry to restore Store update path

- Scope: `docs`
- Files changed:
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - repaired the Start Menu `Codex.lnk` entry outside the repo so future launches resolve to the installed Microsoft Store app `OpenAI.Codex_2p2nqsd0c76g0!App` instead of the unpacked `Downloads\\codex-msix-repack` copy
  - preserved the previous shortcut as `Codex-repack-backup.lnk` for rollback/reference
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `Get-Location` → `D:\\zhifan`
  - ran `git status --short --branch` → `## main...origin/main`
  - ran `Get-AppxPackage -Name '*Codex*'` → installed package `OpenAI.Codex_26.608.1337.0_x64__2p2nqsd0c76g0`
  - ran `Get-Process codex` → current session is still the repack path, confirming the problem source before repair
  - verified repaired shortcut target → `C:\\Windows\\explorer.exe shell:AppsFolder\\OpenAI.Codex_2p2nqsd0c76g0!App`
  - verified backup exists → `C:\\Users\\20634\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Codex-repack-backup.lnk`
- Risks / Follow-up:
  - the current running Codex session was not terminated to avoid interrupting active work; fully switching to the Store build requires closing this session and relaunching Codex from the repaired Start Menu entry
  - if any taskbar or desktop shortcut still points to `Downloads\\codex-msix-repack`, it should be repaired or removed separately

## 2026-06-12 — mimo — docs: sync PRD with latest learning flow decisions

- Scope: `docs`
- Files changed:
  - `docs/PRD.md`
  - `docs/FRONTEND_SPEC.md`
  - `docs/DESIGN.md`
  - `docs/DEV_PLAN.md`
  - `docs/DECISIONS.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - PRD: updated product flow, added page responsibilities (资料中心、学习地图、学习工作台、复习队列), added 资料中心/学习地图/StudyWorkbenchPage responsibilities, added 未掌握点与复习队列 conditions, added 单元完成逻辑 and 全资料完成逻辑, updated page definitions and next-phase priority order, updated success criteria
  - FRONTEND_SPEC: updated route descriptions, updated page requirements for 资料中心/学习地图/StudyWorkbenchPage, added 单元完成逻辑 and 全资料完成逻辑, updated 题型规划 (4 target types, P1 still short-answer/recall), updated next-phase frontend task order
  - DESIGN: updated page structure, added visual principles (资料中心不像后台、学习地图承载导学、学习工作台专注答题), added page responsibility hierarchy, updated StudyWorkbenchPage focus constraints
  - DEV_PLAN: updated next-phase priority order (StudyWorkbenchPage → 学习地图/单元导学 → 单元完成页 → 全资料完成页 → 多题型/LLM), updated P1 task breakdown
  - DECISIONS: appended 4 decisions (学习流程分四个页面, 单元导学属于学习地图, 最后单元完成后进入全资料完成页, 四类题型是目标规划P1仍以短答为主)
  - CHANGELOG_DEV: appended TASK 039 record
- Validation:
  - ran `Get-Location` → D:\zhifan
  - ran `git status --short`
  - docs-only change; no product code changed
- Risks / Follow-up:
  - next step: implement StudyWorkbenchPage visual and responsibility fixes based on these decisions
  - question type renderer is reserved but not wired to real multi-type backend generation

## 2026-06-12 — codex — frontend: tighten StudyWorkbenchPage into a focused training page

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - removed the large learning-map style content block from `StudyWorkbenchPage`, including in-page key points, difficulty reminders, and broad unit guidance
  - rebuilt the page around lightweight context, a single training card, a right-side rules/feedback column, and a bottom action rail
  - kept answering / submitted-not-final / submitted-final state separation while adding optional hint reveal and explicit "我不会，跳过本题" handling on the real answer pipeline
  - preserved real `document -> learning unit -> question -> answer attempt -> weakness item` data loading and existing empty/error boundaries
- Docs updated:
  - appended this worklog entry
  - appended TASK 040 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
  - previewed local route screenshot via isolated headless Chrome on `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`
- Risks / Follow-up:
  - this round only verified the answering state with a local screenshot; submitted states were checked against the implemented state logic and design assets, not through a second automated browser interaction
  - completion still routes back to `/analysis/:documentId`; separate 单元完成页 / 全资料完成页 remain future work

## 2026-06-12 — codex — frontend: align StudyWorkbenchPage visuals to Stitch P1 assets

- Scope: `frontend`, `docs`, `design`
- Files changed:
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `frontend/src/components/layout/Sidebar.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/styles/globals.css`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - rebuilt `StudyWorkbenchPage` against the three Stitch `code.html` references instead of continuing the previous green dashboard style
  - removed the duplicated global pill navigation on `/study/:documentId` by hiding `TopNav` on the study route and letting the page own the document top bar
  - converted `Sidebar` to a fixed full-height left rail that matches the Stitch shell structure more closely
  - switched the study visual token set from green to the blue-gray palette used by the design assets and reworked the page header, hero card, right rail, and bottom training nav accordingly
  - preserved the three real view states: answering, submitted_not_final, submitted_final
- Docs updated:
  - appended this worklog entry
  - appended TASK 041 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
  - previewed local route screenshot via isolated headless Chrome on `http://127.0.0.1:5173/study/doc_2c830f773aae414f94d8c6da434b843b`
- Risks / Follow-up:
  - automated preview in this round verified the answering state visually; submitted states were aligned from the Stitch `code.html` / `screen.png` pairs and retained their state logic, but were not separately clicked through in browser automation
  - shell-level alignment is intentionally limited to the study route and sidebar/topnav styling; no broader app-shell refactor was introduced

## 2026-06-12 — codex — frontend: connect document center upload flow to real API and Stitch shell

- Scope: `frontend`, `docs`, `design`
- Files changed:
  - `frontend/src/pages/UploadPage.tsx`
  - `frontend/src/components/workspace/UploadCard.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/components/layout/AppShell.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - rebuilt the document center page around the Stitch upload-flow asset instead of the old hero-plus-card layout
  - made click-to-select and drag-and-drop upload both call the real `POST /api/documents/upload` API immediately after PDF selection
  - stopped auto-redirecting after upload success so the page can show real `上传中 / 解析中 / 已解析 / 解析失败` states and let the user choose `查看学习地图` or `开始学习`
  - loaded recent documents from the real `GET /api/documents` list API, while overlaying in-memory uploading and failed states for the current interaction
  - preserved current document context by saving the uploaded `documentId` into `document-session` before route jumps
  - aligned the non-study top shell to the Stitch search-header structure and removed the extra rounded content container on `/`
- Docs updated:
  - appended this worklog entry
  - appended TASK 042 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short --branch` → `## main...origin/main`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - the backend upload route is effectively synchronous today, so `解析中` polling only serves as a light fallback path if the document status returns `processing`
  - failed uploads cannot appear in the persisted recent-document list because the backend does not create a failed document record; the page therefore shows the failed item as an in-memory fallback card for the current upload attempt
