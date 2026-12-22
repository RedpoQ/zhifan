# TEST GATE

This file is the canonical validation contract. It defines required checks and
escalation rules. `scripts/verify.sh` executes them. CI prepares a clean toolchain
and calls the same script.

Validation has two tiers:

- **Tier 1** selects checks from the actual change surface for daily work and
  pull requests.
- **Tier 2** runs the complete application and desktop gate. It runs on the
  nightly schedule, on a release tag, for an explicit release check, and for a
  change whose surface the planner cannot bound. A pull request and a merge to
  `main` run Tier 1 against their own change surface.

Never report an unexecuted check as `PASS`.

## Tier 1: changed-surface validation

From the task worktree, inspect and then run the plan:

```bash
bash scripts/verify.sh changed --base main --dry-run
bash scripts/verify.sh changed --base main
```

Replace `main` with the intended base revision. CI uses the pull request base
SHA. Local selection includes tracked changes and untracked files. A missing or
invalid base, an unknown path, or an impact that cannot be bounded safely selects
the full Tier 2 plan.

The dry run prints the selected scopes and test paths without executing them.
Use it before a long run and include it in delivery evidence when selection is in
question.

`--integrate` escalates a change to CI execution to the widest plan the planner
can name: documentation checks, the full backend suite, and the full frontend
suite. The Go host stage is not part of that escalation, and the last paragraph
of this section states when it runs. CI uses this option on the
proposed merge for pull requests and on the actual push to `main`. For a push,
use the previous `main` revision as the base:

```bash
bash scripts/verify.sh changed --integrate --base <previous-main-sha> --dry-run
```

CI execution includes `TEST_GATE.md`, GitHub workflows, the backend setup
composite action, `scripts/ci/`, `scripts/verify.sh`, the planner, the
backend and frontend wrappers, and `scripts/check_verify_skill.py`. The list is
the whole rule. The two scripts the planning job also runs
(`scripts/pr-preflight.sh`, `scripts/check_migration_numbers.py`) stay targeted
to their own regression test: a change to them can only fail the plan job
visibly, not alter what the other jobs run.
A missing or unusable comparison, including an empty diff in integration mode,
also selects Tier 2, and that case does include the Go host stage.

The escalated plan sets the Go host stage from the changed paths alone, not from
the escalation: anything under `desktop/`, plus `frontend/package.json`,
`frontend/package-lock.json`, `frontend/vite.config.ts`,
`frontend/vitest.config.ts`, `frontend/tsconfig.json`,
`frontend/tsconfig.app.json`, `frontend/tsconfig.node.json`, and
`frontend/index.html`. A gate edit that touches none of them reports
`run_desktop=false`, so the `desktop` job is `skipping`. That job answers a
question only a host-surface change can ask: it runs `go vet ./...`,
`go test ./...` and the Windows cross-build (about 30 s warm on the CI host),
while the full frontend stage already runs the same `npm run build`. A missing or
unusable comparison is the exception above, and the nightly and tag runs set the
flag themselves, so Tier 2 still contains the host stage there.

### Selection rules

| Changed surface | Required validation |
| --- | --- |
| Documentation, governance, or non-verification skills only | Documentation checks. No product suite. |
| CI workflow, backend setup composite action, verifier (`scripts/verify*.sh`), planner, backend and frontend wrappers, `scripts/verification-evidence.py`, runner infrastructure (`scripts/ci/`; `scripts/ci/coach/` also runs `tests/test_coach_judge.py`; `scripts/ci/offline-teaching-eval.py` also runs `tests/test_offline_teaching_eval_ci.py`; `scripts/ci/visualization-l3-eval.py` also runs `tests/test_visualization_l3_eval.py`; `scripts/ci/learning-ui-l3-eval.py` also runs `tests/test_learning_ui_l3_eval.py`), `TEST_GATE.md`, or a verification skill | Documentation checks, `tests/test_verification_plan.py`, and `tests/test_verify_script.py`, with architecture gates once. See `--integrate` above for changes to CI execution. |
| Controlled live-model evaluation entry (`scripts/ci/live-model-teaching-eval.py`) | Documentation checks, `tests/test_verification_plan.py`, `tests/test_verify_script.py`, and `tests/test_live_model_teaching_eval.py`, with architecture gates once. |
| Controlled L3 visualization evaluation entry (`scripts/ci/visualization-l3-eval.py`) | Documentation checks, `tests/test_verification_plan.py`, `tests/test_verify_script.py`, and `tests/test_visualization_l3_eval.py`, with architecture gates once. |
| Controlled L3 Learning UI evaluation entry (`scripts/ci/learning-ui-l3-eval.py`) | Documentation checks, `tests/test_verification_plan.py`, `tests/test_verify_script.py`, and `tests/test_learning_ui_l3_eval.py`, with architecture gates once. |
| Browser driver (`.claude/skills/verify/scripts/`) or `scripts/verify-backend-flow.sh` | Also run `tests/test_browser_journey_contract.py`. It uses Node and jq to exercise the driver and result checks without launching a browser. Run the actual two-chapter journey separately with `VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh`. |
| Verification-map checker (`scripts/check_verify_skill.py`) | Documentation checks and `tests/test_verify_skill_check.py`, with architecture gates once. |
| Feature Map driver (`scripts/drive.py`, `scripts/drive`) | Documentation checks, `tests/test_drive_feature_entries.py`, and `tests/test_drive_preview_and_errors.py`, with architecture gates once. |
| Documentation gate (`scripts/check_docs_links.py`) | Documentation checks and `tests/test_docs_links_check.py`, with architecture gates once. The tests cover the two citation checks (untracked paths, pinned dependency versions) and the retired-host check on a synthetic repository; the link, path and section checks stay covered by the gate itself. |
| Drift checker (`scripts/check_doc_drift.py`) | Documentation checks and `tests/test_doc_drift_check.py`, with architecture gates once. The tests prove a clean fixture passes, the seeded `/coach/now` drift and each enumerated drift class fail, and a stale baseline entry fails. |
| Python comment policy (`scripts/check_new_python_comments.py`) | Documentation checks and `tests/test_new_python_comments_check.py`, with architecture gates once. |
| G11 baseline tightening (`scripts/tighten_g11_baseline.py`) | Documentation checks and `tests/test_architecture_gate_file_size.py`, with architecture gates once. |
| Commit hook (`.githooks/pre-commit`) | Documentation checks, `tests/test_new_python_comments_check.py`, and `tests/test_pre_commit_hook.py`, with architecture gates once. |
| Desktop journey driver (`scripts/verify-desktop-cua.py`) | Documentation checks, `tests/test_verification_plan.py`, `tests/test_verify_script.py`, and `tests/test_verify_desktop_cua_script.py`, with architecture gates once. Those tests cover the driver's card-identity and today-queue verdicts only; the ten-step journey still runs on Windows against the portable package, per [`DESKTOP_VERIFICATION.md`](DESKTOP_VERIFICATION.md). |
| Worktree scripts (`scripts/worktree-*.sh`) | Documentation checks, `tests/test_worktree_audit.py`, and the planner and verifier regression tests, with architecture gates once. |
| Dev-loop helpers (`scripts/task-brief.sh`, `scripts/pr-body.sh`, or `scripts/agent-handoff.sh`) | Documentation checks and `tests/test_dev_loop_scripts.py`, with architecture gates once. |
| Startup benchmark scripts (`scripts/perf/`) | Validation-tooling checks plus an isolated run of the changed script. Use Windows for the native startup benchmark and a production frontend bundle for the Chromium HTTP proxy. See [benchmark instructions](../scripts/perf/README.md). A backend startup change is measured the same way it is delivered: `import app.main` and uvicorn `/health` ready on one isolated data root, five runs each, both medians reported. |
| Localized backend code | Ruff on `backend/app`, matching pytest files, and the architecture gates collected once. |
| Backend test only | That pytest file plus the architecture gate files, collected once. |
| Architecture gate file or baseline | Full backend suite once. The full collection already contains the gates. |
| Shared backend boundary | Full backend suite once. |
| Localized frontend code or test | Matching Vitest files plus lint and build. |
| Frontend subprocess integration test or reading-flow boundary | Subprocess integration suite. Overlapping frontend behavior escalates to the full frontend gate. |
| Shared frontend boundary | Full frontend gate. |
| Frontend and backend | Both selected backend and frontend checks. |
| Go host (`desktop/`, or the dependency and config files its build reads) | `go vet ./...`, `go test ./...`, and the Windows cross-build (`GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build`), run through `scripts/verify.sh desktop`. |
| A desktop script or page-probe module a backend test reads (`desktop/scripts/*.ps1`, `desktop/scripts/page-probe-criteria.js`) | The Go host stage above, plus `tests/test_verify_windows_page_probe.py`. That test executes the DOM → state-word criteria with `node`; the host build never reads them, so without the pin a script-only change proves nothing about the probe split (#751). |
| Release metadata or packaging scripts | Full Tier 2 gate, plus platform acceptance where applicable. |
| Build or runtime script that is not validation tooling (`scripts/package_windows_portable.ps1`, `scripts/portable_python_runtime.py`, `scripts/dev.ps1`, `scripts/stop_zhifan_dev.ps1`) | Full Tier 2 gate. Anything under `desktop/`, including `desktop/scripts/`, selects the Go host stage; the scripts two rows up also carry their own backend test. |
| Unknown, release-wide, or unbounded change | Full Tier 2 gate. |

The verification skills are the two verification maps
(`.claude/skills/verify/`, `.claude/skills/verify-zhifan-desktop/`), each with its
`.agents/skills/` pointer, plus `zhifan-change-verification` and its pointer,
which state the verification procedure. Every other skill under
`.claude/skills/` and `.agents/skills/` carries instructions only, so a change
there stays documentation.

### Backend targeting

Both backend scopes run `scripts/check_ruff_baseline.py` through
`scripts/backend-python.sh` before pytest. Ruff compares each file/rule count
with `backend/ruff_baseline.json`; any increase fails, while a shrink passes
and is reported. The baseline also fingerprints the complete `[tool.ruff]`
configuration, including per-file ignores and exclusions, so a config change
cannot silently hide diagnostics.

Refresh after fixing debt with the shrink-only command:

`bash scripts/backend-python.sh <repo-root>/scripts/check_ruff_baseline.py --refresh-baseline`

After reviewing an intentional config change, use
`--refresh-baseline --accept-config-change`. Both commands refuse to record
counts above the committed baseline. Ruff comes from the backend `dev` extra
used by local worktrees and CI.

The frontend baseline at `frontend/eslint_baseline.json` tracks per-file/rule
errors, the `eslint.config.js` fingerprint, and inline ESLint disable/enable
directives. Config or suppression changes fail until explicitly reviewed and
refreshed with `cd frontend && npm run lint:accept-config-change`; the command
still rejects any count increase.

The planner selects a test when its filename or source mentions the changed
module. It uses the module name without common suffixes such as `_service`,
`_repository`, or `_api`. No match means full backend validation.

Full backend validation is mandatory for these shared boundaries:

- `backend/app/storage/**`, `backend/app/core/**`, `backend/app/main.py`;
- `backend/app/api/router.py`, `backend/app/models/schemas.py`;
- `backend/app/services/agent/**` and shared learning-state services;
- `backend/app/ipc_worker.py`;
- shared test fixtures, `conftest.py`, architecture gates, and their baseline;
- `backend/pyproject.toml` or `backend/.python-version`.

Markdown under `backend/app/` or `backend/tests/fixtures/` is application content,
not documentation: the shipped agent prompts and the frozen source fixtures are
classified as backend code, so editing one runs the backend gate. A `README.md`
under those two trees stays documentation. A path the validation-tooling table
names is classified by that table first, so `scripts/perf/README.md` runs the
tooling regression tests.

A change to more than eight backend modules, or a selection broader than 40 test
files, also uses the full backend suite.

### Frontend targeting

The planner selects companion tests and tests that mention the changed module.
It also extracts changed `data-testid`, `aria-label`, non-standard `role`
literals and exported declaration names from added/removed lines of the diff,
and adds every frontend test that contains one of those identifiers. No match
means the full frontend gate.

Full frontend validation is mandatory for shared clients, routes, styles, base UI
components, test setup, Vite/Vitest/TypeScript configuration, dependency metadata,
and `.node-version`. A change to more than eight frontend modules, or a selection
broader than 30 test files, also uses the full frontend gate.

### Explicit targets

Use an explicit mode when the affected test is already known:

```bash
bash scripts/verify.sh backend --test tests/test_health.py
bash scripts/verify.sh frontend --test src/lib/api-errors.test.ts
bash scripts/verify.sh cross \
  --backend-test tests/test_health.py \
  --frontend-test src/lib/api-errors.test.ts
```

Explicit backend targets still include the architecture gates. Passing a
gate file as a target does not execute it twice. Explicit frontend targets still
run lint and build.

The desktop transport has its own nine-step journey drive (real worker process,
NDJSON frames, isolated data root, worker restart); its steps, exit codes and
negative control live in [`.claude/skills/verify/features/ipc-journey.md`](../.claude/skills/verify/features/ipc-journey.md).

## Tier 2: full validation

Run the complete gate with:

```bash
bash scripts/verify.sh full
```

`full` contains all of these checks:

1. New-Python-comment policy (`scripts/check_new_python_comments.py`) against
   `--base`, run once before any backend, frontend, or desktop stage. A new comment
   on an added line in `backend/app/**/*.py` fails the run; the fix is a name, a
   type, a test, or a docstring. Tests and `scripts/` are out of scope after the
   2026-12-16 ablation (`docs/DECISIONS.md`).
2. Documentation whitespace, links, cited paths, section references, and the
   verification map's cited paths and driver coverage.
3. Ruff debt ratchet over `backend/app` (`scripts/check_ruff_baseline.py`) and a
   fixed mypy subset, then the full backend pytest suite under pytest-xdist: `-n BACKEND_JOBS --dist
   loadfile`, default `BACKEND_JOBS=8` (CI injects 4 per job), `BACKEND_JOBS=1`
   restores the serial command, with the 25 slowest tests reported. `backend_lint`
   in `scripts/verify.sh` owns the mypy file list; a mypy finding there is a gate
   failure, not a warning.
4. Frontend lint and build.
5. Full frontend unit suite, excluding `*.integration.test.tsx`.
6. Frontend subprocess integration suite with real uvicorn and PDF worker.
7. Go host: `go vet ./...`, `go test ./...`, and the Windows cross-build of
   `desktop/`.

### Host-wide heavy verification concurrency

One 16 GB machine runs the local worktrees and all four self-hosted CI runners,
so the limit that keeps it stable is host-wide, not per process. `verify.sh`
takes a slot before any heavy stage, from a pool chosen by consumer under
`$HOME/.cache/zf/heavy-slots/<consumer>`:

- **local** (a worktree a human is watching): **one** verification slot and
  **one** desktop slot, acquired in that order so the two pools cannot deadlock;
  a slot is released when the process exits.
- **ci** (`GITHUB_ACTIONS` set): **two** verification slots and **two** desktop
  slots. CI fails fast instead of queuing: the wait budget is 900 s against the
  local 2400 s, so a runner is freed for a rerun rather than hanging until
  GitHub cancels the job.

The split exists because one shared 2 + 1 pool starved CI: a local full run held
a slot while four runners queued, and #547's backend and #549's desktop job both
died with `waited 2400s for a verify slot` without a code defect. 1 local +
2 CI is three concurrent suites, which is what this host carries safely.

A `verify.sh` started from inside a `verify.sh` stage —
`backend/tests/test_verify_script.py` does exactly this — reuses the pools its
enclosing run already holds instead of asking for a second reservation, which on
the one-slot local pool would wait out the budget behind its own parent. It
still acquires any pool the parent did not take.
- a run that takes a slot writes `<pool>-<n>.owner` beside the lock file, holding
  `pid`, `pool`, `index`, `count`, `kind`, `mode`, `root`, `consumer` and
  `started`, and deletes it when the process exits. A queued run prints
  `waiting <n>s for a <pool> slot ...` every `ZF_HEAVY_SLOT_PROGRESS` seconds
  (default 10), naming each holder, because a silent queue and a hung test look
  identical from outside.
- `bash scripts/verify.sh --slot-status` prints, read-only, every slot of both
  pools as `free` or `HELD` with the holder's record, and reports a record whose
  pid is gone as stale instead of trusting it. The record is a hint: `flock`
  stays the authority, so a missing or stale record never makes a held slot look
  free, and a stale record is overwritten by the next run that takes that slot.
- the acquisition order is a runtime assertion rather than a comment: booking a
  pool twice in one process, or booking `desktop` before `verify`, stops the run
  with `BLOCKED` and the order it has to follow.
- do not wrap `verify.sh` in an outer `timeout`. A queued run is waiting, not
  failing, and a budget shorter than the slot wait turns a queue into a killed
  run with no result: the 900 s kills in one diagnosis session were all queueing
  runs, not slow tests. A run that has to queue says so before it waits —
  `queued: no free <pool> slot ... waiting up to <n>s, held by ...` — and names
  the command that shows the holder. Bound the wait with
  `ZF_HEAVY_SLOT_WAIT=<seconds>` instead: it ends in an explicit `BLOCKED` naming
  the pool and the budget, so the outcome is a recorded timeout rather than a
  missing result.
- heavy stages run in their own `systemd-run --user --scope` with
  `MemoryHigh=8G` and `MemoryMax=12G`, so an oversized test is throttled and
  killed inside the scope instead of being charged against the agents that
  share the `hc-hold` cgroup.

Per-run parallelism is a cap, not a target: `VITEST_MAX_WORKERS=8` defaults
locally. Measured on this host, capping the per-run worker count further did not
lower the peak: `BACKEND_JOBS=4` with four Vitest workers took 481 s at 14.8 GB
against 232 s at 14.8 GB for 8 / 8. The variable that moves the peak is how many
paths run at once, which is what the slots bound.

A local run also skips a full stage that CI already passed for the same tree,
recorded under `$HOME/.cache/zf/verify-shared`. CI is the merge gate and never
takes that skip. The key is the tree object, the stage, the machine
architecture, and the tracked pins that stage actually consumes: backend stages
use `backend/.python-version`, frontend stages use `.node-version`, the desktop
stage uses `desktop/go.mod` (its `go` directive pins the toolchain and its `tool`
block pins `go tool mygo`), and documentation checks consume no pin at all. It is never a worktree path. Three
things are deliberately outside it:

- **worker counts.** CI runs `BACKEND_JOBS=4` and `VITEST_MAX_WORKERS=4`, a local
  run defaults to 8 and 8. Keying on them made every CI pass for the same tree
  unmatchable, so the skip never happened (#604).
- **the other stage's toolchain.** Requiring `frontend/node_modules` from a
  backend stage meant the CI backend job, which runs no `npm ci`, recorded no
  receipt at all: the cache held 42 `frontend_full` and 4 `desktop_checks` receipts
  and zero backend ones (#604).
- **install artifacts** (`pyvenv.cfg`, the installed node build). They differ per
  environment even when the pins agree. `scripts/backend-python.sh` refuses a
  Python that is not exactly the pin, so for backend stages the pin is the
  toolchain; `scripts/frontend-node.sh` only requires the same major version and
  not older than `.node-version`, so a frontend receipt spans the node builds
  that rule allows.

Worker counts and the installed versions are written into the receipt body and
printed with the reuse line, so a reader can tell what CI actually ran. Use a
fresh run after a local environment change the pins cannot observe.

`scripts/verify.sh` (`SHARED_STAGES`) and `scripts/verification-evidence.py`
(`STAGE_TOOLCHAINS`) both list the shareable stages, and
`backend/tests/test_verification_evidence.py` fails when the two lists disagree:
a stage missing from the Python side silently records nothing, which is how the
backend receipt went missing in the first place. Receipts written by an earlier
key are unreachable under this one and may be deleted from
`$HOME/.cache/zf/verify-shared`; nothing reads them again.

On a local rerun, `bash scripts/verify.sh --reuse-local full` keeps the full
plan and reuses matching docs, full backend, and full frontend passes from the
same clean worktree. `verify.sh` records each stage’s exit code and worktree
and toolchain fingerprint alongside its log. A different tree, an unreadable
receipt, or a later matching failure causes the check to run again. The new log
links each reused stage to its original log. Targeted modes, the host stage, and CI run
their selected checks. Use a fresh run after a local environment change that
the toolchain fingerprint cannot observe.

The component modes are available when only one Tier 2 component is needed:

```bash
bash scripts/verify.sh backend --full
bash scripts/verify.sh frontend --full
bash scripts/verify.sh frontend --integration
bash scripts/verify.sh desktop
```

The Go host stage cross-compiles the Windows binary from whatever host has the
pinned Go, so it needs no Windows toolchain. A cross-build does not replace
Windows desktop acceptance.

Tier 2 does not drive the desktop window. Proving a real desktop user path is an
operator action outside both tiers, because it starts the release binary in a
window and takes minutes: see [DESKTOP_VERIFICATION](DESKTOP_VERIFICATION.md) and
[`.claude/skills/verify-zhifan-desktop/SKILL.md`](../.claude/skills/verify-zhifan-desktop/SKILL.md).
Pull requests and `main` keep their selected checks; do not add the desktop
scenarios to the pull-request plan.

## Pre-commit lint gate

`.githooks/pre-commit` stops two classes of mistake at commit time instead of at
`verify.sh`, after the work is already committed:

- the new-comment policy of the `full` list above, run as
  `scripts/check_new_python_comments.py --staged` so it judges the staged index;
  exit code 1 names each offending line, exit code 2 also blocks and means the
  check itself could not run;
- new import-order (I001) violations added to a file that was clean at `HEAD`.

`scripts/worktree-install.sh` runs `git config core.hooksPath .githooks` for the
whole clone, so every worktree created through `scripts/worktree-new.sh` has both
checks active. A plain clone enables it once:

```bash
git config core.hooksPath .githooks
```

The I001 check is a ratchet, not a wall: a file that already carries I001 debt can still be
committed while carrying the same debt, so pre-existing violations never block
unrelated work. New files are held to zero. The hook compares the staged blob
for the proposed commit with the blob at `HEAD`; unstaged working-tree edits do not affect the result.

`F401` is deliberately not enforced here. This repository re-exports symbols
through facade modules — `app/storage/repositories.py` forwards
`list_current_learning_units` to six callers — so a mechanical unused-import
fix deletes live API and fails the import path. Handle F401 per file, and make a
kept re-export explicit with `name as name`.

Use `SKIP_LINT=1 git commit ...` only for an emergency commit that a follow-up
commit repairs.

## CI contract

`.github/workflows/architecture-gate.yml` runs documentation checks in `plan`
and starts backend, frontend, and desktop jobs as selected.

- Pull requests check base ancestry and [migration number collisions](ARCHITECTURE_CONTRACT.md#61-迁移编号),
  then run `verify.sh changed --integrate` against the PR base SHA on GitHub's
  proposed merge commit.
- Each push to `main` runs the same selection against the push's `before` SHA.
  Each push keeps its own run so a later push cannot skip earlier changes.
- Nightly CI runs the complete Tier 2 gate on `main` at 19:17 UTC. Pushes of
  `v*` tags also run Tier 2. Run `verify.sh full` for pre-release validation.
- CI creates `backend/.venv` and runs `npm ci` for the selected jobs. Self-hosted
  runners use their local package caches. The desktop job installs the pinned Go
  toolchain (`actions/setup-go` reading `desktop/go.mod`) and then calls the same
  `scripts/verify.sh desktop` a developer runs.
- Full backend runs collect the architecture gates once as part of pytest.

The workflow defines jobs, not branch-protection requirements. Required checks
remain a GitHub repository setting.

`.github/workflows/live-model-teaching-eval.yml` is the controlled real-model
teaching-evaluation workflow (#1031). It runs only on manual dispatch or a
schedule; the default PR does not trigger real-model calls. Manual dispatch
defaults to a zero-call dry-run plan unless the real model is explicitly enabled
with `max_calls`, `budget_usd`, provider profile, model, fixed sample set, pinned
run HEAD and an authorization statement. The scheduled path always writes the
dry-run `NOT RUN` report. Reports record provider/model version and response
model, sample set and content hash, run HEAD, input hashes, calls, tokens,
latency, blind scoring with isolated sealed mapping, budget information and
missing/undetermined/actual denominators. Over-limit, unauthorized, incomplete or
invalid-output runs fail closed as `NOT RUN` without automatic retries, and live
results are report-only artifacts that do not block ordinary CI. The regression
test is `backend/tests/test_live_model_teaching_eval.py`:
`bash scripts/verify.sh backend --test tests/test_live_model_teaching_eval.py`.

`.github/workflows/offline-teaching-eval.yml` adds a zero-cost teaching-evaluation
job for relevant pull requests: changes under `backend/evals/`, the harness owners
under `backend/app/services/agent/`, the offline evaluation CI entry or its
regression test, the evaluation docs, or the workflow itself. It runs the same
local #1025/#1028/#1029 modules through `scripts/ci/offline-teaching-eval.py`
and uploads `report.json` and `report.md` as the
`offline-teaching-eval-report` artifact. The report carries per-case IDs,
denominators, failure types, and separate L1/L2/L3/L4 evidence states: synthetic
fixed-reply replay is marked `notModelOutput`, L3 real-model quality stays
`NOT RUN`, and L4 human learning outcomes stay `NOT RUN`. The job makes no model,
Provider, network, or formal-database calls, and it does not change the
`architecture-gate` plan or job selection (`scripts/verify.sh changed` remains
the Tier 1/2 gate).

## Environment and worktree isolation

- **Backend interpreter:** use `backend/.venv` with the exact version in
  `backend/.python-version`. Linux commands go through
  `scripts/backend-python.sh`. The wrapper runs from the active worktree and
  refuses an `app` import from another checkout.
- **Dependencies:** `scripts/worktree-new.sh` installs a separate
  `backend/.venv` and `frontend/node_modules` in each new worktree. The installer
  reads the shared uv and npm caches and writes to private temporary cache
  copies. Legacy worktrees still using dependency symlinks can run existing
  checks. Detach those symlinks before installing local dependencies.
- **Backend data:** the autouse pytest fixture redirects the default data root to
  a unique directory under the active worktree's `.logs/`. Subprocesses inherit
  `ZHIFAN_IPC_DATA_DIR`. The real `data/` fingerprint must remain unchanged.
- **Backend temporary files:** pytest uses a unique temporary root for each
  session. Successful sessions remove their temporary files; one failed session
  is retained for diagnosis.
- **Standalone integration servers:** temporary data directories live under the
  active worktree's `.logs/test-data/`, not the system temporary directory.
- **Ports:** frontend integration tests bind an ephemeral loopback port. Ports
  8010, 5173, and 3199 remain reserved for manual acceptance, one instance at a
  time.
- **Logs:** verifier output goes to `.logs/verify/` in the active worktree. Do not
  write validation logs or temporary output to another checkout.
- **Missing tools:** local validation reports `BLOCKED`. It does not download or
  install dependencies.

### Node version

`.node-version` pins the frontend toolchain. `frontend/src/test/setup.ts` installs an
in-memory `localStorage` fallback when Node 25 or newer shadows the jsdom
implementation.

### Async query budget

`frontend/src/test/setup.ts` sets Testing Library's `asyncUtilTimeout` to 3000 ms
for the whole suite. The library default is 1000 ms of wall clock. The full unit
suite runs as four Vitest workers on a 16-core runner that also runs the backend
and desktop jobs, so one `findBy*` or `waitFor` can wait on a React update while its
worker has no CPU and fail on scheduling rather than on behaviour (#328).

The budget is a wait limit, not an assertion. Every query still has to reach its
condition before the test passes, so the suite detects the same defects it
detected before; no assertion was removed, skipped, or weakened, and no `waitFor`
became a fixed sleep. Keep the value in that one place: do not pass a per-test
`{ timeout }` and do not change it per file. Treat it as test infrastructure,
and change it only with load evidence.

## Validation evidence

Report exact commands and observed status: `PASS`, `FAIL`, `BLOCKED`, or
`NOT RUN`. For changed-surface validation, include the dry-run selection, test
counts, elapsed time, and any full-scope escalation. Historical results are not
current evidence.

The per-control UI sweep is optional evidence beside Tier 1 and Tier 2, not part
of either plan. Entry point, report format, and pass criteria are in
[the sweep feature map](../.claude/skills/verify/features/ui-sweep.md).
