# Phase 3 / Slice 3D implementation report

Candidate on `feat/phase3d-ai-tasks`, exact base/HEAD
`63bd8280d97955679c7e926a7a46520e09e96401` (remote main verified at task start).
No commit, push, PR, merge or release. **READY_FOR_INDEPENDENT_REVIEW** describes
this engineering candidate only. Initial independent review returned PASS_WITH_FIXES;
the P2 fix below is complete and awaits brief re-review.

## Independent review P2 fix

Review result supplied by the user: P0=0, P1=0, P2=1, P3=1,
VERDICT=PASS_WITH_FIXES. The accepted P3 historical limitation is unchanged.

Only `_existing()` changes executable behavior: catch invalid JSON/type errors,
require a top-level object and a `generation` object, and reuse only an exact
`grounded_ai_learning_v1` path. Malformed/unrecognized snapshots are ignored;
no historical Question, Attempt or Snapshot is repaired or rewritten.

The parameterized regression
`test_malformed_historical_snapshot_is_ignored_without_rewriting_history`
uses ten isolated storage cases: `[]`, `null`, string, number, invalid JSON,
and generation=null/array/string/number/boolean. Each test calls the actual AI
API with server exception propagation disabled and requires HTTP 200 generation,
not erroneous historical reuse. It compares every existing Question and Attempt
field, then checks legal AI reuse alongside the malformed record without a model
request or any database byte changes. Existing full-suite snapshot/history
invariants remain covered. No frontend, schema, migration or P3 behavior changes.

Compared with the reviewed candidate, this round changes only
`backend/app/services/ai_learning_service.py`,
`backend/tests/test_ai_learning_tasks.py`, and this implementation report.
The prior review package is retained separately; the refreshed package records
both the previous diff identity and the new full candidate identity. Focused and
full backend suites, frontend tests/lint/build, and both browser integration
harnesses were rerun for the final candidate.

## Result and reused implementation

The shared React reading/workbench entries offer AI learning tasks separately
from basic recall. An explicit request reads the selected LearningUnit's reliable
original content, calls the configured provider/model, admits up to three strict
open-task candidates, saves provenance and freezes reference feedback. Submit raw
text or explicitly skip, reveal the saved model reference/explanation and actual
sources, append four-level self-assessment, reopen history and voluntarily
reattempt the same instrument. Browser and Desktop share the existing route.

Reuse the existing LLM client, opaque JSON parsing, strict candidate validator and
learner text contract; reuse the existing Question/Snapshot/Attempt/Observation /
self-check/history/ReviewTask model. No schema or Rust/Tauri changes. Settings
configuration is read directly for new AI requests; the pre-existing environment
adapter is the fallback only when no saved configuration exists.

`grounded_ai_learning_v1` marks new tasks only. All submissions of these new
instruments bypass legacy keyword scoring, including the ordinary answer API.
System result is unknown, no scorer ran, and self-report/skip cannot create a
WeaknessItem or competence claim. Old instruments, generation identity and scores
are preserved; the legacy workbench generator/scorer is not globally replaced.

The source and generation boundaries are specified in
[AI_LEARNING_TASK_CONTRACT.md](../AI_LEARNING_TASK_CONTRACT.md). No silent rule
fallback, guessed citations, repaired answers or historical rescoring.

## Validation and requirement evidence

All commands use the final executable candidate, isolated synthetic inputs and
controlled models. Python is **3.12.14**, in repository-local `backend/.venv`,
created and dependencies installed according to backend/README. `pip check`
passed. Frontend setup used the existing lockfile with `npm ci --ignore-scripts`;
no manifest/lockfile changes or global runtime changes.

| Gate | Exact repository-relative command | Result |
| --- | --- | --- |
| Backend focused | `bash scripts/backend-python.sh -m pytest tests/test_ai_learning_tasks.py tests/test_no_key_recall.py tests/test_llm_client.py -q` | PASS, 157 tests |
| Backend full | `bash scripts/backend-python.sh -m pytest` | PASS, 1157 tests, 3 existing dependency/lifespan deprecation warnings |
| Frontend | `cd frontend && npm test` | PASS, 154 tests in 11 files |
| Lint | `cd frontend && npm run lint` | PASS |
| Build | `cd frontend && npm run build` | PASS |
| AI integration | `cd frontend && node scripts/check-ai-learning-browser.mjs` | PASS, real FastAPI/React/Chromium flows for MD/DOCX/PDF/PPTX and Desktop route branch |
| Basic reading/recall integration | `cd frontend && node scripts/check-reading-browser.mjs` | PASS, four-format reader and Browser/Desktop basic recall flows |
| Diff whitespace | `git diff --check` and `git diff --cached --check` | PASS; no staged files |
| Rust / native Tauri build | Not applicable to changed surface | No Rust, IPC, launcher, configuration or packaging edits |

Initial sandbox TestClient/Vitest runs stalled or local binding was refused;
validated runs used approved execution outside the sandbox and isolated temporary
data. The two stuck backend test processes were positively identified and stopped.
Initial new Mock fixture errors (unique PDF/PPTX excerpt selection and dataclass
conversion) were corrected, with affected focused and full checks rerun. No
assertion was removed to hide a behavior failure.

| Requirement | Authoritative evidence |
| --- | --- |
| Valid AI tasks, selected-unit original context, four formats | `test_four_format_real_api_learning_history_review`; browser harness, actual persisted tasks and raw responses |
| Illegal JSON / missing fields / field types / fake identity / incorrect locator / contradictory legacy reference / placeholders / all rejected | Parameterized `test_bad_candidates_never_persist_or_fallback`; no Question/database change on failure |
| Cross-unit citation refusal, no sibling context | `test_sibling_chunk_is_rejected_and_never_in_context` |
| Original sidecar / DB discrepancies | `test_unreliable_material_fails_before_model_call`; zero model requests |
| Disabled/missing credentials and saved settings precedence | Settings/no-key tests, existing LLM client/config suites; no remote requests |
| Request errors, timeout, invalid model response, safe diagnostics | Provider failure tests and shared transport tests |
| Concurrency revision gate | `test_revision_changed_during_call_rejects_save`; no saved task |
| Partial rejection, no silent fallback | Candidate and partial-admission tests; actual saved batch contains accepted model text only |
| Answer hidden, exact raw input, unknown/skip | Both public answer paths tested; UI tests and real Chromium DOM/API assertions |
| Four self-check levels, immutable history, repeat review after reprocess | Four-format API test checks frozen Snapshot bytes, all subjective revisions, read-only DB bytes, independent repeat Attempt and excluded competence contribution |
| Provider changes preserve historical identity | Existing task reuse without client creation; stored provenance equality; UI legacy/reopen checks |
| Browser/Desktop common routes, no-key regression | Real HTTP/browser AI check, basic integration and existing full suites |

## Review identity and limits

The review package contains every modified/new source file in `full.diff`, a
complete `files.txt`, SHA-256 `manifest.json`, exact branch/base/diff identity and
machine-readable outcome in `REPORT.md`, plus current validation logs. It includes
untracked files without staging them. Its final hashes identify the reviewable
candidate; this report does not embed its own diff hash and create a circular hash.
Original dirty main's 24 tracked modifications and one untracked file are checked
against their initial content hashes/status/HEAD. No real learning database is read.

Real Provider smoke **NOT_RUN**; Phase 4 real-model 12-task human acceptance
**NOT_RUN**; Windows/native Tauri E2E **NOT_RUN**. No paid API call was made.
Model structure/citation existence does not prove semantic reference correctness.
PDF/PPTX retain page-scope/extraction limits. Large contexts are not silently
truncated; provider limits may cause an explicit failure. Only open tasks are
admitted; no general grading, scheduler, framework, parser replacement or new phase.
