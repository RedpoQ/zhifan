# Cloud alpha readiness work — 2026-10-23

Baseline: `a827a59ad5f7c6e7d03cbe402d4bb71793d42606`.
Scope: A02 / #71, A03 / #72, A05 / #73 and A07 / #74 from
[the ordered plan](https://github.com/RedpoQ/zhifan-learning/issues/84).
This is an unmerged implementation candidate, not release acceptance.

## Changes

| Task | Candidate work | Remaining acceptance |
| --- | --- | --- |
| A02 | Add four-format regressions with an existing self-check and manual review before reprocessing. Compare persisted history tables, reopen the schema, and verify historical reads remain read-only. Existing migration and legacy-history tests remain applicable. | Execute the complete backend suite and the candidate's applicable upgrade/history checks. The new test is not an old-version migration simulation. |
| A03 | Resolve requested files and SPA index inside the frontend root, reject escaping symlinks and Windows path syntax on all platforms, and refuse an external assets directory. Add filesystem and ASGI URL regressions. | Execute ASGI regressions, the complete backend suite and real HTTP checks with a built frontend; verify Windows path behavior. No exploit was reproduced in this session. |
| A05 | Copy uploads in bounded chunks and stop after the configured limit plus one detection byte. Run the synchronous upload route in FastAPI's worker pool so file copying and parsing no longer run directly on the event loop. Add size, partial-read cleanup and concurrent-health regressions. | Run the backend suite, representative slow-file measurements and concurrent-format checks, including parser thread behavior. Validate failure/exit behavior on the candidate. |
| A07 | Correct the AI entry copy to describe retrieving saved tasks before generating new ones. Preserve existing generated/reused result messages and submission identities. Add failure→retry→reuse and concurrent-persistence regressions; adjust existing UI assertions to the new entry labels. | Run backend and frontend gates and integration checks. No real Provider or semantic quality acceptance was run. |

## Important limits

- A05 limits the application copy from `UploadFile`; multipart parsing may have
  already spooled the request. This is not a total network/request-body quota.
- FastAPI's shared worker pool is bounded, but this is not a persistent job queue,
  per-format concurrency controller, cancellation protocol or a guarantee about
  every parser's CPU/GIL behavior. Slow-file and concurrent-format measurements
  remain required before merge.
- Import retries do not gain a new document-deduplication protocol in this patch.
  Existing successful imports remain separate documents. Failed-upload cleanup
  and retries require the applicable tests.
- Concurrent AI generation can make two Provider calls before one persisted task
  set wins. The existing transaction prevents duplicate saved task sets; this
  does not promise deduplicated Provider billing or a new generation job service.
- Reopening the current database schema does not substitute for old-version
  migration or Windows acceptance. Existing raw answers, self-checks and frozen
  generation identity are not intentionally rewritten.

## Executed checks

The canonical `backend/.venv` was created using the available Python **3.12.14**,
matching `backend/.python-version`. Tests did not fall back to system Python.

| Check | Result |
| --- | --- |
| `bash scripts/backend-python.sh -m unittest tests.test_static_paths -v` | **PASS**, 7 filesystem-boundary tests; Linux only, not ASGI or real HTTP |
| `bash scripts/backend-python.sh -m compileall -q app tests` | **PASS**, Python syntax only |
| `git diff --check` and `git diff --cached --check` | **PASS** for the candidate changes |
| Canonical backend dependency setup | **BLOCKED**: package installation could not reach the configured proxy; build dependency resolution failed |
| `bash scripts/backend-python.sh -m pytest` | **BLOCKED**: `pytest` is not installed in the canonical environment |
| `npm ci --offline` with a task-local cache | **BLOCKED**: required package archive was not cached (`ENOTCACHED`) |
| Frontend tests, lint and build | **BLOCKED**, dependency setup incomplete |
| Real HTTP static-path checks, slow-file measurement and browser integration | **NOT RUN**, application environment incomplete |
| Windows native checks, real Provider calls and release gate | **NOT RUN**, outside this cloud candidate's execution evidence |

The 7 passing tests and syntax checks are **not** the complete gate required by
[TEST_GATE](TEST_GATE.md). Keep the implementation PR in Draft and related Issues
open until the missing applicable checks pass. No merge or release was performed.

## Documentation review

[PR #70](https://github.com/RedpoQ/zhifan-learning/pull/70), head
`112e68b664fc2408bc5d8da1cdfe7e182b9482df`, was reviewed against its five-document
scope, the main source facts and the separate candidate in PR #69. No new blocking
documentation finding was identified; this is the author's review, not an
independent approval. Its diff whitespace checks pass. The complete task
assessment in #84 remains a set of recommendations, not silently adopted release
requirements. PR #70 is still unmerged.
