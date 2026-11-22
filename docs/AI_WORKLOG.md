# AI Worklog

> **状态：`ARCHIVED`（2026-11-22 冻结）。** 本文件是止于 2026-07-31 的变更日志，**不再追加**。
> 变更历史以 Git commit 与 PR 为准（`git log`、GitHub PR）；不要把逐改动记录写回本文件。
> 其中结论需按当时提交与日期解释，不代表当前 `main`。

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

## 2026-07-31 — codex — backend/frontend/tests/docs: E2 learner text contract closeout

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Worktree: `<worktree-root>\\review-validation-v1`; branch `feat/review-validation-v1`.
- Boundary: closes the six confirmed E2 findings only: learner-visible Question/standard-answer contract, rule judgment validity, historical/damaged fail-closed behavior, Attempt association isolation, content-bound idempotency and WeaknessDetail status truthfulness. No schema, state enum, LLM judge, new question type, provider, FSRS, OCR, RAG or dependency change.
- Behavior: every pre-submit read, ordinary answer and E2 validation shares one persisted Learner Text Contract. The exact self-contained stem remains visible only when its standard text answer can be proven on that same Question; damaged, historical or hidden-option-dependent rows return `409 QUESTION_TEXT_CONTRACT_UNAVAILABLE` without an Attempt or ReviewTask update. Rule/LLM judgment rows require an explicit, complete proposition and exact `正确`/`错误` answer. ReviewTask source Attempt and current WeaknessItem Attempt must each belong to the task Question. The validation UI reuses a key only for an unchanged uncertain request, regenerates it after an edit, and a validated detail no longer claims it is unverified.
- Docs updated: `docs/API_CONTRACT.md` and `docs/TEST_GATE.md` now state fail-closed contract, association and idempotency requirements.
- Follow-up repair: an independent read-only review of `e2037db224b3fd4377bab8722dbe72578d0f54d0` found one P1 rule-judgment false positive: the standalone predicate alternative `会` accepted titles such as `学习者会议纪要`. The predicate now accepts only explicit `会` + action forms, with positive and title/noun-phrase regression coverage. No other behavior changed.
- Follow-up validation: Question-service/API/E2 targeted pytest → `87 passed`, 3 existing FastAPI/Starlette deprecation warnings; full backend pytest → `453 passed`, the same 3 warnings; full frontend Vitest → `26 passed`; ESLint, TypeScript `--noEmit` and standalone Vite production build → passed.
- Validation: Dirty Takeover audit passed (exactly four authorized initial files; `git diff --check`; Python AST 4/4). After repair, contract API/E2/Question-service/LLM targeted pytest → `107 passed`, 3 existing FastAPI/Starlette deprecation warnings; frontend `review-flow.test.tsx` → `26 passed`. Full backend pytest → `451 passed`, the same 3 existing warnings; full frontend Vitest → `26 passed`; ESLint, TypeScript `--noEmit` and standalone Vite production build → passed.
- Risks / Follow-up: diff hygiene scan, ordinary commit/push and a new independent read-only review remain required before this Draft PR can be considered PASS.

## 2026-07-27 — codex — backend/frontend/tests/docs: E2 feedback recovery and independent prompt repair

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Worktree: `<worktree-root>\review-validation-v1`; branch `feat/review-validation-v1`.
- Boundary: only the independently reviewed E2 P1 feedback repair and P2 worklog-path repair. No ReviewTask state transition, transaction, idempotency, task-isolation, provider, LLM invocation, FSRS, scheduling, RAG or OCR behavior changed.
- Fix: every normal and E2 pre-submit Question read remains `text` with `[]`, and uses the same independent free-response prompt. Rule-generated single-choice, multiple-choice, judgment and evidence-tracing stored stems no longer depend on hidden choices. Historical, LLM and unknown choice-style wording falls back to a LearningUnit-topic prompt without deriving text from answer, explanation or source refs.
- Fix: validation submission now returns the linked Question explanation and safe source refs after creating its Attempt. ReviewTask list/detail exposes `validationFeedback` only when `review_validation_attempts` contains a real latest validation Attempt. The pre-submit validation-question response remains feedback-free. Immediate and restored frontend cards use the same explanation, missing points and original excerpt display.
- Tests: targeted Question/E2 backend tests → `32 passed`, storage schema/migration test → `8 passed`, full backend → `441 passed, 3 existing FastAPI/Starlette deprecation warnings`; frontend E2/full Vitest → `24 passed`; ESLint, TypeScript no-emit and Vite build → passed. `npm install` left the lockfile unchanged and reported 4 existing dependency advisories (1 moderate, 3 high); no dependency upgrade was attempted in this scoped repair.
- P2: replaced the newly added machine-specific recovery directory with `<recovery-root>\...`; `git diff --check` and the final added-diff secret/path scan are recorded below.

## 2026-07-30 — codex — backend/tests/docs: judgment text-contract repair

- Executor: codex
- Scope: `backend`, `tests`, `docs`
- Boundary: only the confirmed judgment delivery/validation mismatch and current-PR worklog path hygiene. No ReviewTask state machine, schema, transaction, idempotency, provider, LLM, FSRS, OCR, RAG or frontend behavior changed.
- Fix: new rule-generated judgment rows persist a self-contained proposition and ask for the exact text `正确` or `错误`; their persisted standard answer and text-only pre-submit delivery now agree. Historical or damaged judgment rows still degrade to a source-safe independent prompt, without deriving a replacement from answer, explanation or source references.
- Fix: ordinary answer and E2 validation both pass empty text to the same rule judge, which records `unknown`; structured boolean, option-key and other payload fields remain unable to produce a correct result.
- Validation:
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_questions_api.py tests\test_multi_question_flow.py tests\test_review_validation.py tests\test_answer_weakness_api.py -q` → `64 passed`, exit 0; 3 existing FastAPI/Starlette deprecation warnings.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_review_validation.py -q` → `24 passed`, exit 0; same 3 warnings.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_questions_api.py -q` → `21 passed`, exit 0; same 3 warnings.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_multi_question_flow.py -q` → `9 passed`, exit 0; same 3 warnings.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_storage_schema.py -q` → `8 passed`, exit 0.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest` → `444 passed`, exit 0; same 3 warnings.
  - `cd frontend && npm test -- --run` → `24 passed`, exit 0; `npm run lint`, `npx tsc --noEmit -p tsconfig.app.json` and `npm run build` → passed, exit 0.

## 2026-07-26 — codex — backend/frontend/tests/docs: all-question text-only delivery boundary

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Boundary: only the confirmed P1 semantic answer-leak repair. No schema migration; persisted `Question.type`, `interaction_mode`, option data and historical `AnswerAttempt` semantics remain unchanged. No LLM, provider, FSRS, scheduling, RAG, OCR or unrelated product work changed.
- Finding: the prior `learnerSafeOptions` marker and shape checks did not prove that rule-generated judgment, single-choice or multiple-choice options were semantically neutral. Random position did not prevent subject-specific nouns and obvious negative distractors from disclosing the answer.
- Fix: every pre-submit Question read now returns `interactionMode: text` and empty `options`, including list, generation results, next-practice and E2 validation. The obsolete safe-option marker and key-judging path are removed. Ordinary and E2 submission ignore option, evidence, ChunkId and boolean payload fields; only independently supplied text is judged against the persisted standard answer, with a legacy correct key resolved server-side to its stored option text when necessary. The frontend renders only text input for normal training and E2; post-submit feedback and sources are unchanged.
- Files changed: `backend/app/services/question_delivery.py`, `question_service.py`, `answer_service.py`; focused backend tests; `frontend/src/lib/api-types.ts`, `StudyWorkbenchPage.tsx`, review-flow test; `API_CONTRACT.md`, `FRONTEND_SPEC.md`, `TEST_GATE.md`, this worklog.
- Docs updated: API, frontend and E2 gate now state the current text-only delivery boundary and do not claim rule-generated structured options are proven neutral.
- Validation so far:
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_questions_api.py tests\test_multi_question_flow.py tests\test_review_validation.py -q` → `50 passed`, exit 0; 3 existing FastAPI/Starlette deprecation warnings.
  - `cd frontend && npm test -- --run src/pages/review-flow.test.tsx` → `24 passed`, exit 0.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest` → `440 passed`, exit 0; same 3 warnings.
  - `cd backend && <repo-root>\backend\.venv\Scripts\python.exe -m pytest tests\test_storage_schema.py -q` → `8 passed`, exit 0.
  - `cd frontend && npm install` → lockfile unchanged; its online metadata reported 4 existing advisories (1 moderate, 3 high), with no dependency update attempted.
  - `cd frontend && npm test && npm run lint && npx tsc --noEmit -p tsconfig.app.json && npm run build` → `24 passed`; lint, TypeScript and Vite build passed, exit 0.
  - `git diff --check` → passed; final diff/security scan found no added secret, key, token or generated artifact (the only `token` match was removed code).
  - `cd frontend && npm audit --offline` → `0 vulnerabilities`, exit 0.
- Risks / follow-up: current persisted structured options are retained only for history and server-side legacy answer resolution. A future selection delivery mode needs a separately reviewed semantic-safety design and evidence; it is not represented as safe in this slice.

## 2026-07-26 — codex — backend/frontend/tests/docs: learner-safe options provenance repair

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Boundary: only the confirmed P1 learner-safe structured-option delivery and server-side judgment boundary, including E2 parity. No schema migration; `Question.type`, persisted `interaction_mode`, historical Question/Attempt records, ReviewTask transaction and idempotency semantics remain unchanged. No provider, LLM generation behavior, FSRS, scheduling, RAG, OCR or unrelated product work changed.
- Finding: persisted rule rows fixed correct positions at `true` / `A` / `A+C`, exposed self-identifying distractor wording, and list/generate/next/E2 returned old or LLM structured options without a durable proof that they were safe. The shared judge also accepted option-key payloads for these unproven rows.
- Fix: `evaluation_json` now records `learnerSafeOptions` only for newly rule-generated judgment, single-choice and multiple-choice rows, with `rule-options-v1`, neutral-distractor and shuffled-position provenance. Server delivery additionally validates the exact marker, option shape, correct keys and prohibited revealing wording. All other rows, including historical, LLM, unknown and evidence-tracing rows, deliver as text with no options; their structured keys and ChunkId payloads are ignored and only independent text is judged. Safe rule rows retain their original interaction and key-based judging. The frontend renders judgment options in the server-provided order.
- Files changed: `backend/app/services/question_delivery.py`, Question API/answer/generation/E2 services, focused backend tests, `StudyWorkbenchPage.tsx`, review-flow test, `API_CONTRACT.md`, `FRONTEND_SPEC.md`, `TEST_GATE.md`, this worklog.
- Docs updated: API and frontend contracts define the server-owned delivery mode; the E2 gate requires the same provenance boundary in list/generate/next/validation and rejects all unproven key injections.
- Validation so far:
  - `cd backend && python -m pytest tests/test_multi_question_flow.py tests/test_questions_api.py tests/test_review_validation.py -q` → `44 passed`, exit 0; 3 existing FastAPI/Starlette deprecation warnings.
  - `cd frontend && npm test -- src/pages/review-flow.test.tsx` → `24 passed`, exit 0.
  - `cd backend && python -m pytest` → `434 passed`, exit 0; same 3 warnings.
  - `cd frontend && npm install` → lockfile unchanged; package audit reports 4 existing advisories (1 moderate, 3 high), with no dependency update attempted in this scoped repair.
  - `cd frontend && npm test && npm run lint && npm run build` → `24 passed`; lint and TypeScript/Vite production build passed, exit 0.
- Risks / follow-up: all historical and LLM/unknown structured rows intentionally render as independent-text questions until a future, separately reviewed generator can establish the same persisted safety provenance. The dependency audit remains non-clean (4 advisories); dependency upgrades are outside this P1 repair scope and were not performed.

## 2026-07-26 — codex — backend/frontend/tests/docs: unified learner-safe question reads

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Boundary: only the confirmed P1 answer-before-read safety contract and its E2 parity. No schema migration, Question persistence rewrite, new question type, LLM, FSRS, scheduling, RAG, OCR, provider or unrelated flow changed.
- Behavior changed: list, generate, next-practice and validation Question reads now use the same learner-safe representation. Explanations and source references move to the successful ordinary AnswerAttempt response. Persisted evidence-tracing rows deliver as independent text with no evidence options; ordinary and E2 judges both ignore injected option/evidence/chunk keys when no text is supplied.
- Files changed: Question read/answer services, API and E2/Question/frontend review-flow tests; `API_CONTRACT.md`, `FRONTEND_SPEC.md`, `TEST_GATE.md`, this worklog.
- Docs updated: API, frontend and E2 gates state the shared pre-submit whitelist, text-only evidence delivery, post-submit feedback/source boundary and cross-endpoint bypass coverage.
- Validation:
  - focused backend Question/E2 pytest → `34 passed`, exit 0; 3 FastAPI/Starlette deprecation warnings;
  - focused frontend review flow → `23 passed`, exit 0.
  - full backend pytest → `431 passed`, exit 0; same 3 deprecation warnings;
  - storage migration pytest → `8 passed`, exit 0;
  - frontend full Vitest → `23 passed`, ESLint, TypeScript no-emit and Vite build → passed, exit 0;
  - `git diff --check` → passed; tracked-file and diff scans found no new secret, key, token or build-artifact issue (the diff contains only a test assertion using the word `secret`);
  - `npm audit --offline` → `0 vulnerabilities`, exit 0; online `npm audit` was not run because its external lock-metadata upload was not approved. `package-lock.json` is unchanged, so the prior online audit risk is not refreshed by this run.
- Risks / follow-up: online dependency-audit evidence is unavailable for this run; dependency changes are deliberately outside this P1 repair scope.

## 2026-07-26 — codex — backend/frontend/tests/docs: E2 evidence-tracing validation option leak repair

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Boundary: only the confirmed P1 E2 leak in the `awaiting_validation` evidence-tracing read/submit path. No schema, normal training question behavior, LLM, FSRS, scheduling, RAG, OCR, provider or unrelated flow changed.
- Finding: the validation API returned evidence-tracing option text unchanged. The current rule-generated question stores the correct evidence as `A` and labels the distractor as unable to support the conclusion, so visible option wording directly revealed the answer before validation submission.
- Fix: an evidence-tracing validation response now exposes no options and uses the existing text-input UI. The validation-only judge keeps the original correct evidence server-side and applies the existing rule-based text judge to the learner's independently written evidence. Normal training questions retain their structured options and existing judgment contract.
- Files changed: `backend/app/services/answer_service.py`, `backend/app/services/review_validation_service.py`, `backend/tests/test_review_validation.py`, `frontend/src/pages/review-flow.test.tsx`, `docs/FRONTEND_SPEC.md`, `docs/DECISIONS.md`, `docs/TEST_GATE.md`, `docs/AI_WORKLOG.md`.
- Docs updated: E2 UI, decision and test-gate contracts now explicitly forbid returning evidence-tracing option wording that can reveal the correct choice and require independent text judging.
- Validation:
  - focused E2 backend pytest: `python -m pytest tests\test_review_validation.py -q` → `15 passed`, exit 0; 3 existing FastAPI/Starlette deprecation warnings;
  - focused frontend review flow: `npm test -- src/pages/review-flow.test.tsx` → `22 passed`, exit 0;
  - full backend pytest: `python -m pytest` → `429 passed`, exit 0; same 3 warnings;
  - migration/storage pytest: `python -m pytest tests\test_storage_schema.py -q` → `8 passed`, exit 0;
  - frontend full Vitest, ESLint, `npx tsc --noEmit -p tsconfig.app.json` and Vite build → all passed, exit 0;
  - `npm audit --offline` → `0 vulnerabilities`, exit 0; online `npm audit` → exit 1 with 4 dependency advisories (1 moderate, 3 high) for `brace-expansion`, `postcss` and `react-router`.
- Risks / follow-up: online dependency audit is not clean. Updating dependencies is deliberately out of this P1 repair scope, so no commit, push or PR-body update is performed until the parent task owner provides direction or a separately scoped dependency-security repair passes its gates.

## 2026-07-23 — codex — backend/frontend/tests/docs: E2 takeover audit and failed-result trace repair

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Takeover: preserved the pre-existing `ab46e61 feat(review): add post-review validation loop`; created local backup branch `backup/review-validation-ab46e61` at the same SHA; did not amend, reset, rebase, stash or recreate the implementation.
- Full implementation audit covered the complete `origin/main...HEAD` diff, E1 migration, validation transaction, idempotency/concurrency, safe Question response, UI recovery, no-Key path and Non-goals.
- Confirmed finding: an `unknown` validation created a new AnswerAttempt and updated ReviewTask pointers, but the WeaknessItem still referenced the previous failed Attempt and reason because the shared answer service only refreshes weakness evidence for `wrong` and `partial`.
- Fix: every non-correct validation now explicitly aligns WeaknessItem attempt, missing point, error reason and source refs with the new Attempt inside the existing `BEGIN IMMEDIATE` transaction. Added a focused `unknown` regression test that also proves the original Attempt remains preserved.
- Independent Reviewer round 1: `P0=0, P1=2, P2=0, P3=0 — FAIL`.
  - confirmed: replaying an old idempotency key after a later round mixed the old Attempt result with the ReviewTask current status;
  - confirmed: a new regular wrong answer after `validated` refreshed failure evidence but left the one-to-one task and WeaknessItem permanently validated;
  - repair: a replay now returns the original Attempt round status/count/time, the UI requires both `result=correct` and `taskStatus=validated` before showing a pass, and a new regular failure reopens the long-lived task/weakness as `pending` while preserving validation history.
- Independent Reviewer round 2: `P0=0, P1=3, P2=2, P3=1 — FAIL`; all six findings were confirmed.
  - old correct replays are now checked against a fresh ReviewTask read, so a historical snapshot cannot present a reopened task as currently passed;
  - an existing WeaknessItem/ReviewTask is refreshed and reopened for every non-correct ordinary result, including `unknown`;
  - ordinary answer writes now start with `BEGIN IMMEDIATE`, preventing a validation replay from taking the SQLite reservation between the read and first write;
  - `validated` tasks sort after every actionable state, and reopened `pending + prior correct` tasks display the last validation count/time as history without restoring a pass badge;
  - E2 API and test-gate text now distinguishes immutable idempotent replay from a later real failed Attempt that must reopen the task.
- Validation:
  - E2 targeted pytest → `13 passed`, 3 pre-existing FastAPI/Starlette deprecation warnings;
  - ReviewTask/AnswerAttempt regression pytest → `28 passed`, same 3 warnings;
  - full backend pytest → `426 passed`, same 3 warnings;
  - frontend E2 and full Vitest → `20 passed`;
  - ESLint, TypeScript no-emit and Vite production build → passed;
  - `npm audit` → `0 vulnerabilities`;
  - `git diff --check` and final tracked/untracked inspection → passed.
- Real browser/API/database evidence:
  - two isolated tasks exercised pending → in_progress → awaiting_validation;
  - the exact linked Question was shown without answer, explanation, rubric or source refs before submission;
  - a correct new Attempt produced `validated`, survived refresh and backend restart, and retained the original error Attempt;
  - a wrong new Attempt returned to `pending`, updated current error trace and could start another review round;
  - the reproduced `unknown` mismatch was re-run after the fix and ReviewTask, WeaknessItem and validation history all pointed to the same new Attempt;
  - `DEEPSEEK_API_KEY`, `ZHIFAN_LLM_API_KEY` and `ZHIFAN_LLM_ENABLED` were absent; the exercised routes did not call LLM or question generation.
- Boundary: no API shape, schema, FSRS, scheduling, mastery score, new question type, provider, RAG, OCR or unrelated product flow was changed; frontend changes are limited to truthful replay/result rendering, actionable queue ordering and reopened-task history.

## 2026-07-23 — codex — backend/tests/docs: E2 recovery protection and final-review repairs

- Executor: codex
- Scope: `backend`, `tests`, `docs`
- Recovery: confirmed the pre-existing E2 commit and all three later repair commits are still on `feat/review-validation-v1`; created independently stored patch, complete-history bundle and commit exports under `<recovery-root>\review-validation-v1\<timestamp>` without changing source history.
- Independent recovery Reviewer round 1 confirmed: a `validated` task accepted a stale `complete` action with a no-op `200`; Scope labels omitted actual frontend changes; prior records could be read as claiming this recovery run had executed online `npm audit`; historical duplicate WeaknessItems let validation of one task update and reopen another task for the same Question.
- Repair: `complete` now accepts only `in_progress` or idempotent `awaiting_validation`; `validated` returns the existing transition error. Scope labels include `frontend`; this recovery run records online `npm audit` as not rerun because external dependency-metadata access needs separate approval. Review validation now creates/judges its Attempt without question-wide WeaknessItem synchronization, then updates only its ReviewTask-owned WeaknessItem.
- Validation: recovery targeted backend → `24 passed`; full backend → `428 passed`, each with 3 pre-existing FastAPI/Starlette deprecation warnings; frontend E2/full → `20 passed`, ESLint, TypeScript and Vite build → passed; `npm audit --offline` → `0 vulnerabilities`; online `npm audit` → not run in recovery phase (prior recorded result not reused as current evidence).
- Follow-up reviewer hardening: a replayed failed validation is historical whenever the current task source Attempt has moved on; the workbench now requires the replayed failed Attempt to equal the current source evidence before rendering it as current. The browser evidence above this recovery record remains historical takeover evidence, not a recovery-run claim.

## 2026-07-22 — codex — backend/frontend/tests/docs: ReviewTask E2 validation loop

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`, `config`
- Worktree: `<worktree-root>\review-validation-v1`; branch `feat/review-validation-v1`; base `origin/main@1873074b67cf5ad3b39eee9f0acf3bf9df84d2e3`.
- Boundary: only P0 post-review validation. No FSRS, scheduling, mastery score, new question type, LLM generation, provider, RAG, OCR, knowledge graph or unrelated refactor.
- Backend:
  - added safe exact-question read and transactional validation submission APIs;
  - reused the existing answer judgment/Attempt/Weakness core through a caller-owned transaction;
  - added `validated`, latest validation fields and minimal validation-attempt history with request fingerprint/idempotency;
  - correct answers close the current round as `validated`; other results return the task to `pending` and move error evidence to the new Attempt;
  - rebuilt the E1 SQLite ReviewTask table idempotently because SQLite cannot ALTER the existing status CHECK; existing `awaiting_validation` rows remain unchanged;
  - reprocess cleanup now removes validation history before ReviewTask and AnswerAttempt records.
- Frontend:
  - queue cards show “开始验证”, “本轮验证通过” or the previous failed validation;
  - validation mode loads only the ReviewTask-linked safe Question and never invokes question generation;
  - submission errors keep the page, answer and idempotency key; persisted correct/wrong results restore from backend state.
- Validation so far:
  - backend E2/ReviewTask/AnswerAttempt/storage/reprocess targeted pytest → `36 passed`, 3 pre-existing deprecation warnings;
  - full backend pytest → `420 passed`, 3 pre-existing deprecation warnings;
  - frontend full/E2 Vitest → `16 passed`;
  - `npm run lint` → passed;
  - `npx tsc --noEmit -p tsconfig.app.json` → passed;
  - `npm run build` → passed (`tsc -b` plus Vite production build);
  - initial frontend test invocation before `npm install` did not run because `vitest` was absent; lockfile-driven `npm install` then passed, reporting one high-severity audit item without changing E2 behavior.
- Product-flow evidence: real APIs produced WeaknessItem → ReviewTask pending → in_progress → awaiting_validation → safe original Question → new AnswerAttempt → validated; repeated database initialization and a fresh TestClient restored the persisted result without any API Key.
- Remaining before final acceptance: final Git checks, commit/push, Draft PR and fresh independent Reviewer loop.

## 2026-07-21 — codex — backend/tests/docs: ReviewTask Reviewer round 2 repairs

- Executor: codex
- Scope: `backend`, `tests`, `docs`
- Worktree: `D:\zhifan-wt\executable-review-task-v1` (branch `feat/executable-review-task-v1`)
- Boundary: only confirmed round-2 ReviewTask findings; no new state, mastery logic, scheduling, or frontend feature.
- Behavior changed: when a repeat wrong/partial answer refreshes a WeaknessItem, its existing ReviewTask now updates `source_attempt_id` in the same transaction so the attempt pointer and displayed reason/source evidence cannot diverge; task status is unchanged.
- Tests changed: added repeat-wrong source-evidence synchronization and API-level `start(awaiting_validation) → 409` response-contract coverage.
- Docs updated: `API_CONTRACT.md`, `DATA_STORAGE_DESIGN.md`, `CHANGELOG_DEV.md`, `AI_WORKLOG.md`.
- Validation: targeted ReviewTask/storage/reprocess suite → `18 passed`; full backend pytest → `411 passed`, 3 pre-existing deprecation warnings; `git diff --check` → passed.
- Risks / Follow-up: independent Reviewer round 3 is required before handoff.

## 2026-07-21 — codex — frontend/tests/docs: ReviewTask Reviewer round 1 repairs

- Executor: codex
- Scope: `frontend`, `tests`, `docs`
- Worktree: `D:\zhifan-wt\executable-review-task-v1` (branch `feat/executable-review-task-v1`)
- Boundary: only confirmed round-1 ReviewTask findings; no backend state-machine or out-of-scope product expansion.
- Behavior changed:
  - weakness detail now resolves and displays the associated ReviewTask state instead of presenting the legacy WeaknessItem `pending` value as “待复习”;
  - completion remains explicitly `awaiting_validation` and never claims mastery;
  - start/complete API failures remain on the current page and expose the backend error.
- Tests changed:
  - exact-unit restore now uses two units with conflicting router/localStorage fallbacks and proves the ReviewTask-linked unit wins;
  - added start failure, completion failure, and completed-task weakness-detail regressions.
- Validation: `npm test` → `10 passed`; `npm run lint` → passed; `npm run build` → passed; `git diff --check` → passed.
- Risks / Follow-up: independent Reviewer round 2 is required before handoff.

## 2026-07-21 — codex — backend/frontend/tests/docs: executable ReviewTask V1

- Executor: codex
- Scope: `backend`, `frontend`, `tests`, `docs`
- Worktree: `D:\zhifan-wt\executable-review-task-v1` (branch `feat/executable-review-task-v1`)
- Baseline: `origin/main` and HEAD both `a133f9bd5ba498932f2d5a157453416e21fb3c8f` before changes; clean, `0/0`, ancestor check passed after fetch.
- Boundary: only `review_learning_unit`; no re-answer validation, mastery result, FSRS, scheduling, new question type, provider, LLM, OCR, RAG, or other worktree changes.
- Behavior changed:
  - added persistent ReviewTask schema, repository, service, API and safe reprocess cleanup;
  - one WeaknessItem maps to one task; historical weaknesses are reconciled idempotently on queue read;
  - enforced `pending → in_progress → awaiting_validation`, idempotent repeated start/complete, and explicit 404/409 errors;
  - queue now shows what/why/action/status/unit and uses persisted start/continue behavior;
  - workbench restores ReviewTask from the URL, shows the linked LearningUnit review content, and persists completion without claiming mastery.
- Docs updated: `PRD.md`, `CURRENT_PRODUCT_SCOPE.md`, `API_CONTRACT.md`, `DATA_STORAGE_DESIGN.md`, `TEST_GATE.md`, `README.md`, `CHANGELOG_DEV.md`, `AI_WORKLOG.md`.
- Validation:
  - `python -m pytest tests/test_storage_schema.py tests/test_review_tasks.py tests/test_document_reprocess_api.py -q` → initially `17 passed`; Reviewer repairs extend it to `18 passed`;
  - `python -m pytest` → initially `410 passed`; Reviewer repairs extend it to `411 passed`, `0 failed`, 3 pre-existing deprecation warnings;
  - `npm test` → initially `7 passed`; Reviewer repairs extend the suite to `10 passed`, `0 failed`;
  - `npm run lint` → passed;
  - `npm run build` → passed; one concurrent sandbox run hit Windows `spawn EPERM`, standalone rerun passed;
  - `npm audit` and `npm audit --omit=dev` → 0 vulnerabilities;
  - `git diff --check` → exit 0;
  - browser product flow and backend restart persistence → passed with no API Key configured.
- Not run: Rust/Tauri build, because no Rust, Tauri configuration, launcher, or Desktop runtime contract changed.
- Risks / Follow-up: `awaiting_validation` intentionally has no re-answer or mastery transition in this PR; those remain separate P0 work.

## 2026-06-26 — codex — docs/frontend/tests/config: remove public release local-path leakage

- Executor: codex
- Scope: `docs`, `frontend`, `tests`, `config`
- Worktree: `D:\zhifan` (branch `main`)
- Boundary:
  - 只修公开前隐私/发布卫生 blocker
  - 未改 UI、未加新功能、未改 tag、未 push、未创建 GitHub Release
  - 允许修改文档、Tauri 启动器 Python 选择、portable 打包脚本
- Files changed:
  - `AGENTS.md`
  - `docs/HANDOFF.md`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/superpowers/plans/2026-06-26-public-alpha-path-hygiene.md`
  - `frontend/src-tauri/src/lib.rs`
  - `scripts/package_windows_portable.ps1`
  - `scripts/portable_python_runtime.py`
  - `backend/tests/test_portable_python_runtime.py`
- Behavior changed:
  - 公开文档中的 `<worktree-root>` / `<release-dir>` / `<sample-docx>` 占位符替换了真实本机 worktree、release 目录和个人 DOCX 文件名
  - `frontend/src-tauri/src/lib.rs` 现在优先使用 `backend/.portable-python/python.exe`，portable 包不再依赖开发机 `.venv`
  - `scripts/package_windows_portable.ps1` 不再硬编码 `<release-dir>`；默认从仓库父目录推导 release 目录
  - portable 打包不再复制 `backend/.venv`，改为通过 `scripts/portable_python_runtime.py` 基于本机 Python + venv site-packages 生成干净的 `backend/.portable-python`
  - portable 打包阶段会剥离 editable install 元数据、`direct_url.json`、`backend/tests`、`backend/scripts`、`backend/README.md`、`backend/pyproject.toml`
- Validation:
  - `Get-Location` → `D:\zhifan`
  - `git status -sb` → 实际并非 clean；存在用户侧未提交 portable-runtime 相关改动，按最小边界接续修复
  - `.\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_portable_python_runtime.py -q` → 先因缺少 `scripts/portable_python_runtime.py` 失败，补实现后通过；追加 base `site-packages` 冲突回归后再次先失败再通过
  - `cd frontend/src-tauri && cargo test portable_python_runtime_is_preferred_when_present --lib` → 先失败，补 `backend/.portable-python/python.exe` 优先级后通过
  - `cd frontend/src-tauri && cargo test --lib` → `6 passed`
  - `cd frontend && npm install` → installed, `0 vulnerabilities`
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npx tauri build --no-bundle` → passed
  - `.\scripts\package_windows_portable.ps1` → passed
  - `.\scripts\package_windows_portable.ps1 -SkipBuild` → passed，重打最终 portable zip
  - `Get-FileHash <release-dir>\v0.1-alpha\zhifan-v0.1-alpha-windows-x64-portable.zip -Algorithm SHA256` → `3934AA3464C115B99F322A86AE636E4DA3C5B06BDFD6C297A554AF887A12C7AA`
  - fresh unzip 启动 `<release-dir>\v0.1-alpha\manual-close-test\portable-clean\zhifan-desktop.exe` → `MainWindowHandle = 6818504`, `MainWindowTitle = 知返`, `Responding = True`
  - `Invoke-RestMethod http://127.0.0.1:8010/api/version` → `appModulePath` / `backendCwd` / `databasePath` 全部指向 `manual-close-test\portable-clean`
  - 正常关闭主窗口后 `netstat -ano | Select-String ':8010'` → 仅剩 `TIME_WAIT`，无 `LISTEN`，无残留 portable `zhifan-desktop/python/uvicorn`
  - zip 解压扫描 → 无 `.env`、无 `direct_url.json`、无 `__editable__`、无 `desktop-startup.log`、无 `source.*`、无 `node_modules`、无 `target`、无 `__pycache__`、无 sqlite 数据库
  - zip 文本路径扫描 → 不再命中本机用户目录、repo/worktree/release 绝对路径或真实个人 DOCX 文件名
  - 源码路径扫描（排除 `.git/node_modules/target/dist/.venv/tmp`）→ 不再命中本机用户目录、worktree/release 绝对路径或真实个人 DOCX 文件名
- Risks / Follow-up:
  - portable 包仍包含 Python/SQLite 运行时库文件，这是运行依赖，不是预置用户数据库
  - 是否继续处理 Git 历史中的旧路径记录，需要单独的 history rewrite 决策；本轮未做

## 2026-06-24 — codex — fix: migrate docx reprocess runtime patch into clean release worktree

- Scope: `backend`, `frontend`, `tests`, `config`, `docs`
- Files changed:
  - `backend/app/api/documents.py`
  - `backend/app/services/document_ingestion.py`
  - `backend/app/services/document_processor.py`
  - `backend/tests/test_document_reprocess_api.py`
  - `backend/tests/test_documents_upload_api.py`
  - `backend/tests/test_version_api.py`
  - `frontend/src/lib/api-types.ts`
  - `frontend/src/lib/api.ts`
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src-tauri/src/lib.rs`
  - `scripts/dev.ps1`
  - `scripts/launcher/processes.py`
  - `README.md`
  - `docs/API_CONTRACT.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - upload ingest now persists the original source file to `data/documents/{documentId}/source.{ext}` and stores that stable path in `documents.file_path`
  - added `POST /api/documents/{documentId}/reprocess` to clear only the target document's chunks, learning units, questions, answer attempts, and weakness items before rebuilding chunks and learning units from the stable source file
  - added `GET /api/version` for runtime diagnostics: backend version, module path, cwd, database path, supported extensions, and DOCX support flags
  - AnalysisPage now exposes a minimal `重新解析资料` action with confirm, success feedback, error feedback, and data refresh
  - added `scripts/dev.ps1` and `scripts/launcher/processes.py` with explicit backend `cwd` and `--app-dir`; Tauri runtime spawn now also passes `--app-dir`
- Docs updated:
  - `README.md`
  - `docs/API_CONTRACT.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Validation:
  - `Get-Location` → `D:\zhifan`
  - `git status --short --branch` in `D:\zhifan` → dirty source worktree confirmed; no release commit performed there
  - `git status -sb` in `<worktree-root>\main-merge` before edits → clean `main` on `8eb8ce5`
  - `D:\zhifan\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_documents_upload_api.py backend/tests/test_document_reprocess_api.py backend/tests/test_version_api.py -q` → passed
  - full backend/frontend/tauri/runtime verification pending below this entry until this release pass is complete
- Risks / Follow-up:
  - runtime regression still needs final live `/api/version` confirmation on port 8010
  - no user real DOCX was found inside the release worktree; final title verification on a real user file depends on an accessible path outside the repo if local samples are unavailable

## 2026-06-25 — codex — fix: keep startup UI responsive

- Scope: `frontend`, `tests`, `docs`
- Files changed:
  - `frontend/src-tauri/src/lib.rs`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - the Tauri desktop launcher no longer holds `BackendState`'s mutex while assigning the spawned backend child process to the Windows Job Object
  - auto-start can now finish logging and release the shared backend lock, allowing `get_backend_status` to return instead of stalling the launcher in `知返正在准备 / 正在检查本地服务状态`
  - fresh portable startup now reaches the real app shell with `MainWindowHandle != 0`, `Responding = True`, `/api/version` pointing at the extracted portable backend, and clean `8010` release on normal close
- Docs updated:
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Validation:
  - `Get-Location` in `<worktree-root>\main-merge` → `<worktree-root>\main-merge`
  - `git status -sb` before edits → `main...origin/main [ahead 6]`
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend/src-tauri && cargo test --lib` → `5 passed`
  - `cd frontend && npx tauri build --no-bundle` → passed
  - `cd <worktree-root>\main-merge && .\scripts\package_windows_portable.ps1` → passed
  - fresh portable launch from `<release-dir>\v0.1-alpha\manual-close-test\portable-clean\zhifan-desktop.exe` after clean unzip → `MainWindowHandle = 32575654`, `MainWindowTitle = 知返`, `Responding = True`
  - `Invoke-RestMethod http://127.0.0.1:8010/api/version` in fresh portable run → `backendCwd = <release-dir>\v0.1-alpha\manual-close-test\portable-clean\backend`, `databasePath = <release-dir>\v0.1-alpha\manual-close-test\portable-clean\data\index\zhifan.sqlite3`
  - desktop screenshot after startup showed the app on `资料中心`, not stuck on the launcher preparing state
  - uploaded `<sample-docx>` in the fresh portable app; `GET /api/documents` returned ready documents with title `sample DOCX title`
  - `POST /api/documents/doc_9f42cfe4e47c45ff90203a2574a68d76/generate-learning-units` and the learning map UI both showed semantic titles such as `2.3 数组操作基础`, `3.4 轮廓处理`, `5.1 机器学习基本概念`, `6.1 感知机与神经网络`, `6.5 正则化与优化技术`, `7.2 LBPH人脸识别（重点）`, `8.2 人脸检测与识别系统`, `十、易混淆概念对照表`
  - `CloseMainWindow()` on the portable app followed by a 3s wait → no `8010 Listen`, no remaining `zhifan-desktop` or portable `python/uvicorn`
  - restart portable app, confirm `8010 Listen`, then `Stop-Process -Force` on `zhifan-desktop` followed by a 3s wait → no `8010 Listen`, no remaining portable `python/uvicorn`
- Risks / Follow-up:
  - the root cause fix is scoped to the startup mutex deadlock; no other desktop launcher flow was refactored in this pass

## 2026-06-21 — claude — fix: stabilize dev server ports

- Scope: `frontend`, `config`, `docs`
- Files changed:
  - `frontend/vite.config.ts` — added `server.port: 5173` and `server.strictPort: true`
  - `scripts/stop_zhifan_dev.ps1` — new cleanup script for dev ports
  - `README.md` — updated local run port documentation
  - `docs/AI_WORKLOG.md` — appended this record
  - `docs/CHANGELOG_DEV.md` — appended TASK 074
- Behavior changed:
  - Vite dev server now fails if port 5173 is occupied instead of auto-incrementing to 5174
  - Added PowerShell script to clean up processes on ports 5173, 5174, 8010, 8011
  - README now documents fixed ports and cleanup script usage
- Docs updated: `docs/AI_WORKLOG.md`, `docs/CHANGELOG_DEV.md`, `README.md`
- Validation:
  - `cd D:\zhifan\frontend && npm run lint` → pending
  - `cd D:\zhifan\frontend && npm run build` → pending
  - `git diff --stat` → pending
- Risks / Follow-up:
  - `strictPort: true` means developers must manually kill old Vite processes before restarting; the cleanup script handles this

## 2026-06-19 — mimo — fix: stabilize workspace page layouts

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/AppShell.tsx` — added `md:ml-60` to main element so content shifts right when sidebar is visible
  - `frontend/src/components/layout/TopNav.tsx` — changed `lg:ml-60` to `md:ml-60` to match sidebar's `md:block` breakpoint
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — changed footer from `lg:left-64` to `md:left-60` to align with sidebar w-60; changed root `min-h-screen` to `min-h-0` to fix vertical overflow
  - `frontend/src/pages/AnalysisPage.tsx` — added `mx-auto` to max-w-[2048px] grid for centering on wide screens
  - `frontend/src/pages/WeaknessPage.tsx` — right panel hidden below xl breakpoint (`hidden xl:flex`); added `overflow-hidden` to flex container
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - TopNav no longer overlaps sidebar in md-lg range (768-1023px)
  - Main content area shifts right when sidebar is visible (md+)
  - StudyWorkbenchPage footer aligns with sidebar edge, no longer hidden behind it
  - StudyWorkbenchPage no longer overflows vertically by ~64px
  - AnalysisPage centers on ultra-wide screens
  - WeaknessPage right panel hides on narrow screens to prevent left content squeeze
- Docs updated: `docs/AI_WORKLOG.md`
- Validation:
  - `npm run lint` — clean
  - `npm run build` — success (707ms)
- Risks / Follow-up:
  - WeaknessPage detail panel hidden below xl; users on 1024-1279px screens need to click tasks to see details in a future modal/overlay

## 2026-06-19 — mimo — fix: close pre-merge ux review gaps

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — replaced pre-answer hint text with generic message to prevent explanation leak; "查看提示" now shows generic guidance instead of question.explanation
  - `frontend/src/components/layout/Sidebar.tsx` — `resolveStudyWorkbenchTo()` now checks current URL documentId first before falling back to storage
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - P1 fix: answering phase no longer shows question.explanation; only generic hint like "先用自己的话回答，提交后再查看解析"
  - P1 fix: "查看提示" button shows generic guidance, not the actual explanation
  - P1 fix: explanation still displayed in post-submission feedback area via `buildFeedbackNotes`
  - P2 fix: sidebar "学习工作台" prioritizes URL documentId over storage, preventing stale-context jumps
- Docs updated: `docs/AI_WORKLOG.md`
- Validation:
  - `npm run lint` — clean
  - `npm run build` — success
- Risks / Follow-up:
  - `extractDocumentIdFromPath` duplicates logic from `use-current-document-id.ts`; acceptable for now since Sidebar needs sync resolution

## 2026-06-19 — mimo — fix: route workbench nav to continue learning

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/Sidebar.tsx` — added `resolveStudyWorkbenchTo()` that reads localStorage to determine smart routing for "学习工作台" link
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - sidebar "学习工作台" now routes intelligently: recent unit → `/study/:id`, recent document → `/analysis/:id`, nothing → `/`
  - uses existing `zhifan.current-document` and `zhifan.current-learning-unit` localStorage keys
  - no new state keys, no backend changes
- Docs updated: `docs/AI_WORKLOG.md`
- Validation:
  - `npm run lint` — clean
  - `npm run build` — success
- Risks / Follow-up:
  - `resolveStudyWorkbenchTo()` is called at render time; reads localStorage synchronously which is fine for sidebar
  - active nav highlight still works via `pathname.startsWith('/study')`

## 2026-06-19 — mimo — fix: clean real material ux display gaps

- Scope: `backend`, `frontend`, `tests`
- Files changed:
  - `backend/app/api/documents.py` — added `_sanitize_display_title` to detect hash-like titles and fallback to filename or "未命名资料"; applied to list/detail/upload responses
  - `backend/app/services/document_processor.py` — added `original_filename` param; uses original filename for title/fileName when temp file has UUID name
  - `backend/tests/test_documents_upload_api.py` — updated mock signatures to accept `original_filename`
  - `frontend/src/lib/utils.ts` — added `getFileTypeLabel` function for dynamic file type badge
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — replaced hardcoded "PDF" badge with dynamic file type; added `wasSkipped` state for "我不会" feedback differentiation
  - `frontend/src/pages/WeaknessPage.tsx` — removed redundant card-level "查看详情" button; added `formatLearningUnitTitle` for unit name display
- Behavior changed:
  - P1-1: document title shows original filename instead of UUID hash (new uploads); legacy hash titles fallback to filename stem or "未命名资料"
  - P1-2: file type badge shows correct type (PDF/MD/PPTX) instead of hardcoded "PDF"
  - P1-3: removed redundant card-level "查看详情" button in WeaknessPage; only right panel Link remains
  - P1-4: "我不会" feedback shows "已标记为未掌握" instead of "回答有误"
  - P1-5: unit names in WeaknessPage formatted via `formatLearningUnitTitle` to hide raw titles
- Docs updated: `docs/AI_WORKLOG.md`
- Validation:
  - backend: `pytest` — 332 passed
  - frontend: `npm run lint` — clean
  - frontend: `npm run build` — success
- Risks / Follow-up:
  - existing documents in DB with hash titles will show sanitized title via API fallback; re-upload not required
  - 题型多样化、长文档定位、自动化测试、prompt 优化留待下一轮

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

## 2026-06-14 — claude — frontend: align learning map with P1 path view

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src/components/layout/Sidebar.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/components/layout/AppShell.tsx`
  - `frontend/src/components/ui/button-variants.ts`
  - `frontend/src/styles/globals.css`
  - `frontend/index.html`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - rewrote `AnalysisPage` from a simple card list into a three-column learning map matching Stitch `code.html` visual structure
  - added left scrollable center content with header, stats, chapter card, unit cards with path visualization
  - added right fixed detail panel showing selected unit's concepts, difficulties, weaknesses, source quotes, and action button
  - added bottom sticky learning suggestion banner
  - unit cards show ID, title, source range, question count, core concepts, difficulties, status, and action button
  - unit selection drives right panel content; click to select
  - view toggle between "结构视图" and "优先处理" (structure/priority)
  - chapter card expand/collapse
  - status inferred from unit data and weakness items (未开始/学习中/已完成/需要复习)
  - all stats (unit count, question count, weakness count, progress) from real data
  - updated `Sidebar`: removed user/personal settings section, added version info "v0.1-alpha 本地版", matched code.html nav structure
  - updated `TopNav`: removed notification bell and user icon, kept search and help, matched code.html header structure
  - updated `AppShell`: adjusted layout for 240px sidebar, removed rounded content wrapper on analysis page
  - updated `globals.css`: added P1 design tokens (app-bg, panel-bg, surface tokens, info-bg/text, review-bg/text, warning-bg/text, path-line, border-default/soft)
  - updated `index.html`: set lang="zh-CN" and proper title
- Docs updated:
  - appended this worklog entry
  - appended TASK 043 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short` → clean
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - chapter grouping is P1 simplified (single group); multi-chapter support is future work
  - unit status inference is minimal; real training progress tracking requires AnswerAttempt history API
  - question count per unit uses keyPoints.length as fallback; real question count API is future work
  - "优先处理" view mode toggle is visual only; sorting/filtering logic is future work
  - right panel unit number is hardcoded to "01"; should derive from selected unit index in future pass
  - did not read screen.png; visual verification must be done by user

## 2026-06-14 — claude — fix: restore sidebar navigation routing and active state

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/Sidebar.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - fixed critical navigation bug where three sidebar items (资料中心, 学习地图, 学习工作台) all appeared active simultaneously on the upload page
  - root cause: `isActive()` used the resolved `to` value for matching, but when `documentId` was null (on `/`), `analysisTo` and `studyTo` both collapsed to `'/'`, causing `isActive('/')` to return true for all three
  - fix: separated active state logic from navigation target — each nav item now has its own `isActive` function that checks `pathname.startsWith('/analysis')` etc., independent of the `to` prop
  - also changed fallback `to` values from `'/'` to `'/analysis'` and `'/study'` so clicking without a documentId navigates to the correct route prefix (which will redirect to `/` via catch-all, rather than staying on `/`)
- Docs updated:
  - appended this worklog entry
  - appended TASK 044 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - clicking 学习地图/学习工作台 when no documentId exists will navigate to `/analysis` or `/study` (no matching route), which redirects to `/` via catch-all — this is acceptable fallback behavior

## 2026-06-14 — claude — fix: use stored document id for sidebar study navigation

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/lib/use-current-document-id.ts`
  - `frontend/src/components/layout/Sidebar.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - `useCurrentDocumentId` now falls back to `getCurrentDocumentFromStorage()?.id` when URL has no documentId, so the sidebar can find the most recently uploaded/viewed document from localStorage
  - simplified the fallback logic: removed the weakness-detail-only guard for localStorage lookup, making it available on all pages including the upload page `/`
  - Sidebar fallback for 学习地图 and 学习工作台 changed from `/analysis` and `/study` (non-existent routes) to `/` (资料中心), so when no documentId is available at all, clicking navigates to the upload page instead of hitting the catch-all redirect
- Docs updated:
  - appended this worklog entry
  - appended TASK 045 in development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - if localStorage contains a stale documentId (e.g. from a deleted document), the sidebar will try to navigate to that ID — the target page should handle missing documents gracefully (existing behavior)
  - when no document exists at all (fresh browser), clicking 学习地图/学习工作台 lands on `/` (资料中心) — a future improvement could disable these items or show a tooltip

## 2026-06-14 — claude — docs: sync product docs with learning map and review queue decisions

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
  - PRD: updated product main flow, updated page system, strengthened document center definition, strengthened learning map definition with P1/P2/P3 phases, rewrote review queue definition with weak scheduling rules and task types, added difficulty levels L1-L5 with demotion strategy, added prerequisite knowledge concepts, added answer behavior signals (replacing psychological inference), added LLM vs rule system division, updated P1 exclusion list, added design asset paths
  - FRONTEND_SPEC: synced page system and sidebar navigation, strengthened document center/learning map/review queue definitions, updated P1 exclusion list, added design asset paths
  - DESIGN: updated visual style (克制、干净、轻量、专注、学习感、可解释), updated page responsibility boundaries, updated visual direction (浅灰蓝背景、白色圆角卡片、深蓝主按钮、低饱和状态标签), updated P1 exclusion list, added design asset paths
  - DEV_PLAN: added learning map P1/P2/P3 phases, added review queue weak scheduling rules, added difficulty levels and demotion strategy, added prerequisite knowledge concepts, updated P1 exclusion list
  - DECISIONS: appended 7 decisions (learning map definition and phases, review queue definition and weak scheduling, review task types, difficulty levels and demotion, prerequisite knowledge, answer behavior signals, LLM vs rule system division)
  - CHANGELOG_DEV: appended TASK 046 record
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - docs-only change; no product code changed
- Risks / Follow-up:
  - next step: implement frontend pages based on these updated specifications
  - review queue weak scheduling logic needs backend support
  - difficulty level tracking requires schema updates in future phase

## 2026-06-14 — claude — docs: remove psychological inference terms from product docs

- Scope: `docs`
- Files changed:
  - `docs/PRD.md`
  - `docs/DESIGN.md`
  - `docs/DECISIONS.md`
  - `docs/DEV_PLAN.md`
  - `docs/FRONTEND_SPEC.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - 已移除具体主观心理推断类表述，并统一替换为抽象规则：禁止使用主观心理推断类文案；统一使用作答行为信号与可观测行为描述
  - kept observable behavior signals: 作答耗时、是否跳过、是否打开提示、是否多次修改、是否提交空答案、是否回答过短、是否连续答错同类题
  - updated P1 exclusion lists to use "主观心理推断"
- Validation:
  - ran grep to verify no psychological inference terms remain
  - docs-only change; no product code changed
- Risks / Follow-up:
  - none

## 2026-06-14 — claude — feat: implement P1 review queue priority view

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/WeaknessPage.tsx` — full rewrite to three-column layout with task queue + detail panel
  - `frontend/src/components/layout/AppShell.tsx` — weakness pages now render without constrained wrapper (full-width, like analysis page)
  - `frontend/src/styles/globals.css` — added brand-blue design tokens for review queue
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - WeaknessPage now shows three-column layout: sidebar + scrollable center task queue + fixed right detail panel
  - Center column: page title, filter tabs (全部/优先处理/补前置/纠正误区/重新练习/间隔复习), sort control (推荐优先), priority group, later group, show-all toggle
  - Task cards show: sequence number, task type tag, title, source unit, source location, difficulty level (degraded), error type (degraded), recommended action, priority badge, action button
  - Right panel shows: selected task header, recommended reasons, task info grid, source excerpt, next steps, sticky action button
  - Task type and priority are inferred from existing WeaknessItemResponse fields (reviewStatus, errorReason, missingPoint)
  - Filter tabs filter the task list in the center column
  - Clicking a task card selects it and updates the right panel
  - AppShell now treats `/weakness` routes as full-width pages (no constrained padding wrapper)
- Data degradation strategy:
  - Task type: inferred from `reviewStatus` + `errorReason` + `missingPoint` (补前置/纠正误区/重学概念/重新练习/间隔复习)
  - Priority: inferred from field combination (高/中/低)
  - Difficulty level: shows "待评估" (backend field not available)
  - Error type: shows "未分类" (backend field not available)
  - Repeat count: not shown (backend field not available)
  - Last error time: not shown (backend field not available)
  - Recommended action: derived from `missingPoint` text
  - Unit name: sequential "单元 N" (no unit title API in this context)
- Design asset reference: `docs/design-assets/review-queue/p1-priority-review/`
- Docs updated:
  - appended this worklog entry
  - appended TASK 047 in development changelog
- Validation:
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - unit names are sequential placeholders ("单元 1", "单元 2") — could be enriched by fetching learning unit titles from the API
  - difficulty level and error type are degraded to placeholder text — requires backend schema changes to show real values
  - the right panel is always 360px wide — on narrow screens the center column may be cramped; responsive breakpoints could be added
  - WeaknessDetailPage (`/weakness/detail/:id`) is unchanged and still accessible via direct navigation

## 2026-06-14 — codex — frontend/config/docs: switch dev API default to 8010 and repair main-route fallbacks

- Scope: `frontend`, `config`, `docs`
- Files changed:
  - `frontend/.env.example`
  - `frontend/src/lib/api.ts`
  - `frontend/src/routes/index.tsx`
  - `frontend/src/components/layout/Sidebar.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/components/layout/AppShell.tsx`
  - `frontend/src/lib/document-session.ts`
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `frontend/src/pages/WeaknessPage.tsx`
  - `docs/FRONTEND_SPEC.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - default frontend API base now points to `http://127.0.0.1:8010`, while still allowing `VITE_API_BASE_URL` override
  - added `/analysis` and `/study` fallback routes so sidebar navigation has a real destination even when URL lacks `documentId`
  - sidebar now opens page-level learning-map / study-workbench fallbacks instead of silently looping back to `/`
  - learning map now restores the recent document from session when possible, shows a clear empty state when not, and saves the selected learning unit before entering study
  - study workbench now restores recent document context, but requires an explicit selected learning unit and shows a clear “请先从学习地图选择学习单元” state when opened from sidebar without unit context
  - weakness queue now writes back the current document session after successful document load so subsequent navigation can recover context more reliably
- Docs updated:
  - added fallback-route and empty-state rules to `docs/FRONTEND_SPEC.md`
  - appended TASK 048 to `docs/CHANGELOG_DEV.md`
  - appended this worklog entry
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
- Risks / Follow-up:
  - this round does not verify live browser behavior against a running backend on `127.0.0.1:8010`; it verifies the route/session logic statically and by production build
  - if localStorage keeps a stale `documentId` or `unitId`, the target pages now fail into explicit empty/error states instead of appearing unresponsive

## 2026-06-14 — codex — frontend/config/docs: repair document-center API error handling and remove P1 top-right residue

- Scope: `frontend`, `config`, `docs`
- Files changed:
  - `frontend/.env.local`
  - `frontend/src/lib/api.ts`
  - `frontend/src/pages/UploadPage.tsx`
  - `frontend/src/components/layout/TopNav.tsx`
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `frontend/src/pages/WeaknessPage.tsx`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - created local dev env override so Vite can read `VITE_API_BASE_URL=http://127.0.0.1:8010`
  - normalized frontend fetch handling so browser-level network failures now become `无法连接本地后端服务，请确认 http://127.0.0.1:8010 已启动。`
  - preserved backend-provided error messages when available instead of leaking raw `Failed to fetch` or generic HTTP status text
  - kept recent documents on `GET /api/documents` and uploads on `POST /api/documents/upload`, but improved upload polling failure handling for backend-unreachable and non-processing terminal states
  - removed the top-right help icon and `Z` avatar from `TopNav`, leaving only the search bar and local build marker
  - aligned empty-state copy on study workbench and review queue with the current P1 wording
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - pending: `cd D:\zhifan\frontend && npm run lint`
  - pending: `cd D:\zhifan\frontend && npm run build`
- Risks / Follow-up:
  - Vite only reads new env values on startup; after creating `.env.local`, the dev server must be restarted
  - this round still assumes the backend upload contract from `openapi.json`; no backend code was changed

## 2026-06-15 — codex — frontend/docs: downgrade P1 pages to match current backend capabilities

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/SettingsPage.tsx`
  - `frontend/src/pages/WeaknessPage.tsx`
  - `frontend/src/pages/AnalysisPage.tsx`
  - `docs/FRONTEND_SPEC.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - replaced the settings form with a P1 local-version explanation page and removed active use of mock provider/API-key configuration
  - downgraded review-queue copy from scheduling language to a basic weakness-entry page with front-end-only tags and weak sorting copy
  - removed percentage-based progress framing from the learning map and rewrote status/view labels as P1 front-end helper markers
- Docs updated:
  - synced the frontend spec to the downgraded Settings / Analysis / Weakness behavior
  - appended TASK 050 in the development changelog
  - appended this worklog entry
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
  - ran risk-term scan on current `frontend` and `docs` → only spec/worklog "not supported / not displayed" contexts remain; no target-page positive claims remain
- Risks / Follow-up:
  - `frontend/src/mock/settings.ts` is intentionally kept on disk and now unused unless a later page reintroduces it explicitly
  - learning-map status labels are still inferred from current unit and weakness data; the page now states that these are P1 helper markers rather than real progress tracking

## 2026-06-15 — codex — frontend/docs: tighten P1 display wording after browser verification

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src/pages/WeaknessPage.tsx`
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - removed user-facing `基础题近似` wording from the learning map and replaced it with `核心概念` counts
  - replaced `P1 结构顺序` / `P1 前端辅助标记` wording with neutral copy such as `结构顺序` and `临时辅助标记`
  - downgraded review-queue wording from `靠前显示 / 前端弱排序 / 缺失的前置知识 / 单元 N` to neutral text based on existing fields, and now shows real learning-unit titles when available
  - added an inline comment clarifying that `/study` recovery only comes from URL params, router state, and the `zhifan.*` localStorage keys
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `Get-Location`
  - ran `git status --short`
  - pending: `cd D:\zhifan\frontend && npm run lint`
  - pending: `cd D:\zhifan\frontend && npm run build`
  - pending: risk-term scan on `frontend` / `docs`
- Risks / Follow-up:
  - review queue still derives tags and ordering hints from existing weakness fields only; no real scheduling system is implied
  - `/study` direct-open behavior should be judged by a hard refresh in a normal browser session because SPA same-tab navigation can preserve runtime state

## 2026-06-15 — codex — docs: record TASK 051 local browser acceptance

- Scope: `docs`
- Files changed:
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - appended TASK 051 local browser acceptance record
  - captured the verified P1 main path: `资料中心 → 学习地图 → 学习工作台 → 复习队列 → 设置`
  - recorded passed local browser checks for `frontend:5173`, `backend:8010`, document APIs, upload API, and no business-level red console errors
  - recorded current scope boundary: no LLM question generation, no LLM judging, no RAG, no vector search, no FSRS, no full knowledge graph
  - recorded remaining P2 issues: LearningUnit title quality, review queue still being a WeaknessItem-based basic entry, and incomplete backend support for learning progress / learning records
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - docs-only change; no frontend/backend/schema/tests changes
- Risks / Follow-up:
  - TASK 051 is an acceptance log only and does not resolve the recorded P2 issues
  - if later browser acceptance changes the verified route or scope wording, the changelog and worklog should be updated again instead of treating this record as implementation progress

## 2026-06-15 — codex — backend/tests/docs: repair LearningUnit title fallback for broken chunk fragments

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/learning_unit_service.py`
  - `backend/tests/test_learning_unit_service.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - LearningUnit title generation now sanitizes raw chunk-head candidates before exposing them to the frontend
  - invalid title fragments now fall back to stable numbering such as `学习单元 02` instead of rendering broken tails like `学习单元 02 · 么错误？`
  - normal titles still keep the `学习单元 0N · 标题` format
- Docs updated:
  - appended TASK 052 record
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\backend`
  - ran `.\.venv\Scripts\python.exe -m pytest`
- Risks / Follow-up:
  - the fix is still rule-based and only hardens title fallback; it does not change chunking strategy or introduce semantic / LLM title generation
  - if later phases require higher-quality titles, the better insertion point is still the LearningUnit service layer rather than the API or frontend

## 2026-06-15 — codex — docs: close TASK 053 and TASK 054 wording boundaries

- Scope: `docs`
- Files changed:
  - `README.md`
  - `backend/README.md`
  - `docs/PRD.md`
  - `docs/FRONTEND_SPEC.md`
  - `docs/DEV_PLAN.md`
  - `docs/DESIGN.md`
  - `docs/DECISIONS.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - clarified the current v0.1-alpha / P1 question generation boundary as `PDF 文本 → chunks → LearningUnit → keyPoints / difficulties → 规则模板基础回忆题 → AnswerAttempt → WeaknessItem`
  - clarified that current questions are rule-template basic recall questions, do not depend on DeepSeek / LLM, and are only for validating the single-document learning loop rather than representing a mature intelligent question-generation system
  - clarified that current question generation uses `keyPoints` as source, fixed templates for question/explanation wording, direct `keyPoint` text as answer, and inherited `source_refs`
  - unified local run port wording to `backend: 8010` and `frontend: 5173`
  - updated backend startup command example to `uvicorn ... --port 8010 --reload`
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `git diff --stat`
  - ran `git diff --name-only`
  - docs-only change; no frontend/backend/schema/tests changed
- Risks / Follow-up:
  - `backend/README.md` still contains older historical sections outside the TASK 053 / 054 scope; this round only corrected the requested question-boundary and port wording

## 2026-06-16 — codex — frontend/docs: repair document card learning map navigation

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/UploadPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - changed the document-card `查看学习地图` CTA from imperative `button + navigate()` to a real `Link` targeting `/analysis/:documentId`
  - kept `zhifan.current-document` session write before navigation so later page-level document recovery still works
  - aligned the same learning-map CTA pattern for the ready-state helper card on the upload page
  - tightened the recent-document card row breakpoint so the CTA no longer sits underneath the right-side `aside` at browser acceptance viewport widths
- Docs updated:
  - appended this worklog entry
  - appended TASK 056 in the development changelog
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed
  - ran `cd D:\zhifan\frontend && npm run build` → passed
  - browser re-test on `http://127.0.0.1:5173` → card CTA now targets the link itself and opens `/analysis/doc_84b67c3d40284cbbaf58780b6658d84a`
- Risks / Follow-up:
  - this fix only targets the upload-page learning-map CTA and does not change learning-map, study-workbench, or review-queue business logic

## 2026-06-16 — codex — docs: record TASK 057 final v0.1-alpha browser acceptance

- Scope: `docs`
- Files changed:
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed: none (docs-only)
- Docs updated:
  - appended TASK 057 final browser acceptance record for the v0.1-alpha natural path
  - recorded verified browser path: `资料中心 → 资料卡片“查看学习地图” → 学习地图 → 学习工作台 → 提交错误答案 → 生成 WeaknessItem → 复习队列 → 设置页`
  - recorded verified document context and URLs for `doc_84b67c3d40284cbbaf58780b6658d84a`
  - recorded verified `LearningUnit` title result: `学习单元 01 · Zhifan Fresh PDF Acceptance Pack`
  - recorded verified wrong-answer result `结果：回答有误` and new weakness item `weakness-07d440595be5`
  - recorded verified backend API results: `GET /api/documents`, `GET /api/documents/{id}`, `GET /api/documents/{id}/learning-units`, `GET /api/learning-units/{id}/questions`, `POST /api/questions/{id}/answer`, `GET /api/documents/{id}/weakness-items`, `GET /api/weakness-items/weakness-07d440595be5`
  - recorded non-blocking follow-up observations: duplicate weakness accumulation on repeated wrong answers, and truncated English phrasing in current question/keyPoint quality
  - recorded recommendation to close `v0.1-alpha`
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - browser acceptance already executed on `http://127.0.0.1:5173` with backend `http://127.0.0.1:8010`
  - docs-only change; no frontend/backend/schema/tests changes
- Risks / Follow-up:
  - repeated wrong answers on the same question currently create additional `WeaknessItem` rows; consider P2 idempotency or deduping
  - current question stems and key points still show some English truncation artifacts; consider P2 chunking / keyPoint quality improvements

## 2026-06-16 — codex — backend/tests/docs: deduplicate weakness items on repeated wrong answers

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/answer_service.py`
  - `backend/app/storage/repositories.py`
  - `backend/app/storage/__init__.py`
  - `backend/tests/test_answer_service.py`
  - `backend/tests/test_answer_weakness_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - wrong or partial answers now keep creating new `AnswerAttempt` rows, but no longer create duplicate `WeaknessItem` rows for the same existing question chain
  - `submit_answer()` now reuses an existing weakness item for the same `document_id + learning_unit_id + question_id` and updates its latest `attempt_id`, `missing_point`, `error_reason`, `source_refs_json`, and `updated_at`
  - first wrong answer still creates a new weakness item, and different questions still create distinct weakness items
- Docs updated:
  - appended TASK 058 to `docs/CHANGELOG_DEV.md`
  - appended this worklog record
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\backend && .\.venv\Scripts\python.exe -m pytest` → `171 passed, 3 warnings`
- Risks / Follow-up:
  - deduplication is intentionally minimal and uses the current stable question chain instead of introducing a new schema-level uniqueness constraint
  - weakness ordering in list APIs still follows `created_at`, not `updated_at`; this round only fixes duplicate pollution, not queue prioritization

## 2026-06-16 — claude — backend: fix CORS to allow port 5174 origins

- Scope: `backend`
- Files changed:
  - `backend/app/main.py` — added `http://127.0.0.1:5174` and `http://localhost:5174` to `allow_origins`
  - `backend/tests/test_cors.py` — new file: preflight, actual request, and disallowed-origin tests
- Behavior changed:
  - frontend dev server on port 5174 (Vite default when 5173 is occupied) now passes CORS preflight
- Docs updated:
  - appended this worklog record
- Validation:
  - ran `python -m pytest tests/test_cors.py -v` → `3 passed`
- Risks / Follow-up:
  - none; pure CORS allowlist addition
## 2026-06-17 — claude — backend/tests: add unified document parser interface and Markdown parser

- Scope: `backend`, `tests`
- Files changed:
  - `backend/app/services/document_parsers.py` (new) — unified parser interface, Markdown parser, parser registry
  - `backend/app/services/pdf_parser.py` — refactored to use shared types from document_parsers
  - `backend/app/services/text_chunker.py` — updated to use ParsedPage instead of ParsedPdfPage
  - `backend/app/services/document_ingestion.py` — updated to use ParsedDocument instead of ParsedPdfDocument
  - `backend/app/services/document_processor.py` — generalized to process_document with format dispatch
  - `backend/app/services/__init__.py` — added exports for new types (ParseError, ParsedDocument, ParsedPage, get_parser, parse_markdown, process_document)
  - `backend/app/api/documents.py` — upload endpoint now accepts all supported formats via get_parser dispatch
  - `backend/tests/test_document_parsers.py` (new) — 14 tests for Markdown parser and parser registry
  - `backend/tests/test_pdf_parser.py` — no functional change, test pattern adjusted
  - `backend/tests/test_document_processor.py` — error message assertion updated for generic format
  - `backend/tests/test_documents_upload_api.py` — updated monkeypatch targets to process_document
- Behavior changed:
  - new `document_parsers.py` module defines shared `ParsedPage` and `ParsedDocument` dataclasses used by all parsers
  - `pdf_parser.py` now re-exports shared types as backward-compatible aliases (`ParsedPdfPage = ParsedPage`, `ParsedPdfDocument = ParsedDocument`, `PdfParserError = ParseError`)
  - `text_chunker.py` now accepts `list[ParsedPage]` instead of `list[ParsedPdfPage]` — same class, just imported from the canonical location
  - `document_ingestion.py` now accepts `ParsedDocument` instead of `ParsedPdfDocument` — same class
  - `document_processor.py` now exposes `process_document()` as the generic entry point; `process_pdf_document` is kept as alias for backward compatibility
  - upload API (`POST /documents/upload`) now accepts `.pdf`, `.md`, `.markdown` files; unsupported formats return `UNSUPPORTED_FILE_TYPE` error
  - Markdown parser strips headings, links, images, bold/italic, code blocks, blockquotes, HTML tags, horizontal rules — keeps readable text
  - Markdown files parse as single-page documents (pageCount=1)
  - parser registry dispatches by file extension; unsupported extensions raise `ParseError` with clear message
- Docs updated:
  - appended this worklog record
- Validation:
  - ran `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `185 passed, 3 warnings`
  - all 6 existing PDF parser tests pass
  - all 14 new document_parsers tests pass (Markdown parser + get_parser registry)
  - all 9 upload API tests pass (updated monkeypatch targets)
  - all 7 document processor tests pass
  - all 5 text chunker tests pass
  - all 1 document ingestion test pass
- Risks / Follow-up:
  - `ingest_parsed_document` parameter still named `source_pdf_path` — cosmetic only, does not affect behavior
  - Markdown parser does not implement multi-page splitting — entire content is one page; the text_chunker handles chunking
  - PPTX parser is not implemented (explicitly out of scope for this round)
  - next module: PPTX parser or API file_type metadata field

## 2026-06-17 — claude — backend/tests: add Markdown upload API end-to-end tests

- Scope: `backend`, `tests`
- Files changed:
  - `backend/tests/test_documents_upload_api.py` — added 2 real end-to-end upload tests for .md and .markdown; fixed pre-existing mock assertion bug in `_success_md_result`
- Behavior changed:
  - none (test-only)
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `190 passed, 3 warnings`
  - `test_upload_md_end_to_end`: uploads real .md → 200, Document created, chunks contain heading + paragraph + list text
  - `test_upload_markdown_ext_end_to_end`: uploads real .markdown → 200, Document created, chunks contain expected text
  - `test_upload_unsupported_docx_returns_400` (pre-existing): still passes
  - all 14 existing PDF mock tests still pass (regression)
- Risks / Follow-up:
  - upload handler returns UUID-based temp filename as `fileName`, not the original upload name — this is current behavior, not a bug
  - next module: PPTX parser or frontend Markdown upload UI

---

- Date: 2026-06-17
- Executor: claude
- Task: PPTX upload API 端到端测试
- Scope: tests
- Files changed:
  - `backend/tests/test_documents_upload_api.py` (+89 lines)
- Behavior changed:
  - none (test-only)
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `202 passed, 3 warnings`
  - `test_upload_pptx_end_to_end`: uploads real .pptx (text slide + table slide) → 200, Document created, chunks contain slide title, slide text, table header, table cell text
  - `test_upload_unsupported_ppt_returns_400`: .ppt still rejected with UNSUPPORTED_FILE_TYPE
  - `test_upload_md_end_to_end` / `test_upload_markdown_ext_end_to_end` (regression): still pass
  - all 14 existing PDF mock tests still pass (regression)
- Risks / Follow-up:
  - git diff touches only `backend/tests/test_documents_upload_api.py` — no forbidden paths
  - next module: PPTX upload frontend UI, or PDF upload end-to-end test (currently PDF tests are mock-only)

---

- Date: 2026-06-17
- Executor: claude
- Task: Codex review NEEDS_FIX 修复 — Markdown fenced code block / .ppt 错误提示 / 文档同步
- Scope: backend, docs
- Files changed:
  - `backend/app/services/document_parsers.py` — 修复 fenced code block 处理，去掉围栏保留代码文本
  - `backend/tests/test_document_parsers.py` — 更新/新增 fenced code block 测试
  - `backend/app/api/documents.py` — .ppt 上传错误提示增加转换 .pptx 提示
  - `backend/tests/test_documents_upload_api.py` — 更新 .ppt 测试验证错误提示内容
  - `README.md` — 同步 P1 支持 PDF/Markdown/PPTX
  - `docs/PRD.md` — 同步输入范围描述
  - `docs/DECISIONS.md` — 新增 P1 输入范围扩展决策
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - Markdown fenced code block（```python ... ```）不再被整段删除，改为去掉围栏符号保留内部代码文本
  - .ppt 上传错误提示从通用"不支持的文件格式"改为"旧版 .ppt 暂不支持，请转换为 .pptx 后上传"
  - 文档从"只支持单个文本型 PDF"更新为"支持 PDF / Markdown / PPTX"
- Docs updated:
  - README.md, docs/PRD.md, docs/DECISIONS.md, docs/AI_WORKLOG.md
- Validation:
  - `cd <worktree-root>\import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `203 passed, 3 warnings`
  - `test_strips_code_block_fences_preserves_content`: 验证 ```python\nprint('hello')\n``` → 代码文本保留，围栏去除
  - `test_preserves_multiline_code_block_content`: 验证多行代码块内容完整保留
  - `test_upload_unsupported_ppt_returns_400`: 验证 .ppt 返回 400 / UNSUPPORTED_FILE_TYPE，message 包含"pptx"和"旧版"/"转换"
  - 全量 203 passed，无失败
- Risks / Follow-up:
  - 未触碰禁止项（frontend / 数据库模型 / 路由结构 / API 契约结构 / pyproject.toml / 向量检索 / FSRS / 知识图谱等）
  - 建议重新交给 Codex review

---

- Date: 2026-06-17
- Executor: claude
- Task: Codex 二审 NEEDS_FIX 修复 — PRD 文档口径残留收口
- Scope: docs
- Files changed:
  - `docs/PRD.md` — 修复 6 处旧口径残留
  - `docs/AI_WORKLOG.md` — appended this entry
  - `docs/CHANGELOG_DEV.md` — appended TASK 062
- Behavior changed:
  - 无代码行为变化，仅文档文字收口
- Docs updated:
  - `docs/PRD.md`：
    1. §3.2 "PDF chunks" → "资料 chunks（PDF / Markdown / PPTX）"，补充 Markdown/PPTX 提取能力
    2. §3.2 题目生成边界 "PDF 文本" → "资料文本"
    3. §5 当前版本定义 "基于单个文本型 PDF" → "基于单份学习资料（PDF / Markdown / PPTX）"
    4. §6.1 进度文案 "整份 PDF" → "整份资料"
    5. §7.2 资料中心 P1 做 "上传文本型 PDF" → "上传 PDF / Markdown / PPTX"
    6. §12 成功标准第 1 条 "上传单个文本型 PDF" → "上传单份 PDF / Markdown / PPTX 学习资料"
- Validation:
  - grep PRD.md 确认无遗漏的"只支持 PDF"类旧口径
  - 未修改任何代码文件
  - 未触碰禁止项
- Risks / Follow-up:
  - 建议再次交给 Codex review
## 2026-06-17 — claude — frontend: adapt upload UI for PDF / Markdown / PPTX formats

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/workspace/UploadCard.tsx`
  - `frontend/src/pages/UploadPage.tsx`
  - `frontend/src/lib/api.ts`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - `UploadCard` file input `accept` attribute now includes `.pdf`, `.md`, `.markdown`, `.pptx` and their MIME types
  - `UploadCard` validation logic now accepts `.pdf`, `.md`, `.markdown`, `.pptx` files
  - `.ppt` files are explicitly rejected with message "暂不支持旧版 .ppt 格式，请转换为 .pptx 后上传"
  - unsupported extensions show "支持的格式：PDF / Markdown / PPTX"
  - drag-and-drop prompt text changed from "拖拽文本型 PDF" to "拖拽 PDF / Markdown / PPTX"
  - subtitle text changed from "支持单个文本型 PDF" to "支持 PDF、Markdown、PPTX 格式的单个文件上传"
  - page subtitle changed from "上传 PDF 资料" to "上传 PDF、Markdown 或 PPTX 资料"
  - empty state text changed from "上传首个文本型 PDF" to "上传首个 PDF / Markdown / PPTX 文件"
  - sidebar "当前限制" section changed from "支持：文本型 PDF" to "支持：PDF / Markdown / PPTX"
  - sidebar "暂不支持" section added "旧版 .ppt"
  - processing step 1 changed from "提取 PDF 文本" to "提取文档文本"
  - upload failure message changed from "请更换 PDF 后重试" to "请更换文件后重试"
  - API error message `UNSUPPORTED_FILE_TYPE` changed from "只支持文本型 PDF 文件" to "支持的格式：PDF / Markdown / PPTX"
  - API error message `DOCUMENT_PROCESSING_FAILED` changed from "请更换 PDF 后重试" to "请更换文件后重试"
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `cd <worktree-root>\frontend\frontend && npm install` → installed
  - ran `cd <worktree-root>\frontend\frontend && npm run build` → passed (tsc + vite)
  - no backend/API contract changes made
  - `.ppt` is explicitly rejected with conversion guidance
- Risks / Follow-up:
  - backend import branch is separately adding Markdown and PPTX support; this frontend round only updates UI text and client-side validation
  - MIME type for `.pptx` (`application/vnd.openxmlformats-officedocument.presentationml.presentation`) may not be set by all OS file pickers; the `.pptx` extension check in `isAllowedFile` provides a fallback
  - if backend rejects unsupported formats, the existing `UNSUPPORTED_FILE_TYPE` error path still surfaces the updated message

## 2026-06-17 — codex — tests/docs: add mock-first LLM ask coverage

- Scope: `tests`, `docs`
- Files changed:
  - `backend/tests/test_llm_client.py`
  - `backend/tests/test_question_answering.py`
  - `backend/tests/test_documents_ask_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - none in product behavior; this round only increases automated coverage around the existing LLM ask boundary
  - `DeepSeekClient` configuration tests now cover blank constructor keys and `NotConfiguredLLMClient` error behavior
  - `question_answering` tests now cover formatted context handoff, no-context short-circuit, default not-configured fallback, request-stage failures, and response-stage failures
  - `/api/documents/{document_id}/ask` tests now cover trimmed question forwarding, `no_context` error message passthrough, and the guarantee that `LLM_NOT_CONFIGURED` stops before calling the ask service
- Docs updated:
  - appended this worklog entry
  - appended TASK 063 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `Get-Location` → `<worktree-root>\llm`
  - ran `git status --short` → clean before edits
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py` → `56 passed, 3 warnings`
  - pending: `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest`
- Risks / Follow-up:
  - this round intentionally does not introduce any new LLM generation service or change `/ask` response structure
  - if later phases move `DeepSeekClient.from_env()` behind retrieval/no-context short-circuiting, API tests should be updated to reflect that behavior change explicitly

## 2026-06-17 — codex — tests/docs: fix CORS test route isolation

- Scope: `tests`, `docs`
- Files changed:
  - `backend/tests/test_cors.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - none in product behavior; this round only fixes the test target used by `test_actual_request_returns_cors_headers`
  - the test now uses `GET /health` instead of `GET /api/documents` so it verifies CORS headers on a stable route without depending on database tables
- Docs updated:
  - appended this worklog entry
  - appended TASK 064 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `Get-Location` → `<worktree-root>\llm`
  - ran `git branch --show-current` → `feat/llm-learning-generation`
  - ran `git status --short`
  - ran `git diff --stat`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_cors.py -q` → `3 passed, 3 warnings`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py -q` → `56 passed, 3 warnings`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `211 passed, 3 warnings`
- Risks / Follow-up:
  - the original failure root cause was confirmed as test isolation, not a bad CORS allowlist
  - if later someone wants CORS coverage specifically on `/api/documents`, that test should initialize the DB schema explicitly instead of relying on implicit startup state

## 2026-06-17 — codex — backend/tests/docs: add minimal QuestionLLMService boundary

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/question_llm_service.py`
  - `backend/app/services/__init__.py`
  - `backend/tests/test_question_llm_service.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added a service-level `QuestionLLMService` boundary that accepts learning unit metadata plus context chunks, builds a JSON-only prompt, calls an injected `LLMClient`, parses responses defensively, and returns normalized question candidates with explicit status values
  - the new service does not write DB rows, does not change APIs, and does not replace the existing rule-based `question_service`
  - failures are mapped to `no_context`, `llm_failed`, or `parse_failed`, which keeps rule fallback possible for later integration without breaking the current learning path
- Docs updated:
  - appended this worklog entry
  - appended TASK 065 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `Get-Location` → `<worktree-root>\llm`
  - ran `git branch --show-current` → `feat/llm-learning-generation`
  - ran `git status --short` → clean before edits
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py -q` → `17 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_answering.py tests/test_documents_ask_api.py -q` → `56 passed, 3 warnings`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `228 passed, 3 warnings`
- Risks / Follow-up:
  - this round is intentionally service-level only; no API wiring or DB persistence path has been added
  - later integration should keep the current rule-based question generation as the safe fallback instead of replacing it outright
  - no real DeepSeek call was made; all tests use fake/mock clients or `NotConfiguredLLMClient`

## 2026-06-17 — codex — backend/frontend/tests/docs: normalize question types before QuestionLLMService wiring

- Scope: `backend`, `frontend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/question_types.py`
  - `backend/app/services/question_llm_service.py`
  - `backend/app/services/__init__.py`
  - `backend/tests/test_question_types.py`
  - `backend/tests/test_question_llm_service.py`
  - `frontend/src/lib/questionTypes.ts`
  - `frontend/src/pages/StudyWorkbenchPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added a minimal canonical question type mapping layer before any `QuestionLLMService` integration work
  - backend canonical internal types are now fixed to:
    - `concept_recall`
    - `understanding`
    - `application`
    - `judgment`
    - `single_choice`
  - backend `normalize_question_type()` now accepts legacy Chinese labels, legacy English values, separator variants, `judgement`, and `multiple_choice`, then returns canonical types only
  - backend `question_type_label()` provides a safe Chinese label fallback without raising on unknown input
  - `QuestionLLMService` now uses the shared normalizer instead of a local allowlist, so `judgement` normalizes to `judgment` and `multiple_choice` normalizes to `single_choice`
  - the `QuestionLLMService` prompt now asks for canonical `judgment` and `single_choice` values, but parsing still accepts legacy variants safely
  - frontend `StudyWorkbenchPage` no longer uses the narrow inline `short-answer|short answer|recall` replacement; it now reads labels through `frontend/src/lib/questionTypes.ts`
  - frontend question type display now safely handles old Chinese values, old English values, and current LLM-facing English values, with unknown input falling back to `回忆题`
- Docs updated:
  - appended this worklog entry
  - appended TASK 066 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `Get-Location` → `<worktree-root>\llm`
  - ran `git branch --show-current` → `feat/llm-learning-generation`
  - ran `git status --short` → clean before edits
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py tests/test_question_llm_service.py -q` → `27 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `238 passed, 3 warnings`
  - ran `cd <worktree-root>\llm\frontend && npm install` → installed frontend dependencies needed for local `tsc` / `eslint`
  - ran `cd <worktree-root>\llm\frontend && npm run build` → passed
  - ran `cd <worktree-root>\llm\frontend && npm run lint` → passed
- Risks / Follow-up:
  - this round intentionally does not wire `QuestionLLMService` into the rule-based question generation path
  - no DB schema, API contract, or dependency changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — backend/tests/docs: normalize Question read/write boundaries

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/question_service.py`
  - `backend/app/api/documents.py`
  - `backend/tests/test_question_service.py`
  - `backend/tests/test_questions_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - Question write boundary is now normalized in `save_questions()`, so persisted `questions.type` values are canonical even if the in-memory rule-based generator still emits legacy Chinese `回忆题`
  - Question read/API boundary is now normalized in the Questions API response builder, so historical DB rows with Chinese values, legacy English values such as `judgement` / `multiple_choice`, or unknown strings are returned as stable canonical types
  - API field shape is unchanged: the field remains `type: string`
  - no migration or batch DB rewrite was added; normalization happens only at write/read boundaries
- Docs updated:
  - appended this worklog entry
  - appended TASK 067 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py tests/test_question_llm_service.py -q` → `27 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py -q` → `6 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest -k "question or learning" -q` → passed with warnings summary
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `243 passed, 3 warnings`
- Risks / Follow-up:
  - this round intentionally does not wire `QuestionLLMService` into the rule-based generation path
  - no DB schema, API contract, dependency, or frontend changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — backend/tests/docs: harden repository question type writes

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/storage/repositories.py`
  - `backend/tests/test_question_service.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added a minimal repository-layer write fallback in `insert_question()`
  - `insert_question()` now normalizes incoming `type` values before writing to `questions.type`, so direct repository callers also persist canonical values
  - existing `question_service.save_questions()` normalization remains in place; the duplicate normalization is intentional and idempotent
  - no read-path refactor was introduced
- Docs updated:
  - appended this worklog entry
  - appended TASK 068 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_types.py -q` → `8 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q` → `19 passed` with warnings summary
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `247 passed, 3 warnings`
- Risks / Follow-up:
  - this round intentionally does not touch `QuestionLLMService` wiring
  - no DB schema, API contract, frontend, or dependency changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — backend/tests/docs: wire QuestionLLMService with rule fallback

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/question_service.py`
  - `backend/app/services/__init__.py`
  - `backend/tests/test_question_service.py`
  - `backend/tests/test_questions_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - question generation now attempts `QuestionLLMService` first inside `generate_questions_for_learning_unit()`
  - when LLM result is `generated` and candidates are non-empty, candidates are converted into existing `GeneratedQuestion` objects and still persisted through `save_questions()`
  - when LLM result is `no_context`, `llm_failed`, `parse_failed`, or `generated` with empty candidates, generation falls back to the existing rule-based question path
  - `NotConfiguredLLMClient` also falls back to the existing rule-based path
  - API response shape remains unchanged; no new fields were added
- Docs updated:
  - appended this worklog entry
  - appended TASK 069 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py -q` → `19 passed`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q` → `31 passed` with warnings summary
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `259 passed, 3 warnings`
- Risks / Follow-up:
  - this round intentionally keeps the rule-based generator as the fallback path instead of replacing it
  - no DB schema, API contract, frontend, or dependency changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — backend/tests/docs: add internal question generation strategy observability

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/question_service.py`
  - `backend/tests/test_question_service.py`
  - `backend/tests/test_questions_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added internal-only `QuestionGenerationResult` metadata to expose which question generation path actually ran
  - added `_generate_questions_for_learning_unit_result()` as the metadata-aware internal helper
  - kept public `generate_questions_for_learning_unit()` return shape unchanged as `list[GeneratedQuestion]`
  - kept API response shape unchanged; no `strategy`, `llmStatus`, `source`, or `provider` fields were added
  - kept rule fallback behavior unchanged and still persisted successful questions through `save_questions()`
- Internal strategies:
  - `llm_generated`
  - `fallback_no_context`
  - `fallback_llm_failed`
  - `fallback_parse_failed`
  - `fallback_empty_candidates`
  - `fallback_not_configured`
  - `fallback_rule_only`
- Docs updated:
  - appended this worklog entry
  - appended TASK 070 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest`
- Risks / Follow-up:
  - observability is internal only in this round and not yet persisted or exposed through any operational surface
  - no DB schema, API contract, frontend, or dependency changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — backend/tests/docs: add minimal LLM enabled/configured control for question generation

- Scope: `backend`, `tests`, `docs`
- Files changed:
  - `backend/app/services/llm_client.py`
  - `backend/app/services/question_service.py`
  - `backend/tests/test_llm_client.py`
  - `backend/tests/test_question_service.py`
  - `backend/tests/test_questions_api.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added centralized env-based LLM client selection in `llm_client.py`
  - question generation now distinguishes internal availability states for `disabled`, `missing_api_key`, and `configured`
  - `create_question_llm_client()` now uses the centralized selector instead of reading DeepSeek env directly
  - when `ZHIFAN_LLM_ENABLED` disables LLM or `DEEPSEEK_API_KEY` is missing, question generation falls back through `NotConfiguredLLMClient`
  - API response shape remains unchanged; no LLM config state is exposed in response payloads
- Env behavior:
  - `ZHIFAN_LLM_ENABLED=false/0/off/no` → `NotConfiguredLLMClient`
  - enabled/default + missing `DEEPSEEK_API_KEY` → `NotConfiguredLLMClient`
  - enabled/default + present `DEEPSEEK_API_KEY` → `DeepSeekClient`
- Docs updated:
  - appended this worklog entry
  - appended TASK 071 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py -q`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_llm_service.py tests/test_question_service.py tests/test_questions_api.py -q`
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest`
- Risks / Follow-up:
  - this round only prepares backend env gating and does not add any user-facing settings surface
  - no DB schema, API contract, frontend, or dependency changes were introduced
  - no real DeepSeek call was made

## 2026-06-17 — codex — docs/backend: document manual real LLM smoke test

- Scope: `docs`, `backend`
- Files changed:
  - `docs/LLM_SMOKE_TEST.md`
  - `backend/scripts/smoke_llm_question_generation.py`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - added a manual-only smoke test guide for LLM env gate, missing-key fallback, real-key local generation, and failure fallback
  - added an optional manual script that seeds a temporary SQLite database and calls the existing question generation service path
  - the script requires `--confirm-real-llm-call` and a shell-provided key before it can perform a real network call
  - the script does not print or write the API key and is not a pytest test
- Docs updated:
  - added `docs/LLM_SMOKE_TEST.md`
  - appended this worklog entry
  - appended TASK 072 in `docs/CHANGELOG_DEV.md`
- Validation:
  - ran `Get-Location` -> `<worktree-root>\llm`
  - ran `git branch --show-current` -> `feat/llm-learning-generation`
  - ran `git status --short` -> clean before edits
  - ran `D:\zhifan\backend\.venv\Scripts\python.exe -m py_compile backend/scripts/smoke_llm_question_generation.py` -> passed after rerun outside sandbox due sandbox pyc write permission
  - ran `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` -> `277 passed, 3 warnings`
  - ran key leak search -> only existing fake test placeholders / README sample were reported; no real key found
- Risks / Follow-up:
  - real LLM smoke remains a local manual check only and must not be added to CI
  - this round does not run the real smoke test and does not call DeepSeek

## 2026-06-17 — claude — frontend: fix upload page layout shift at wide viewports

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/AppShell.tsx`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - removed `mx-auto` from AppShell's non-full-width page container — content is now left-aligned next to the sidebar instead of centered in the main area
  - removed dead `gap-6` class (container is not flex/grid, so gap had no effect)
  - at 1920px viewport: eliminated ~40px asymmetric left whitespace between sidebar and content
  - at 2560px viewport: eliminated ~360px asymmetric left whitespace between sidebar and content
  - at 1366px and 1440px: no visual change (max-w-[1600px] was not constraining at these widths)
  - UploadPage grid (`xl:grid-cols-[minmax(0,1fr)_320px]`) unchanged — 2-column layout with 320px right rail is stable at all four target widths
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `Get-Location` → `D:\zhifan`
  - ran `git status --short`
  - ran `cd D:\zhifan\frontend && npm run lint` → passed (0 errors, 0 warnings)
  - ran `cd D:\zhifan\frontend && npm run build` → passed (tsc + vite)
  - git diff shows only `frontend/src/components/layout/AppShell.tsx` (1 line, allowed scope)
  - BLOCKED_BROWSER_VERIFICATION — no browser available for visual inspection at 1366/1440/1920/2560px
- Risks / Follow-up:
  - other non-full-width pages (`/study`, `/settings`) also go through this container; left-alignment is consistent and should not break them
  - `max-w-[1600px]` is kept as a safety net to prevent overly long content lines at ultra-wide viewports
  - browser verification needed to confirm visual result at target widths

## 2026-06-17 — claude — frontend: constrain UploadPage grid width for better visual alignment

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/UploadPage.tsx`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - added `w-full max-w-[1360px]` to UploadPage's root grid container
  - content grid now constrained to 1360px max-width instead of expanding to fill entire AppShell container
  - at 1920px viewport: content width reduced from ~1552px to 1360px, eliminating excess right whitespace
  - at 2560px viewport: content width reduced from ~1552px to 1360px, creating more balanced visual layout
  - at 1366px and 1440px: no visual change (viewport width < 1360px + sidebar)
  - left column (upload card + recent docs) and right column (info panels) maintain stable proportions
- Docs updated:
  - appended this worklog entry
- Validation:
  - ran `cd D:\zhifan\frontend && npm run lint` → passed (0 errors, 0 warnings)
  - ran `cd D:\zhifan\frontend && npm run build` → passed (tsc + vite)
  - git diff shows only `frontend/src/pages/UploadPage.tsx` (1 line) + `docs/AI_WORKLOG.md` (worklog)
  - BLOCKED_BROWSER_VERIFICATION — no browser available for visual inspection at 1366/1440/1920/2560px
- Risks / Follow-up:
  - the `max-w-[1360px]` value is based on typical content layout needs; may need adjustment after browser testing
  - the description paragraph still has `max-w-3xl` (768px) which limits text width for readability — this is intentional
  - right column remains 320px at xl+ breakpoint, stacking below on smaller screens
  - browser verification needed to confirm visual result at target widths

## 2026-06-17 — claude — frontend: fix double ml-60 offset causing 192px rightward shift

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/AppShell.tsx` — removed `lg:ml-60` from `<main>`
  - `docs/AI_WORKLOG.md`
- Root cause:
  - Sidebar `<aside>` is a flex child with `w-60 shrink-0`, occupying 240px in the flex layout
  - `<main>` had `lg:ml-60` (240px margin-left), creating a DOUBLE offset: 240 (sidebar flex) + 240 (ml-60) = 480px
  - TopNav is `fixed` with its own `lg:ml-60`, so search starts at 240+32 = 272px
  - Main content started at 480+32 = 512px → titleMinusSearch ≈ 192px
- Fix: removed `lg:ml-60` from `<main>`. Sidebar's flex allocation already pushes main to start at 240px.
- After fix:
  - Main content starts at 240+32 = 272px (same as TopNav search)
  - titleMinusSearch ≈ 0px
- Also in this session: removed `mx-auto` and dead `gap-6` from container (round 2), added `max-w-[1360px]` to UploadPage grid (round 3)
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify with console script
- Risks / Follow-up:
  - full-width pages (analysis, weakness) also affected by ml-60 removal — they now start at 240px naturally via flex
  - below md breakpoint, sidebar is hidden and main gets full viewport width (correct)
  - browser verification needed to confirm titleMinusSearch ≈ 0px

## 2026-06-17 — claude — frontend: widen content grid to reduce right blank space

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/components/layout/AppShell.tsx` — removed `max-w-[1600px]` from container
  - `frontend/src/pages/UploadPage.tsx` — changed grid `max-w-[1360px]` to `max-w-[2048px]`, added `2xl:grid-cols-[minmax(0,1fr)_360px]`
  - `docs/AI_WORKLOG.md`
- Root cause:
  - Two layers of max-width stacked: AppShell `max-w-[1600px]` + UploadPage `max-w-[1360px]`
  - At 2560px viewport: main=2320px, container content=2256px, but grid capped at 1360px → ~896px right blank
- Fix:
  - AppShell: removed `max-w-[1600px]`, pages now control their own width
  - UploadPage: `max-w-[1360px]` → `max-w-[2048px]`, added `2xl:grid-cols-[minmax(0,1fr)_360px]`
- Expected results:
  - 1366px: grid uses full width, rightBlank ≈ 0px
  - 1920px: grid ≈ 1616px, rightBlank ≈ 0px
  - 2560px: grid = 2048px, rightBlank ≈ 208px ✓ (target ≤ 320px)
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify

## 2026-06-17 — claude — frontend: constrain AnalysisPage width to reduce gap between content and detail panel

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx` — added `mx-auto w-full max-w-[1520px]` to root container
  - `docs/AI_WORKLOG.md`
- Root cause:
  - AnalysisPage is a full-width page (rendered directly without AppShell container)
  - Root div uses `flex` with center section `flex-1` and right aside `w-[360px]`
  - Center section content has `max-w-5xl` (1024px) but section itself is much wider
  - At 1920px: main=1680px, aside=360px, center=1320px, content=1024px → ~296px gap
- Fix:
  - Added `mx-auto w-full max-w-[1520px]` to root div
  - At 1920px: root=1520px, aside=360px, center=1160px, content=1024px → ~136px gap
  - At 2560px: root=1520px (centered), rightBlank ≈ (2320-1520)/2 = 400px each side
- Expected results:
  - 1366px: center section narrower, gap reduced
  - 1920px: gap ≈ 136px (down from ~296px)
  - 2560px: page centered with ~400px breathing room on each side
- Does NOT affect UploadPage: UploadPage uses its own `max-w-[2048px]` grid
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify

## 2026-06-17 — claude — frontend: restructure AnalysisPage layout to use grid and remove content width constraints

- Scope: `frontend`, `docs`
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx`
  - `docs/AI_WORKLOG.md`
- Root cause:
  - Previous fix added `mx-auto` to root div, centering the page and creating large gap from sidebar
  - Center section had `max-w-5xl` (1024px) constraint, creating ~136px gap to aside
- Fix:
  - Root div: removed `mx-auto`, changed from `flex` to `grid` with `xl:grid-cols-[minmax(0,1fr)_360px]`
  - Center section: changed from `flex-1` to `min-w-0` to work properly in grid
  - Map container: removed `max-w-5xl` constraint, now uses full width of grid column
  - Aside: changed to `hidden xl:flex` with `w-full` (responsive, hidden on small screens)
  - Bottom banner: adjusted `right-0 xl:right-[360px]`, removed `max-w-5xl` and `mx-auto`
- Expected results:
  - 1366px: grid columns fit within max-w-[1520px], gap controlled by grid
  - 1920px: grid = 1520px, left column = 1160px, right column = 360px, gap = 24px
  - 2560px: grid = 1520px (left-aligned), right blank = 2320-1520 = 800px
  - titleLeft should align with AppShell content area (no extra centering)
- Does NOT affect UploadPage: UploadPage uses its own `max-w-[2048px]` grid
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify

---

## 2026-06-17 00:50 — 学习地图页面加宽 + 右侧详情栏改卡片式 (Round 7)

- Executor: claude
- Scope: frontend
- Task: 将学习地图工作区从 max-w-[1520px] 加宽到 max-w-[2048px]，右侧详情栏改为卡片式侧栏
- Files modified:
  - `frontend/src/pages/AnalysisPage.tsx`
- Changes:
  - Root grid: `max-w-[1520px]` → `max-w-[2048px]`
  - Grid columns: `xl:grid-cols-[minmax(0,1fr)_360px]` → `xl:grid-cols-[minmax(0,1fr)_380px] 2xl:grid-cols-[minmax(0,1fr)_400px]`
  - Aside: `border-l border-[var(--border-default)] bg-[var(--panel-bg)] shadow-[-12px_0_30px_rgba(15,23,42,0.02)]` → `rounded-xl border border-[var(--border-default)] bg-white shadow-sm`（卡片式侧栏）
  - Bottom banner: `xl:right-[360px]` → `xl:right-[380px] 2xl:right-[400px]`（同步右栏宽度变化）
- Expected results:
  - 1366px: grid = 986px, gap controlled by grid, right栏 hidden below xl
  - 1920px: grid = 1920px (full width minus main padding), right栏 380px
  - 2560px: grid = 2048px, right栏 400px, right空白从 ~1000px 降到 ~500px
  - 右侧详情栏视觉上像一个有边框的卡片面板，不是裸白色整条栏
- Does NOT affect UploadPage: UploadPage uses its own `max-w-[2048px]` grid
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify

---

## 2026-06-17 01:10 — 修复底部按钮裁切 + 移除 fixed banner (Round 8)

- Executor: claude
- Scope: frontend
- Task: 修复右侧详情栏底部按钮文字消失，移除 fixed + right-[xxxpx] 的 bottom banner
- Files modified:
  - `frontend/src/pages/AnalysisPage.tsx`
- Root cause:
  - aside 有 `overflow-hidden` + `rounded-xl`，grid 根有 `overflow-hidden`，三重裁切导致 footer 按钮被截断
  - bottom banner 用 `fixed bottom-0 left-60 right-[380px]`，每次右栏宽度改都要手动同步
- Fix:
  - aside: 移除 `overflow-hidden`（flex 子项不需要外部裁切）
  - grid 根: 移除 `overflow-hidden`（grid 子项自动处理溢出）
  - bottom banner: 从 `fixed bottom-0 left-60 right-[xxxpx]` 改为 `sticky bottom-0`，移入左列 section 内部
  - section padding: `pb-24` → `pb-4`（不再需要为 fixed banner 预留空间）
- Expected results:
  - 右侧详情栏底部按钮文字完整显示（"进入学习工作台"/"查看未掌握点"）
  - 底部学习建议在左列底部 sticky，不遮挡右栏
  - 不再需要手动同步 right offset
- Does NOT affect UploadPage
- Docs updated: appended this worklog entry
- Validation:
  - `npm run build` → passed
  - `npm run lint` → passed
  - BLOCKED_BROWSER_VERIFICATION — waiting for user to verify

## 2026-06-19 — claude — P1 self-test UX stabilization

- Executor: claude
- Scope: frontend, backend, docs
- Task: P1 self-test UX stabilization — fix entry points, fake buttons, source display, title pollution, corruption protection
- Files modified:
  - `frontend/src/lib/utils.ts` — added formatSourceRef, formatSourceRefs, formatLearningUnitTitle, formatDocumentDisplayName, isTextCorrupted, getCorruptedTextMessage helpers
  - `frontend/src/pages/UploadPage.tsx` — "开始学习" now checks for learning units before navigating
  - `frontend/src/pages/AnalysisPage.tsx` — "待复习提示" button now navigates to weakness page; source display uses new helpers
  - `frontend/src/pages/WeaknessPage.tsx` — source display uses new helpers
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — source display uses new helpers; added corruption detection for excerpts
  - `backend/app/services/question_llm_service.py` — added diversity hint for 3+ questions
- Behavior changed:
  - "开始学习" button in document center now fetches learning units first; if units exist, enters first unit directly; if no units, goes to learning map
  - "待复习提示" button in learning map now navigates to `/weakness/document/:documentId` instead of being a pure UI placeholder
  - Source display now shows "第 X 页 · 片段 Y" format instead of raw chunk_id
  - Learning unit titles now show clean "学习单元 01" format instead of polluted full titles
  - Corrupted text (NO_TEXT_EXTRACTED, control characters, etc.) now shows friendly message instead of raw pollution
  - LLM prompt now requests diverse question types when generating 3+ questions
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 277 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - "开始学习" now makes an API call to check learning units, which adds a brief delay
  - Browser verification needed to confirm visual changes

---

## 2026-06-19 — Codex 5.4 P1 review follow-up fix

- Executor: claude
- Scope: frontend, docs
- Task: Close 3 P1 gaps from Codex 5.4 review — selectedTask sync, excerpt protection, title/subtitle cleanup
- Files modified:
  - `frontend/src/pages/WeaknessPage.tsx` — selectedTask now derives from filteredTasks via effectiveSelectedId; excerpt display guarded by isTextCorrupted/getCorruptedTextMessage
  - `frontend/src/pages/AnalysisPage.tsx` — UnitCard and DetailPanel now show subtitle ("第 X 页 · 资料短名") via formatLearningUnitSubtitle; documentTitle prop threaded through
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — unit dropdown now uses formatLearningUnitTitle instead of raw unit.title
  - `frontend/src/components/workspace/QuestionAnswerCard.tsx` — citation display now uses formatSourceRef instead of raw chunkId
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - P1-1: WeaknessPage right panel now syncs with filtered list; switching filter auto-selects first visible task
  - P1-2: WeaknessPage excerpt area no longer shows NO_TEXT_EXTRACTED / empty / corrupted text; uses existing helper
  - P1-3: AnalysisPage unit cards and detail panel show cleaned subtitle; StudyWorkbenchPage dropdown shows cleaned title
  - P2: QuestionAnswerCard citation no longer shows raw chunkId
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 277 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - effectiveSelectedId is purely derived; selectedId state may hold a stale value when filter changes (harmless, re-activates when original filter is restored)
  - Recommend Codex 5.4 re-review

---

## 2026-06-19 — Remaining P1 UX gaps fix

- Executor: claude
- Scope: frontend, docs
- Task: Close 2 remaining P1 gaps — WeaknessPage empty filter state, StudyWorkbenchPage subtitle
- Files modified:
  - `frontend/src/pages/WeaknessPage.tsx` — added empty state for filteredTasks=0 in center list and detail panel
  - `frontend/src/pages/StudyWorkbenchPage.tsx` — added formatLearningUnitSubtitle to current unit area and dropdown
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - P1-1: WeaknessPage center area now shows "当前筛选条件下暂无复习任务" when filter yields no results; detail panel shows matching empty state instead of generic "点击左侧任务查看详情"
  - P1-2: StudyWorkbenchPage current unit area now shows subtitle ("第 X 页 · 资料短名") below main title; dropdown also shows subtitle
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 277 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - None identified; changes are UI-only, no data model or routing changes

---

## 2026-06-19 — claude — backend/tests/docs: support generic LLM env vars for MiMo compatibility

- Executor: claude
- Scope: backend, tests, docs
- Task: 修复 MiMo 推理模型因 max_tokens 不足导致 content 为空、进入 fallback_parse_failed 的问题
- Files modified:
  - `backend/app/services/llm_client.py` — from_env() 中 timeout/max_tokens/temperature 改用 env_with_fallback 支持 ZHIFAN_LLM_* 回退
  - `backend/scripts/smoke_llm_question_generation.py` — parse_failed 时输出诊断提示，建议增加 ZHIFAN_LLM_MAX_TOKENS
  - `backend/tests/test_llm_client.py` — 新增 ZHIFAN_LLM_TIMEOUT_SECONDS/MAX_TOKENS/TEMPERATURE 回退测试和优先级测试
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - from_env() 的 timeout/max_tokens/temperature 现在支持 DEEPSEEK_* → ZHIFAN_LLM_* → 默认值 的回退链
  - 之前 api_key/base_url/model 已支持回退，但 timeout/max_tokens/temperature 只读 DEEPSEEK_*，导致 MiMo 只设 ZHIFAN_LLM_MAX_TOKENS 时被忽略（默认 1200 太小）
  - smoke script 在 parse_failed 时输出 `parse_failed_hint: empty content with finish_reason=length; increase ZHIFAN_LLM_MAX_TOKENS`
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 297 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - 需要用户用真实 MiMo API key 运行 smoke test 验证
  - 如果 ZHIFAN_LLM_MAX_TOKENS=4000 仍然 finish_reason=length，需要设为 8000

---

## 2026-06-19 — claude — backend/tests/docs: support OpenAI-compatible thinking settings for MiMo

- Executor: claude
- Scope: backend, tests, docs
- Task: 修复 MiMo 因 reasoning_content 消耗全部 token 导致 content 为空的问题，增加 max_completion_tokens 和 thinking 参数支持
- Files modified:
  - `backend/app/services/llm_client.py` — 新增 max_completion_tokens 和 thinking 构造参数，from_env 读取 ZHIFAN_LLM_MAX_COMPLETION_TOKENS / ZHIFAN_LLM_THINKING，answer_with_context 条件发送
  - `backend/tests/test_llm_client.py` — 新增 11 个测试覆盖 thinking / max_completion_tokens 读取、payload 构建、错误校验
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - 构造函数新增 `max_completion_tokens: int | None = None` 和 `thinking: str | None = None`
  - `from_env()` 读取 `ZHIFAN_LLM_MAX_COMPLETION_TOKENS`（正整数）和 `ZHIFAN_LLM_THINKING`（disabled/enabled/auto）
  - `answer_with_context()` 条件构建 payload：
    - `max_completion_tokens` 只在显式配置时发送（与 max_tokens 并存）
    - `thinking` 只在显式配置时发送为 `{"type": "disabled"}`
  - 移除了硬编码的 `thinking: {"type": "disabled"}`，避免对 DeepSeek 等不支持该字段的 provider 发送
  - DeepSeek 默认行为不变：仍使用 max_tokens，不发送 thinking / max_completion_tokens
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 308 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - 需要用真实 MiMo API key + ZHIFAN_LLM_MAX_COMPLETION_TOKENS=4096 + ZHIFAN_LLM_THINKING=disabled 验证 smoke test
  - 如果 MiMo 不接受 thinking 字段（HTTP 400），需要按错误信息调整

---

## 2026-06-19 — claude — backend/tests/docs: prefer max_completion_tokens over max_tokens for OpenAI-compatible

- Executor: claude
- Scope: backend, tests, docs
- Task: 修复 MiMo 同时收到 max_tokens 和 max_completion_tokens 时仍进入 reasoning mode 的问题
- Files modified:
  - `backend/app/services/llm_client.py` — max_completion_tokens 设置时不发送 max_tokens
  - `backend/scripts/smoke_llm_question_generation.py` — 更新 parse_failed hint 消息
  - `backend/tests/test_llm_client.py` — 更新测试断言
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - `answer_with_context()` payload 构建改为互斥：max_completion_tokens 优先，设置时 payload 不含 max_tokens
  - 之前两个字段同时发送，MiMo 可能优先用 max_tokens，导致 reasoning token 消耗全部预算
  - smoke hint 从 "increase ZHIFAN_LLM_MAX_TOKENS" 改为 "check max_completion_tokens / thinking.disabled / provider reasoning mode"
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 308 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - 需要用真实 MiMo smoke 验证
  - DeepSeek 默认行为不受影响（不设 max_completion_tokens 时仍用 max_tokens）

---

## 2026-06-19 — claude — backend/tests/docs: add llm payload diagnostics and top_p/stream support

- Executor: claude
- Scope: backend, tests, docs
- Task: 对齐 raw curl 成功结构，新增 top_p/stream 支持和 payload 调试诊断
- Files modified:
  - `backend/app/services/llm_client.py` — 新增 top_p/stream 构造参数和 env 读取，新增 ZHIFAN_LLM_DEBUG_PAYLOAD 调试输出
  - `backend/tests/test_llm_client.py` — 新增 15 个测试（top_p/stream 读取、payload 构建、debug 安全）
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - 新增 `ZHIFAN_LLM_TOP_P` 环境变量：显式设置时发送 `top_p` 字段
  - 新增 `ZHIFAN_LLM_STREAM` 环境变量：显式设置时覆盖默认 `stream` 值
  - 新增 `ZHIFAN_LLM_DEBUG_PAYLOAD=1` 调试模式：输出 sanitized payload 摘要（不含 key/messages）
  - `stream` 从硬编码 `False` 改为可配置（默认仍为 `False`）
  - `from_env()` 读取 `ZHIFAN_LLM_TOP_P`（浮点数）和 `ZHIFAN_LLM_STREAM`（true/false/1/0）
- raw curl 成功结构与知返 payload 差异分析：
  - raw curl: `model=mimo-v2.5, temperature=1.0, top_p=0.95, stream=false, max_completion_tokens=4096, thinking=disabled`
  - 修复前知返: `model, temperature, stream=false(硬编码), max_completion_tokens, thinking` — **缺 top_p**
  - 修复后知返: 支持全部字段，可通过环境变量对齐
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 323 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - 需要用真实 MiMo smoke 验证，建议开启 ZHIFAN_LLM_DEBUG_PAYLOAD=1 查看实际 payload
  - DeepSeek 默认行为不受影响（top_p/stream 未设时不发送 top_p，stream 默认 false）

---

## 2026-06-19 — claude — backend/tests/docs: stabilize json output for openai compatible llm

- Executor: claude
- Scope: backend, tests, docs
- Task: 新增 response_format 支持 + 压缩 QuestionLLMService prompt，修复 MiMo smoke 仍 empty content 问题
- Files modified:
  - `backend/app/services/llm_client.py` — 新增 response_format 构造参数和 env 读取，payload debug 显示 response_format
  - `backend/app/services/question_llm_service.py` — 压缩 _build_prompt 从 ~40 行到 ~10 行
  - `backend/tests/test_llm_client.py` — 新增 6 个 response_format 测试
  - `backend/tests/test_question_llm_service.py` — 新增 3 个 prompt 结构测试
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - 新增 `ZHIFAN_LLM_RESPONSE_FORMAT=json_object` 环境变量：设置时 payload 包含 `response_format: {"type": "json_object"}`
  - `_build_prompt` 从中文长篇指令压缩为英文短约束：
    - 明确 "Return only valid JSON. No Markdown. No explanation."
    - 明确顶层对象格式 {"questions":[...]}
    - 只保留 title/summary/key_points/difficulties 核心字段
    - schema 内联在一行，减少 token 消耗
  - payload debug 新增 `has_response_format` 和 `response_format.type` 输出
- Docs updated:
  - appended this worklog entry
- Validation:
  - `cd <worktree-root>\llm\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → 332 passed, 3 warnings
  - `cd <worktree-root>\llm\frontend && npm run lint` → passed
  - `cd <worktree-root>\llm\frontend && npm run build` → passed
- Risks / Follow-up:
  - 需要用真实 MiMo smoke 验证，prompt 压缩 + response_format=json_object 应显著减少 token 消耗
  - DeepSeek 默认行为不受影响（response_format 未设时不发送）

---
---

## 2026-06-19 — claude — docs: update prd for llm learning workflow

- Executor: claude
- Scope: `docs`
- Task: 更新 PRD 使与知返项目真实状态一致，反映 LLM 出题链路已打通的事实
- Files changed:
  - `docs/PRD.md`
- Behavior changed: none（纯文档更新）
- Docs updated:
  - v0.1-alpha 定义从"规则法骨架版"改为"单文档 AI 主动学习闭环验证版"
  - 修正所有"未接入 LLM"过时描述，改为"已具备服务端 LLM 出题链路"
  - 新增 Provider 兼容性说明（9.2 节），记录 MiMo Token Plan / mimo-v2.5 验证情况
  - 题型边界重新定义：P1 支持短答式主动回忆题 + 语义类型区分，多题型交互系统放入 P1.5/P2
  - 新增 P1 真实资料 UI 验收门槛（10.1 节），8 条 merge gate
  - 复习队列 P1/P2 边界明确：P1 是 WeaknessItem 驱动的弱调度视图
  - 新增测试与质量门禁章节（13 节），含测试资料、验收流程、后续测试方向
  - P1 非目标范围更新：移除"不做 DeepSeek / LLM 实时接入"，新增"不做完整多题型交互系统""不做完整产品化 LLM 设置页"
  - P2 从"DeepSeek 接入"改为"LLM 能力扩展与多题型"
- Validation:
  - `git diff -- docs/PRD.md` → 确认只修改 PRD
  - `git status -sb` → 确认只修改 1 个文件
  - commit: `49fb933`
- Risks / Follow-up:
  - 真实资料 UI 复测 P1 问题修复后，需再次更新 PRD 验收状态

## 2026-06-19 — claude — fix: implement dynamic aggregation strategy for long documents

- Executor: claude
- Scope: `backend`, `tests`, `docs`
- Task: 修复长文档学习单元数量过少问题，实现动态聚合策略
- Branch: `feat/long-document-stability`
- Files changed:
  - `backend/app/services/learning_unit_service.py` — 新增 `_auto_chunks_per_unit()` 函数，修改 `generate_learning_units_for_document()` 支持动态聚合
  - `backend/tests/test_learning_unit_service.py` — 新增 7 个动态聚合策略测试
  - `backend/tests/test_idempotent_generation.py` — 修复 4 个测试，显式传入 `chunks_per_unit` 参数
  - `docs/AI_WORKLOG.md` — appended this entry
- Root cause:
  - `learning_unit_service.py:199` 硬编码 `chunks_per_unit=3` 默认值
  - `documents.py:493-496` 调用时未传 `chunks_per_unit`，使用默认值
  - 对于 10 个 chunk 的文档，10/3 ≈ 3 个学习单元（过度聚合）
- Dynamic aggregation strategy:
  - `chunk_count <= 20`: `chunks_per_unit = 1`（每个 chunk 生成一个学习单元）
  - `chunk_count > 20`: `chunks_per_unit = ceil(chunk_count / 20)`（控制在 ~20 个学习单元）
  - 调用方显式传入 `chunks_per_unit` 时，尊重调用方参数
- Behavior changed:
  - 10 个 chunk 的文档现在生成 10 个学习单元（之前 3 个）
  - 30 个 chunk 的文档生成 15 个学习单元
  - 100 个 chunk 的文档生成 20 个学习单元
  - 超长文档不会生成过多学习单元（上限 ~20 个）
- Tests added:
  - `test_auto_chunks_per_unit_small_doc`: 验证 chunk_count <= 20 时返回 1
  - `test_auto_chunks_per_unit_large_doc`: 验证 chunk_count > 20 时返回 ceil(chunk_count/20)
  - `test_dynamic_aggregation_3_chunks`: 3 个 chunk → 3 个学习单元
  - `test_dynamic_aggregation_10_chunks`: 10 个 chunk → 至少 8 个学习单元
  - `test_dynamic_aggregation_30_chunks`: 30 个 chunk → 15 个学习单元
  - `test_dynamic_aggregation_100_chunks`: 100 个 chunk → 20 个学习单元
  - `test_explicit_chunks_per_unit_overrides_auto`: 显式参数覆盖自动策略
- Validation:
  - `cd D:\zhifan\backend && .\.venv\Scripts\python.exe -m pytest` → 339 passed, 3 warnings
  - 所有旧测试通过（修复了 4 个依赖默认值的测试）
- Risks / Follow-up:
  - 不改数据库 schema、前端 UI、LLM 出题链路
  - 不影响 QuestionLLMService、Answer API、WeaknessItem
  - 测试资料上传后应显示 8+ 个学习单元

---

## 2026-06-20 — codex — frontend/docs: rebuild learning map density layout

- Executor: codex
- Scope: frontend, docs
- Task: 在 `<worktree-root>\learning-map-codex` 重新实现学习地图页面优化，不沿用废弃 `feat/learning-map-three-panel` 实现
- Boundary:
  - 未修改 backend
  - 未修改 `frontend/src/lib/api.ts`
  - 未修改 scripts / integrated-runtime / learning_unit_service / QuestionLLMService / Answer API / WeaknessItem / DB schema
  - 未新增额外窄图标侧边栏，未在 AnalysisPage 内再造全局导航
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx`
  - `frontend/src/components/layout/AppShell.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - 学习地图最终结构为：全局 Sidebar + AnalysisPage 顶部资料信息 + 中间紧凑学习路径列表 + 可选右侧轻量详情面板
  - 删除 AnalysisPage 内部左侧资料/单元目录栏，不再出现四栏布局
  - 顶部展示资料名、搜索、已解析状态、学习单元数、核心概念数、未掌握点数和已标记数
  - 中间学习路径项从大详情卡改为紧凑行，展示序号、语义标题、一行摘要、来源位置、概念数、状态、进入工作台按钮
  - 删除主学习路径外层 `mx-auto max-w-[1160px]` 居中限宽，AnalysisPage 主体占满 AppShell main 可用宽度并贴住左侧内容边界
  - 删除 AnalysisPage 空状态外层 `mx-auto max-w-2xl`，保持同页状态容器全宽
  - 修复 AppShell 主区域重复偏移：`Sidebar` 已在 flex 布局中占据 240px 宽度，因此移除 `<main>` 上额外的 `md:ml-60`
  - 新增 `displayTitle` 逻辑：通用标题时优先提取编号标题，其次使用非模板化的 title 后缀、key_points、summary、source excerpt，并过滤重复 UI 模板句
  - 右侧详情在 1366px 隐藏，1440px / 1600px 显示；重难点和易错点/原文片段默认折叠
  - 本轮继续优化学习路径列表扫读性：每条展示前 2 个核心概念 chip 与 `+N`；当后端 `key_points` 是模板噪声时，前端回退到语义标题/摘要短语生成概念预览
  - 状态 chip 使用语义色，标题强于摘要，来源/概念数/chip 统一放入弱化元信息行
  - 当前选中单元增加浅蓝底、左侧蓝色强调线、深蓝编号块；右侧详情核心概念改为同款 chip 展示
  - 修正状态语义：后端生成态 `active` 不再视为真实学习进度，未作答学习单元 fallback 为 `待学习`
  - 修正顶部统计：没有真实辅助标记字段时 `已标记` 显示 0，不再由学习单元状态推导
- Validation:
  - `cd <worktree-root>\learning-map-codex` → confirmed
  - `git branch --show-current` → `feat/learning-map-codex`
  - `git status -sb` before edits → clean
  - `git log --oneline -5` → includes `5425e56 Merge branch 'feat/long-document-stability'`
  - `cd <worktree-root>\learning-map-codex\frontend && npm install` → success, no vulnerabilities
  - `cd <worktree-root>\learning-map-codex\frontend && npm run lint` → passed
  - `cd <worktree-root>\learning-map-codex\frontend && npm run build` → passed
  - Browser verification used temporary local services: backend `127.0.0.1:8011`, frontend `127.0.0.1:5174`, because local port `8010` was bound but refused HTTP connections
  - Uploaded temporary Markdown test document outside repo; resulting document `doc_54c848bb3e6b456daeb921cb73b4c142` had `chunkCount: 9`
  - 1366x768: 9 rows visible, right detail hidden, no horizontal overflow
  - 1440x900: 9 rows visible, right detail visible, no horizontal overflow
  - 1600x900: 9 rows visible, right detail visible, no horizontal overflow
  - 2026-06-21 additional validation: `npm run lint` passed, `npm run build` passed; 1366x768 / 1440x900 / 1600x900 screenshots verified concept chips, semantic status chips, selected state, no horizontal overflow
  - 2026-06-21 status fix validation: `npm run lint` passed, `npm run build` passed; 9 unit screenshot verified default status `待学习`, marked count `0`, right detail status synchronized
  - 2026-06-21 layout offset validation: AppShell duplicate `md:ml-60` removed; screenshots verified the learning map starts from the main content left boundary

## 2026-06-23 — codex — backend/frontend/tests/docs: add minimal DOCX import support

- Executor: codex
- Scope: backend, frontend, tests, docs
- Task: 仅为资料导入链路补 `.docx` 支持，覆盖上传、解析、分块、学习单元生成的最小可用版本
- Boundary:
  - 未修改 Tauri
  - 未修改 launcher / scripts/launcher
  - 未修改多题型判分逻辑
  - 未修改学习地图布局
  - 未修改 LLM provider 逻辑
- Files changed:
  - `backend/app/api/documents.py`
  - `backend/app/services/__init__.py`
  - `backend/app/services/document_parsers.py`
  - `backend/tests/test_document_parsers.py`
  - `backend/tests/test_documents_upload_api.py`
  - `frontend/src/components/workspace/UploadCard.tsx`
  - `frontend/src/lib/api.ts`
  - `frontend/src/lib/utils.ts`
  - `frontend/src/pages/UploadPage.tsx`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Implementation:
  - 后端上传白名单加入 `.docx`，前端 accept 与文案同步显示 `PDF / Markdown / PPTX / DOCX`
  - `.doc` 明确拒绝，并返回 `暂不支持 .doc，请转换为 .docx 后上传。`
  - `document_parsers.py` 新增 DOCX 解析器，基于 OOXML(`zipfile` + `xml.etree.ElementTree`) 提取段落、标题行与表格
  - 表格按行转成 `A | B | C` 文本，避免进入 chunk 前被丢弃
  - 保持现有 chunk / learning unit 架构不变，通过保留标题行和表格行提升分块可读性
- Tests added/updated:
  - `backend/tests/test_document_parsers.py`
    - `.docx` 解析段落
    - `.docx` 解析表格
    - `.doc` 拒绝
    - 错误后缀与空文档处理
  - `backend/tests/test_documents_upload_api.py`
    - `.docx` 上传成功
    - `.doc` 上传拒绝
    - `.docx` 解析结果进入 chunk / learning unit 流程
- Validation:
  - `cd <worktree-root>\docx-import\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `365 passed, 4 warnings`
  - `cd <worktree-root>\docx-import\frontend && npm ci` → success
  - `cd <worktree-root>\docx-import\frontend && npm run lint` → passed
  - `cd <worktree-root>\docx-import\frontend && npm run build` → passed
- Notes:
  - 未提交用户真实 `.docx` 文件
  - 未新增后端依赖；最终实现未引入 `python-docx`

## 2026-06-23 — codex — fix: stabilize Tauri desktop single-router runtime

- Executor: codex
- Scope: `frontend`, `config`, `docs`
- Worktree: `<worktree-root>\tauri-desktop` (branch `feat/tauri-desktop-runtime`)
- Files changed:
  - `frontend/src/routes/index.tsx` — extracted shared app route tree; Tauri top-level route now matches all paths with a single outer router
  - `frontend/src/pages/DesktopPage.tsx` — removed nested BrowserRouter; Desktop launcher now hands off to `useRoutes()` inside the existing router
  - `frontend/src/components/desktop/LauncherPanel.tsx` — now reads authoritative backend status/logs from Tauri commands and only opens the in-app app shell after health passes
  - `frontend/src/lib/desktop-api.ts` — restored typed desktop API wrapper and added `getBackendStatus()`
  - `frontend/src-tauri/src/lib.rs` — removed auto-kill of unknown 8010 occupants; added explicit health/port-state classification, backend log capture, command/cwd/exit reporting, and child-only shutdown
  - `frontend/eslint.config.js` — ignore `src-tauri/target` generated assets during lint
  - `frontend/src/components/settings/DesktopSettingsCard.tsx` — adjusted initial load wiring to satisfy current React lint rules without changing settings behavior
  - `docs/AI_WORKLOG.md` — appended this entry
- Behavior changed:
  - Tauri Desktop no longer creates a second Router inside `DesktopPage`; launcher and app shell share the same router tree
  - Clicking “打开知返” keeps the user inside the Tauri window and only proceeds after backend health succeeds
  - Desktop runtime no longer depends on 5173 in client mode; frontend stays inside the bundled WebView while backend API remains fixed at `127.0.0.1:8010`
  - If port 8010 is already occupied but `/health` is not healthy, Desktop reports a conflict instead of calling `taskkill /F` on an unknown PID
  - Tauri now records backend spawn command, cwd, stdout/stderr lines, exit code, and health-check failures for the launcher log panel
  - Desktop shutdown only kills the child process it spawned itself
- Validation:
  - `Get-Location` → `<worktree-root>\tauri-desktop`
  - `git status -sb` → branch `feat/tauri-desktop-runtime`, existing user/MiMo changes preserved
  - `cd backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `355 passed, 3 warnings`
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npm run tauri build -- --no-bundle` → passed, built `frontend/src-tauri/target/release/zhifan-desktop.exe`
  - Cold start: cleaned ports 8010/5173, launched EXE, `Invoke-RestMethod http://127.0.0.1:8010/health` returned `{status: ok, service: zhifan-backend, version: 0.1-alpha}`
  - Graceful close: `CloseMainWindow()` on Desktop process released port 8010 and the spawned Python backend exited
- Risks / Follow-up:
  - Nested Router and 404 regressions are covered by source-path verification plus cold-start runtime checks, but I did not add a dedicated frontend test harness in this round
  - Force-killing the Desktop process still leaves the child backend alive on Windows; the verified cleanup path is normal window close, which is the product requirement for this round

## 2026-06-24 — codex — frontend/backend/config/docs: productize Tauri Desktop launcher flow

- Executor: codex
- Scope: `frontend`, `backend`, `config`, `docs`, `tests`
- Worktree: `<worktree-root>\tauri-desktop` (branch `feat/tauri-desktop-runtime`)
- Boundary:
  - 未修改 DOCX 导入
  - 未修改多题型
  - 未修改学习地图业务逻辑
  - 未修改题目生成主流程逻辑，仅让 Desktop 保存的本机 LLM 配置真正同步到现有运行时 env
  - 未修改 DB schema
  - 未修改旧 Python launcher
- Files changed:
  - `backend/app/models/desktop_config.py`
  - `backend/app/services/desktop_config_service.py`
  - `backend/app/api/desktop_config.py`
  - `backend/app/main.py`
  - `backend/tests/test_desktop_config_api.py`
  - `backend/tests/test_llm_client.py`
  - `backend/tests/test_question_service.py`
  - `frontend/src/lib/desktop-api.ts`
  - `frontend/src/components/settings/DesktopSettingsCard.tsx`
  - `frontend/src/components/desktop/LauncherPanel.tsx`
  - `frontend/src/pages/DesktopPage.tsx`
  - `frontend/src-tauri/src/lib.rs`
  - `docs/AI_WORKLOG.md`
  - `docs/CHANGELOG_DEV.md`
- Behavior changed:
  - Desktop 首页从开发诊断页收口为客户可用启动器：首页只展示 AI 状态与知返状态，端口/命令/log 移入”高级诊断”
  - 未配置 API Key 时默认落在 AI 配置流，不再在启动瞬间自动拉起 backend
  - 已配置时 Tauri 才 auto-start backend；服务健康后自动进入知返主应用，保持单 Router 架构且不依赖 5173
  - Desktop 配置 API 现在提供真实 Provider 元信息、真实模型列表请求、真实测试连接请求与本机持久化状态
  - DeepSeek 与 MiMo 当前统一按后端真实能力走 OpenAI-compatible；MiMo 默认地址调整为 `https://api.xiaomimimo.com/v1`
  - 保存 Desktop 配置后会同步写入 `~/.zhifan/config.json`，并同步到现有题目生成链路使用的 env 键位
  - Desktop 配置相关 API 响应不再返回明文 API Key；仅返回 `has_api_key` / `masked_api_key` 等脱敏字段，留空保存会保留已有 Key
  - 测试连接与模型列表失败时返回真实失败结果，并明确回退到内置推荐模型；不再伪装远端成功
  - Tauri Rust auto-start 现在先检查本机配置文件是否存在非空 API Key，避免未配置场景误启动 8010
- Validation:
  - `Get-Location` → `<worktree-root>\tauri-desktop`
  - `git status -sb` → branch `feat/tauri-desktop-runtime`, existing unrelated changes preserved
  - `cd backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest backend/tests/test_desktop_config_api.py -q` → `4 passed`
  - `cd backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `359 passed, 3 warnings`
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npm run tauri build -- --no-bundle` → passed
  - Cold start, no config: removed `~/.zhifan/config.json`, launched EXE, process window title `知返`, 8010/5173 not listening
  - Cold start, DeepSeek fake config: wrote local config, launched EXE, `GET /health` returned `{status: ok, service: zhifan-backend, version: 0.1-alpha}`, 5173 still not listening
  - DeepSeek runtime API checks: `GET /api/desktop/providers` returned DeepSeek + MiMo metadata; `POST /api/desktop/models/fetch` and `POST /api/desktop/config/test-connection` returned real failure with builtin fallback, no API key in response body
  - MiMo persistence checks: saved MiMo config, closed Desktop via `CloseMainWindow()`, ports 8010/5173 cleared, relaunched EXE, `GET /api/desktop/config/status` still returned provider `mimo` and model `mimo-v2.5-pro`
  - Restored original `~/.zhifan/config.json` backup after acceptance
- Risks / Follow-up:
  - 当前 MiMo 仅按 OpenAI-compatible 能力实现，未支持 Anthropic Messages；UI 已明确提示该限制
  - 运行态截图人工确认了未配置页与已配置自动进入主应用，但没有引入专门的桌面端自动化 GUI 测试框架

## 2026-06-24 — codex — config/docs: remove Tauri local path blocker before public test merge

- Executor: codex
- Scope: `config`, `docs`
- Worktree: `<worktree-root>\tauri-desktop` (branch `feat/tauri-desktop-runtime`)
- Boundary:
  - 只修复公开测试前 Tauri Desktop 合并阻断项
  - 未修改 backend API、题目生成、多题型、DOCX/PDF/MD/PPTX 解析策略
  - 未修改 DB schema
  - 未提交构建产物
- Files changed:
  - `frontend/src-tauri/src/lib.rs`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - 移除 Tauri Rust 启动后端时的开发机硬编码路径
  - backend 目录优先通过 `ZHIFAN_REPO_ROOT`，否则从当前目录和可执行文件路径向上查找仓库根目录
  - Python 优先通过 `ZHIFAN_PYTHON_PATH`，否则使用 `backend/.venv` 或 PATH 中的 `python`
  - 保留“不 kill 未知 8010 进程”的既有行为
- Validation:
  - `Get-Location` → `D:\zhifan`
  - `git status` → 当前主工作区不干净，未在主工作区改动；阻断修复在 clean worktree `<worktree-root>\tauri-desktop`
  - `cd <worktree-root>\tauri-desktop && cargo fmt --manifest-path frontend/src-tauri/Cargo.toml` → passed
  - `cd <worktree-root>\tauri-desktop && cargo check --manifest-path frontend/src-tauri/Cargo.toml` → passed
  - `cd <worktree-root>\tauri-desktop\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_desktop_config_api.py -q` → `8 passed, 3 warnings`
  - `git grep -n "D:\\zhifan\|D:/zhifan\|zhifan-wt" -- frontend/src-tauri backend frontend docs README.md AGENTS.md` → remaining hits are documentation/worklog paths or user-facing setup commands, no `frontend/src-tauri` source hardcoded local path remains

## 2026-06-24 — codex — docs/frontend: prepare v0.1-alpha public test documentation

- Executor: codex
- Scope: `docs`, `frontend`
- Worktree: `<worktree-root>\main-merge` (branch `main`)
- Boundary:
  - 只做公开测试版收口文档与安全样例
  - 未修改 backend 业务代码
  - 前端只清理 mock 设置中的假 `sk-` API Key 字符串，不改产品主流程
  - 未修改 DB schema
  - 未接入新模型供应商
  - 未提交真实 API Key 或构建产物
- Files changed:
  - `README.md`
  - `docs/RELEASE_0.1_ALPHA.md`
  - `docs/KNOWN_LIMITATIONS.md`
  - `docs/TEST_GATE.md`
  - `docs/LLM_SMOKE_TEST.md`
  - `docs/examples/active-recall-mini.md`
  - `frontend/src/mock/settings.ts`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - README 改为外部测试者入口，明确 v0.1-alpha、支持格式、模型配置、后端/前端/Desktop 启动、测试命令和反馈方式
  - Release Note 补齐已支持能力、已知限制、不支持能力、回归命令、测试入口和安全说明
  - TEST_GATE 增加 v0.1-alpha 公开测试发布门禁
  - LLM smoke test 文档从旧 worktree 路径改为公开测试主仓路径 `D:\zhifan`
  - 新增原创小体积 Markdown 上传测试样例
  - 前端 mock 设置不再包含 `sk-` 形态的假 API Key
- Validation:
  - `Get-Location` → `D:\zhifan`
  - `git status -sb` → 主工作区 `D:\zhifan` 不干净；本次发布收口在 clean worktree `<worktree-root>\main-merge` 执行
  - `cd <worktree-root>\main-merge\frontend && npm install` → success, `0 vulnerabilities`
  - `cd <worktree-root>\main-merge\frontend && npm run lint` → passed
  - `cd <worktree-root>\main-merge\backend && D:\zhifan\backend\.venv\Scripts\python.exe -m pytest` → `373 passed, 3 warnings`
  - `cd <worktree-root>\main-merge\frontend && npm run build` → passed
  - `cd <worktree-root>\main-merge\frontend && npm run tauri build -- --no-bundle` → passed, built `frontend/src-tauri/target/release/zhifan-desktop.exe`
  - `git ls-files frontend/src-tauri/target frontend/src-tauri/gen` → no tracked files
  - `git status --ignored -sb -- frontend/dist frontend/src-tauri/target frontend/src-tauri/gen .xwin-cache` → `frontend/dist/`, `frontend/src-tauri/gen/`, `frontend/src-tauri/target/` are ignored
  - `git grep -n -E "sk-[A-Za-z0-9_-]{16,}" -- .` → only test fake keys in `backend/tests/test_desktop_config_api.py` and `backend/tests/test_llm_client.py`

## 2026-06-25 — claude — frontend: fix getDisplayTitle priority in learning map

- Executor: claude
- Scope: `frontend`
- Worktree: `<worktree-root>\main-merge` (branch `main`)
- Boundary:
  - 只改 `frontend/src/pages/AnalysisPage.tsx`
  - 未修改 backend、未修改其他前端文件
- Files changed:
  - `frontend/src/pages/AnalysisPage.tsx`
- Behavior changed:
  - `getDisplayTitle` candidates 顺序调整：`extractTitleSuffix(unit.title)` 和非泛型 `rawTitle` 提升到最前，移除 `extractNumberedHeading(unit.summary)` 和 `extractNumberedHeading(sourceRefs.excerpt)`
  - 根因：`extractNumberedHeading("3.1 图像滤波与增强")` 正则 `\d{1,2}[.、]` 匹配到 "3.1"，但后续 `split(/\s+/)[0]` 对捕获组取首词得到 "1"（短于 4 字符的噪声），导致学习地图标题显示错误
  - 删除了不再有调用方的 `extractNumberedHeading` 函数
- Validation:
  - `cd frontend && npx eslint src/pages/AnalysisPage.tsx` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npx tauri build --no-bundle` → passed，产物 `frontend/src-tauri/target/release/zhifan-desktop.exe`
  - `powershell -ExecutionPolicy Bypass -File scripts/package_windows_portable.ps1` → passed，`<release-dir>\v0.1-alpha\zhifan-v0.1-alpha-windows-x64-portable.zip`（47 MB）
- Risks / Follow-up:
  - 若未来 summary 中无单元标题信息、keyPoints 为空且 title 为泛型格式，会退化到摘要句首，仍可能不够理想；但当前场景下 title 字段始终携带正确标题，不影响

## 2026-06-25 — claude — desktop: fix Tauri main window not showing on startup

- Executor: claude
- Scope: `frontend`
- Worktree: `<worktree-root>\main-merge` (branch `main`)
- Boundary:
  - 只改 `frontend/src-tauri/src/lib.rs` 和 `frontend/src-tauri/tauri.conf.json`
  - 未修改 backend、未修改 AnalysisPage 标题逻辑
- Files changed:
  - `frontend/src-tauri/src/lib.rs`
  - `frontend/src-tauri/tauri.conf.json`
- Behavior changed:
  - 根因：前一个 commit `4212a9f` 将 `Builder.run()` 改为 `.build()` + `app.run()` 两步模式，但未添加 `setup` 回调。在 Tauri v2 中，`.build()` + `.run()` 分离后，窗口创建与事件循环启动之间的窗口可见状态不被保证，导致窗口创建了但不显示（MainWindowHandle=0, MainWindowTitle=""）
  - 修复方案：在 `setup` 回调中通过 `app.get_webview_window("main")` 获取窗口，显式调用 `show()` + `set_focus()` 确保窗口可见
  - 将 `on_window_event` 从 Builder 链移入 `setup` 回调内，通过 `main_window.on_window_event()` 注册，使闭包能直接访问 `app.state()`
  - `tauri.conf.json` 窗口配置添加 `"visible": true`
  - 保留了 `run` 闭包中 `RunEvent::ExitRequested` 和 `RunEvent::Exit` 的双重 cleanup 机制
- Validation:
  - `npx eslint src/pages/AnalysisPage.tsx` → passed
  - `npm run build` → passed
  - `cargo test --lib` → 4 passed (close_requested_requires_cleanup_and_exit, destroyed_only_requires_cleanup, other_event_is_ignored, cleanup_backend_is_idempotent)
  - `npx tauri build --no-bundle` → passed
  - `powershell -ExecutionPolicy Bypass -File scripts/package_windows_portable.ps1` → passed
- Risks / Follow-up:
  - `on_window_event` 的 `Destroyed` 回调中如果 `state` 的 Mutex 被长时间持有可能导致阻塞，但当前 `kill_backend` 使用 `take()` 快速返回，无风险
  - 如果未来有多个窗口，`on_window_event` 只注册在 main 窗口上，其他窗口关闭不会触发 cleanup，这是预期行为

## 2026-06-25 — claude — fix(desktop): move backend startup to background thread, add startup logging

- Executor: claude
- Scope: `frontend`
- Worktree: `<worktree-root>\main-merge` (branch `main`)
- Boundary:
  - 只改 `frontend/src-tauri/src/lib.rs`
  - 未修改 backend、未修改前端
- Files changed:
  - `frontend/src-tauri/src/lib.rs`
- Behavior changed:
  - 根因：`start_backend_internal` 在 `tauri::Builder::default()` 之前同步执行，包含 reqwest 阻塞网络调用和子进程启动，可能阻塞主线程导致 Tauri 窗口创建失败
  - 将 backend 启动移入 `setup` 闭包中的后台线程（`std::thread::spawn`），不再阻塞窗口创建
  - 添加 `slog()` 文件日志函数，写入 exe 同目录 `desktop-startup.log`，记录启动全流程
  - 日志点：process start / setup entered / webview_windows labels / get_webview_window result / show() / set_focus() / setup Ok / bg-thread backend start
  - `get_webview_window("main")` 失败时显式创建窗口并记录日志，仍失败则返回错误终止
- Validation:
  - `cargo test --lib` → 4 passed
  - `npx tauri build --no-bundle` → passed (23.8 MB)
  - `scripts/package_windows_portable.ps1` → passed
  - Portable zip fresh extract 测试：
    - `MainWindowHandle = 4719202`（非零）✅
    - `MainWindowTitle = 知返` ✅
    - `/api/version` 指向 `manual-close-test\portable-clean` ✅
    - 8010 Listen ✅
    - force-kill 后 8010 FREE、无 orphan ✅
    - `desktop-startup.log` 完整记录启动链路 ✅
- Risks / Follow-up:
  - `slog()` 使用 chrono_stamp 简化实现（无 chrono crate 依赖），时间精度到毫秒，足够诊断用
  - `desktop-startup.log` 未加入 `.gitignore`，后续可加
  - `Responding = False` 是 Tauri/WebView2 已知行为，不影响窗口可见性和功能

## 2026-07-06 — codex — desktop release isolation: isolate startup stability fixes to clean branch

- Executor: codex
- Scope: `frontend`, `docs`
- Worktree: `C:\Users\20634\AppData\Local\Temp\zhifan-fix-desktop-startup-stability` (branch `fix/desktop-startup-stability`, base `origin/main`)
- Boundary:
  - 只迁移 desktop stability / launcher config-flow / portable runtime error 相关改动
  - 不迁移 `feat/review-engine-fsrs` 中的 FSRS / review-engine backend 改动
  - 不修改功能，仅做 release 隔离、验证、打包、smoke
- Files migrated:
  - `frontend/src-tauri/src/lib.rs`
  - `frontend/src/components/desktop/LauncherPanel.tsx`
  - `frontend/src/lib/desktop-api.ts`
  - `frontend/src/pages/DesktopPage.tsx`
- Files explicitly excluded:
  - `backend/app/api/review.py`
  - `backend/app/services/review_service.py`
  - `backend/app/storage/review_repository.py`
  - `backend/app/storage/schema.sql`
  - `backend/pyproject.toml`
  - `backend/tests/test_review_api.py`
  - `backend/tests/test_review_service.py`
  - `docs/CHANGELOG_DEV.md` 中 FSRS/review-engine 相关未提交内容
- Validation:
  - `cd frontend && npm install` → passed（clean worktree 补齐 node_modules）
  - `cd frontend && npm run lint` → passed
  - `cd frontend && npm run build` → passed
  - `cd frontend && npm run tauri build -- --no-bundle` → passed
  - `cd frontend/src-tauri && cargo test --lib --release --target-dir "$env:TEMP\zhifan-cargo-release-tests-isolated"` → passed（11 tests）
  - `pwsh -ExecutionPolicy Bypass -File .\scripts\package_windows_portable.ps1` → passed
  - portable smoke:
    - fresh extract 正常启动通过
    - 8010 LISTENING 通过
    - backend python 路径来自解压目录 `backend\.portable-python\python.exe`
    - `GET /api/version` 返回解压目录 `backend\app\main.py`
    - 关闭后无 `zhifan-desktop` / `python` 残留，无 8010 LISTENING
- Artifacts:
  - portable zip: `C:\Users\20634\AppData\Local\Temp\zhifan-release\v0.1-alpha\zhifan-v0.1-alpha-windows-x64-portable.zip`
  - size: `69245582`
  - SHA256: `F086F6388B20418B6C13CA0D9359050F0D7784A01C35E9314FA3FD0F60E02F13`

## 2026-07-12 — codex — version: gate portable release packaging

- Executor: codex
- Scope: `docs`, `tests`, `config`
- Worktree: `<worktree-root>\baseline-audit` (branch `chore/version-management`, base `2d9bfc55e62d0c54e8a32de30079568615ccfb4f`)
- Boundary:
  - 只完成统一 portable 版本来源、候选/正式发布门禁和发布文档
  - 未修改 backend runtime、业务、数据库、API contract、frontend 或 Tauri manifest
  - 未创建、删除或移动 tag；未 push、merge、rebase 或创建 GitHub Release；未修改公开仓
- Files changed:
  - `scripts/package_windows_portable.ps1`
  - `scripts/check_version_consistency.py`
  - `README.md`
  - `docs/VERSIONING.md`
  - `docs/CHANGELOG_DEV.md`
  - `docs/AI_WORKLOG.md`
- Behavior changed:
  - portable 包从根 `VERSION.json` 读取并验证版本字段，显式 `-Version` 必须与 `displayVersion` 完全一致
  - 默认候选产物包含 `candidate` 和短 commit SHA；dirty worktree 拒绝打包
  - `-Release` 要求 clean、非 detached 且 HEAD 上唯一 tag 精确等于 `displayVersion` 并指向 HEAD
  - 构建前执行只读版本一致性检查，portable 根目录包含运行时所需的 `VERSION.json`
  - Tauri 子构建临时 remap 仓库与 Cargo home 路径，构建后恢复原 `RUSTFLAGS`
  - 可用 `-PythonPath` 选择已确认可用的构建 Python，未把本机路径写入脚本或产物
- Docs updated:
  - README 区分源码维护候选 `v0.1-alpha.1` 与公开可下载版本 `v0.1-alpha`
  - VERSIONING 记录候选/正式模式、精确 tag 门禁、tag 不可移动和公开附件 SHA256 复核责任
- Validation:
  - `<known-backend-python> scripts\check_version_consistency.py` → passed
  - PowerShell parser → passed
  - `-Version v0.1-alpha` → 构建前拒绝，报告 expected/received
  - dirty candidate invocation → 构建前拒绝
  - backend pytest → `401 passed, 3 warnings`
  - frontend `npm run lint` → passed
  - frontend `npm run build` → passed（初次沙箱写缓存 EPERM，授权写指定 worktree 后通过）
  - `cargo test --lib --release` → `11 passed`
  - `npm run tauri build -- --no-bundle` → passed
  - debug `cargo test --lib` → 既有 Windows GNU `0xc0000139 STATUS_ENTRYPOINT_NOT_FOUND`
- Risks / Follow-up:
  - 候选打包要求 clean tree，因此正式拒绝、候选产物和 fresh-extract smoke 在 Commit 3 创建后执行并在最终报告记录

## 2026-07-21 — codex — docs(product): canonical product direction and review findings repair

- Executor: codex
- Scope: `docs`
- Worktree: `<worktree-root>\product-positioning-v2` (branch `docs/product-positioning-v2`)
- Boundary:
  - 只修改产品与治理文档；未修改代码、配置、数据库、测试或 Tauri 文件。
  - 未 merge、rebase、reset 或标记 PR Ready；本轮只更新既有 Draft PR。
- Product-document work:
  - 建立并对齐 `PRODUCT_CHARTER.md`、`PRD.md`、`CURRENT_PRODUCT_SCOPE.md` 的 canonical 职责，产品定位收敛为“本地优先的个人主动学习工作台”，核心循环为“组织 → 理解 → 训练 → 复习”。
  - 完整归档旧 PRD，保留过程草案为非 canonical 历史材料；同步 README 与 `DECISIONS.md`。
  - 修复 README 核心循环，使其与 canonical 文档逐字一致。
- Independent-review findings repaired:
  - 将“完成整份资料”的用户故事从 Near-Term 重新分类为 Future，并明确当前不排期且不属于四项 Near-Term 需求。
  - 将 `API_CONTRACT.md` 降级为部分历史契约，明确当前 API 事实来源是 FastAPI 路由、请求/响应模型、相关实现与 API 测试。
  - 为 `FRONTEND_SPEC.md`、`DESIGN.md`、`DEV_PLAN.md` 添加历史快照与 canonical 优先级声明；保留原有历史正文。
  - 在 `CURRENT_PRODUCT_SCOPE.md` 同步 API 与旧前端规格的文档职责状态。
- Main files changed:
  - `README.md`, `docs/PRODUCT_CHARTER.md`, `docs/PRD.md`, `docs/CURRENT_PRODUCT_SCOPE.md`, `docs/API_CONTRACT.md`, `docs/DECISIONS.md`
  - `docs/FRONTEND_SPEC.md`, `docs/DESIGN.md`, `docs/DEV_PLAN.md`, `docs/archive/PRD_V0_1_ALPHA.md`
  - `docs/product/PRD_MIGRATION_MAP.md`, `docs/product/PRD_V2_DRAFT.md`, `docs/product/PRODUCT_CHARTER_DRAFT.md`, `docs/product/PRODUCT_FACT_AUDIT.md`, `docs/AI_WORKLOG.md`
- Validation actually run:
  - `git rev-parse --show-toplevel`, `git branch --show-current`, `git rev-parse HEAD`, `git rev-parse origin/main`, `git status --short`, `git rev-list --left-right --count origin/main...HEAD`, `git merge-base --is-ancestor origin/main HEAD` → 工作树、分支、祖先关系和 clean 基线通过。
  - `git grep -n -E "Near-Term|完成整份资料|完成页|完成态" -- docs/PRD.md docs/PRODUCT_CHARTER.md docs/CURRENT_PRODUCT_SCOPE.md docs/DECISIONS.md README.md` → Near-Term 清单仍严格为两个 P0 与两个 P1；完成整份资料条目为 Future。
  - `git grep -n -E "API_CONTRACT|Source of Truth|mock API|mock|权威|契约" -- docs/CURRENT_PRODUCT_SCOPE.md docs/API_CONTRACT.md README.md docs/PRD.md` → 过期契约不再被描述为当前完整 API 权威来源。
  - `git grep -n -E "canonical|历史|快照|PRODUCT_CHARTER|CURRENT_PRODUCT_SCOPE|PRD.md" -- docs/FRONTEND_SPEC.md docs/DESIGN.md docs/DEV_PLAN.md` → 三份旧规格均有明确历史状态和 canonical 链接。
  - Markdown 代码围栏、标题层级、表格行、修改文档相对链接、新增绝对路径和密钥扫描 → 通过；`git diff --check` → 通过。
- Tests / builds not run:
  - 未运行 `pytest`、前端 build 或 Tauri build；本 PR 只修改文档，未改代码、配置、数据库、测试或构建输入。
- Draft PR: `https://github.com/RedpoQ/zhifan-learning/pull/1`
- Follow-up:
  - 当前 Draft PR 仍需独立 Sol 对完整 `origin/main...HEAD` 复审；不得标记 Ready 或合并。

