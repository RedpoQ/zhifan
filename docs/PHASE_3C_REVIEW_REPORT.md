# Phase 3 / Slice 3C — independent review candidate

## Candidate identity and outcome

```text
TASK=PHASE_3_SLICE_3C
BRANCH=feat/phase3c-no-key-loop
BASE_SHA=242eb1beb7fe5d488bfc49cba722ccdc6b8009ea
FILES_CHANGED=27
NO_KEY_RECALL=PASS
SOURCE_GROUNDING=PASS
PRE_SUBMIT_REFERENCE_HIDDEN=PASS
RAW_ANSWER_PERSISTENCE=PASS
SELF_ASSESSMENT=PASS
SELF_ASSESSMENT_REVISION=PASS
SYSTEM_EVALUATION_SEPARATION=PASS
UNKNOWN_SKIP_BOUNDARY=PASS
READ_ONLY_HISTORY=PASS
REVIEW_REATTEMPT=PASS
REVISION_SNAPSHOT_COMPATIBILITY=PASS
BACKEND_FOCUSED_TESTS=PASS (90)
BACKEND_FULL_TESTS=PASS (1102)
FRONTEND_TESTS=PASS (144)
FRONTEND_LINT=PASS
FRONTEND_BUILD=PASS
INTEGRATION_TESTS=PASS (real isolated backend + React + Chromium)
WINDOWS_E2E=NOT_RUN
ORIGINAL_WORKTREE_PRESERVED=YES (24 modified + 1 untracked; identical content)
KNOWN_LIMITATIONS=see below
REVIEW_STATUS=PENDING
STATUS=PASS (engineering candidate only)
PR_MERGED=NO
```

No Commit, Push, PR creation, Merge or release was performed. Remote main was
fetched and verified before creating the independent worktree at the exact base.
Candidate identity is base + exported full uncommitted diff (including new files),
not a fabricated commit SHA. Review bundle manifest/hash and execution logs are
provided separately outside tracked source. Any later change invalidates that
bundle identity and requires applicable revalidation.

## Audit and smallest changes

Inspected requested question/delivery/answer/review/storage/API/workbench/reader
surfaces. Reused 3B reading admission and v2 snapshot insertion. Existing rule
questions fabricate fallback relationships/transfer conditions; old text scoring
uses partial literal matching and can mishandle negation/synonyms. Neither is used
by the new source-bound recall path. They remain unchanged for old contracts;
this report does not declare their semantic defects globally solved.

Existing attempts/context lacked append-only self-check revisions; added a small
self-check table. Existing ReviewTask required a weakness, so its FK was relaxed
rather than inventing a failure. Reused E2 attempt binding without adding a new
state/scheduler. History uses actual read-only SQLite, not lazy review-list GET.
New pages use the shared router and existing Button/SourceCard components rather
than rewriting the large legacy workbench.

Details: [NO_KEY_RECALL_CONTRACT.md](NO_KEY_RECALL_CONTRACT.md).

## API / persisted structure changes

- Explicit source-bound task create/reuse and safe frozen delivery endpoints.
- Idempotent raw answer/skip submission; reference returned only after commit.
- Document history summary/detail GET, append self-check POST, explicit review
  POST and read-only manual review status GET.
- `attempt_self_assessments`: four PRD enums, Attempt identity, check timestamp,
  retry key and append order; update/delete/replacement rejected.
- `recall_submissions`: exact request fingerprint + Question/key → Attempt,
  optional ReviewTask. Submission/review binding is atomic and retry-safe.
- `review_tasks.weakness_item_id` becomes nullable; all old fields/rows and
  `review_validation_attempts` are retained. Repeated migration is tested.
- Frozen complete reading and sources are captured inside the existing immutable
  v2 Instrument Snapshot at creation. No older snapshot is modified.
- Raw text, action and time remain facts. System unknown/scorer not run, user
  self-assessment and competence evidence are separate. Self-check never changes
  Attempt result, mastery, validation, Snapshot, WeaknessItem or Policy.
- Retained source-bound instruments alone can be explicitly answered/reviewed
  after reprocessing; other old execution gates remain current-only.

## Actual user flow

1. Import/select material and LearningUnit; open **阅读完整正文**.
2. Click **开始无 Key 主动回忆** (also available from the workbench).
3. Click **开始主动回忆**: one generic source-bound self-retelling prompt.
4. Enter exact raw answer, or **明确跳过**. Reference is not rendered on this page.
5. After successful save, inspect original answer, timestamp, unknown evaluation,
   frozen full text, original quotes/page-or-slide scope and revision.
6. Select **符合参考内容 / 部分符合 / 不符合参考内容 / 无法确定** and save.
7. Open **查看资料学习历史**, reopen the record, and optionally revise self-check;
   earlier facts and their timestamps remain visible.
8. **再次主动回忆** explicitly creates/reopens a manual ReviewTask; original
   Question/Snapshot/reference are reused and a distinct Attempt is saved.
   Submitted review routes reopen the saved record without another write.

Missing grounding is a clear refusal; missing historical source is labeled,
never replaced by the current revision. Merely opening history creates nothing.

## Executed validation (Linux)

Canonical environment was created separately in this worktree, using installed
Python 3.12.14 and the documented editable `backend[dev]` setup. `pip check` passed.
Frontend used `npm ci` with the existing lockfile; no dependency manifest changed.
Environment: Python 3.12.14, SQLite 3.53.1, FastAPI 0.143.0, pytest 8.4.2,
httpx 0.28.1; Node 24.21.0, npm 11.19.0, Vitest 4.1.10,
Chromium 152.0.7977.82. Backend dependencies remain range-based without a lockfile.

From repository root:

```bash
bash scripts/backend-python.sh -m pytest tests/test_no_key_recall.py tests/test_evidence_history.py tests/test_review_validation.py tests/test_answer_service.py tests/test_document_reading.py
# PASS: 90 passed, 3 warnings

bash scripts/backend-python.sh -m pytest
# PASS: 1102 passed, 3 warnings

git diff --check
git diff --cached --check
# PASS; index empty
```

From `frontend`:

```bash
npm test -- --run src/pages/RecallPage.test.tsx src/pages/ReadingPage.integration.test.tsx
# PASS: 18 tests, 2 files

npm test
# PASS: 144 tests, 11 files

npm run lint
# PASS, no errors/warnings

npm run build
# PASS, TypeScript + Vite

node scripts/check-reading-browser.mjs
# PASS: four-format full reading; old map/workbench/source navigation;
# Browser AND Desktop routing branch: recall, exact raw answer, unknown,
# reference reveal, saved self-check, append revision, readonly history,
# distinct frozen-reference review Attempt and explicit skip.
```

Tests use temporary databases, synthetic documents/profiles and loopback services.
No real user database or real AI API was used. Backend tests explicitly forbid
model creation/text scoring on the new path. Integration server clears all known
AI Key variables and desktop config startup. Chromium uses installed software,
no browser download. Existing strict-port handling does not stop a user's server.

Backend coverage includes four-format grounding, no-source refusal, pre-submit
allowlists, exact raw payload, C01 synthetic negation/synonym/exact-match
abstention, skip/empty validation, four-level self-check append history,
retry/conflict/concurrency, rollback, stale revision admission, retained frozen
reference after source loss/reprocess, read-only DB byte comparisons, explicit
review association/state/idempotency and independent attempts, legacy upgrade
with E2 review history, and evidence-ledger exclusion. Frontend covers actual
contracts plus no-task/submission/self-check failure and incomplete history.

Initial test collection, migration quoting and UI lint/type failures were fixed
in production/test implementation; the final results above are reruns, not
changed expectations concealing failures. Three backend warnings concern the
existing FastAPI on_event and Starlette/httpx deprecations.

Rust/Tauri build: NOT_APPLICABLE to changed native code/config (none changed).
Native Tauri startup/package and Windows E2E: NOT_RUN. Desktop coverage above is
shared React routing, not a native window/IPC/package certification.

## Original workspace preservation

Read-only status inspection confirmed the reserved original workspace initially
and finally had 24 modified tracked files + one untracked file. Before/after
binary tracked diffs were compared byte-for-byte; the untracked file's SHA-256
was unchanged. No staging, pull, reset, cleanup or content edit occurred there.
Task index remains empty; HEAD remains the original 3B base.

## Changed file manifest (27)

Backend:

- `backend/app/api/recall.py` (new)
- `backend/app/api/router.py`
- `backend/app/services/answer_service.py`
- `backend/app/services/question_delivery.py`
- `backend/app/services/recall_service.py` (new)
- `backend/app/storage/database.py`
- `backend/app/storage/history.py`
- `backend/app/storage/repositories.py`
- `backend/app/storage/schema.sql`
- `backend/tests/reading_server.py`
- `backend/tests/test_no_key_recall.py` (new)

Frontend:

- `frontend/scripts/check-reading-browser.mjs`
- `frontend/src/components/study/LearningRecordView.tsx` (new)
- `frontend/src/lib/api.ts`
- `frontend/src/lib/api-types.ts`
- `frontend/src/lib/self-assessment.ts` (new)
- `frontend/src/pages/LearningHistoryPage.tsx` (new)
- `frontend/src/pages/ReadingPage.integration.test.tsx`
- `frontend/src/pages/ReadingPage.tsx`
- `frontend/src/pages/RecallPage.test.tsx` (new)
- `frontend/src/pages/RecallPage.tsx` (new)
- `frontend/src/pages/StudyWorkbenchPage.tsx`
- `frontend/src/routes/index.tsx`

Documentation:

- `docs/ACTIVE_DEVELOPMENT_ROADMAP.md`
- `docs/CURRENT_PRODUCT_SCOPE.md`
- `docs/NO_KEY_RECALL_CONTRACT.md` (new)
- `docs/PHASE_3C_REVIEW_REPORT.md` (new)

## Limitations / NOT_RUN

- Generic self-retelling, one task per unit; no domain understanding, complex
  question generation or semantic correctness evaluation. No automatic scheduling.
- Old template/keyword training compatibility remains; users should enter the
  clearly labeled new source-bound path for this contract.
- PDF/PPTX keep page/slide scope and reader extraction limitations, not exact
  character grounding. Missing source data is not reconstructed.
- Unsaved draft/transport retry identity is not recovered after a tab/crash;
  persisted history remains accessible. No cross-tab session synchronization.
- History is document-local and loads all saved attempts; no independent history
  center, search, pagination UI, analytics or large-library optimization.
- Manual unknown reviews stay awaiting_validation even after self-check: subjective
  completion is not system validation. Each explicit review has its own task.
- Synthetic regression assets do not fulfill missing real B01/B02/B03/C01 accident
  assets. Real-document human acceptance remains NOT_RUN.
- Real-provider fixed 12 AI tasks, native package acceptance, Windows E2E and
  release gate remain NOT_RUN. No Slice 3D or subsequent phase was started.

## Independent reviewer focus

1. Grounding: new prompt never imports generated LU facts; full reference really
   comes from admitted revision and is frozen before any answer; PAGE_SCOPE honest.
2. Delivery: all new and ordinary learner endpoints keep reference/criterion hidden
   until submission; historical exposure is not claimed closed-book independence.
3. Semantics: unknown and skip never run the old scorer/create false weaknesses;
   no self-check produces supporting/counter evidence or mastery/validated claims.
4. Persistence: exact raw text, timestamps, Snapshot/Revision identity; four-level
   self-check append-only and retry behavior; atomic submission/review rollback.
5. Upgrade: nullable weakness migration preserves legacy review validation rows
   and FK integrity; no accidental feeding of manual tasks to old E2 joins.
6. History: read-only connections, no startup repair/lazy writes/current substitution;
   old data limitations, stable ordering and retained revisions visible.
7. Shared UI: reader entry, no-Key/unknown/skip/failure states, self-check revisions,
   independent review Attempt, submitted-review reopening; native Windows remains
   outside this evidence.

Stop at independent review; no Git closeout authorization is implied by PASS.
