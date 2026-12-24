# Startup performance benchmarks

## Windows desktop

Run PowerShell 7 on Windows. Use a local copy of the script and the portable ZIP. Get the full source commit SHA from the build record for that ZIP. `VERSION.json` contains the application version. The script hashes the ZIP and records both identifiers.

```powershell
pwsh -NoProfile -File .\scripts\perf\bench-startup.ps1 `
  -PackageZip .\zhifan-windows-x64-portable.zip -SourceGitSha <build-commit-sha> `
  -WorkDirectory .\.logs\perf -Dataset empty -Runs 5
```

Close existing Zhifan windows before running the benchmark. Each session extracts the ZIP into a new directory and sets a separate profile, WebView2 data directory, and database path for the launched process. Each sample gets a new database or a copy of the fixture. The script leaves the session directory and diagnostics available for inspection. Use an explicitly prepared fixture directory, outside the installed package and the normal Zhifan data directory. Provide it with `-FixtureDirectory` and give the data shape a stable `-Dataset` name.

| Dataset | Fixture |
| --- | --- |
| `empty` | Fresh database created on every run |
| `representative` | Approved isolated copy or synthetic equivalent, with a recorded data profile |
| `units-50`, `units-100`, `units-500` | 50, 100, or 500 visible learning units in one document |
| `docs-12` | Multiple documents, with document and visible unit counts recorded |

Record the source and revision of each fixture alongside results. For release projection comparisons, also record the answer and review history present in each fixture. Use the same fixture contents and device for both sides of the comparison.

The `startup.tsv` file lives inside the printed session path. `window_visible_ms` measures `process.start` to the successful `setup.window.shown` event. `backend_ready_ms` measures the interval between `backend.autostart.begin` and successful `backend.autostart.finished`. `process_to_ready_ms` starts at `process.start`. All three use the application's diagnostics timestamps. `settled_ms` measures `process.start` to `frontend.settled`, the event the startup gate records once the first batch of read requests has been rendered; `settled_ok` and `settled_requests` carry that event's result flag and batch size. `backend_to_settled_ms` is the wait after the backend was already usable, and `window_to_settled_ms` measures `setup.window.shown` to `frontend.settled` — the end-to-end span from a window on screen to first-batch data drawn. `frontend.workspace_visible` is not sampled: it is a lower bound on the same moment and cannot stand in for settled. Each session also writes `startup-summary.tsv` next to `startup.tsv`, with the sample count, median, minimum and maximum for every segment. Keep `Mode=warm` for continuous runs. Use `-Mode cold -Runs 1` only when documenting an actual cold-start procedure, and record the procedure and whether staging or hashing warmed the file cache. The script does not control the OS cache. Compare medians and ranges across repeated runs. A missing, incomplete, or ambiguous trace fails the run, and so does a trace that reaches backend readiness but never records `frontend.settled` — the wait is bounded by `-TimeoutSeconds`.

## Recall history list

`bench-recall-history.py` measures `GET /api/documents/{document_id}/history` on a
synthetic dataset. It builds the dataset through the real HTTP API (upload,
recall creation, answer submission, self-check, review start) on a private data
root under `--workdir`, then reports per size: SQL statements per list read
(total and `SELECT` only), response bytes of the service result and the HTTP
body, and repeated warm timings for both. Run it from the backend root through
the repository wrapper:

```text
bash scripts/backend-python.sh ../scripts/perf/bench-recall-history.py \
  --workdir ../.logs/perf/recall-history --sizes 10,100,500 --repeats 15 \
  --output ../.logs/perf/recall-history/result.json
```

The seed is fixed: one markdown document per size, seven learning units, one
self-check on every second Attempt, and a review task with a follow-up Attempt
for every tenth. Record the git head and tree printed in `environment` with the
result; timings are comparable only on the same device and dataset.

To compare two implementations, seed once and measure both against that same
database. `--measure-only` reuses the dataset recorded in
`<workdir>/dataset.json`, and `--dump-lists` writes each size's full list
response so the two runs can be diffed byte for byte:

```text
bash scripts/backend-python.sh ../scripts/perf/bench-recall-history.py \
  --workdir ../.logs/perf/recall-history --measure-only --output ../.logs/perf/a.json \
  --dump-lists ../.logs/perf/lists-a
diff -r ../.logs/perf/lists-a ../.logs/perf/lists-b
```

These numbers describe the backend read path in-process. They exclude network
transport and do not measure browser rendering.

## Chromium HTTP proxy

Serve the production build and an isolated HTTP backend on loopback. Use Node.js 24 and a dedicated Chromium or Edge instance with `--remote-debugging-port` and a fresh `--user-data-dir`. The script opens and closes its own tab. Use a served URL that returns the provided `dist/index.html` and keep the browser profile policy identical when comparing builds.

```text
node scripts/perf/bench-frontend.mjs --url http://127.0.0.1:18072/ --port 19272 --dist frontend/dist --source-git-sha <build-commit-sha> --backend-kind uvicorn --dataset empty --runs 5 --output .logs/perf/chromium.json
```

The JSON records first contentful paint, the shell's first DOM appearance, HTTP API request counts, last response completion, and long tasks. Capture ends after a 500 ms observed period without API activity. Keep the backend kind and data fixture in the comparison. These measurements describe the browser over HTTP. Windows desktop input readiness, WebView2 rendering, desktop IPC timing, and cold-start tracing require separate evidence.

## Desktop first visible body

`desktop-first-body/bench.py` records the desktop first-visible-body baseline
on a visible Linux MyGo window with an isolated temporary HOME, data root and
automation socket. It builds the unmodified release host and runs the real
Python IPC worker behind a transparent observation proxy; a scripted DSH
runtime replay emits the fixed mixed heading/table/formula/code sample from
`desktop-first-body/sample.md`. No paid model, gateway, credential or user data
is touched. Port `18827` is the reserved loopback endpoint for the keyless
provider row and must be free.

```bash
python3 scripts/perf/desktop-first-body/bench.py \
  --pairs 3 \
  --output .logs/perf/desktop-first-body/<run-id>
```

The evidence (`result.json`, `summary.txt`, `actions.jsonl`, per-stage traces,
worker boundary frame timings, post-close diagnostics and screenshots) stays
under `--output`. After #833 the expected first visible character is the
rendered Markdown heading text (`sample.renderedFirstChar`), while the raw
sample character remains `sample.firstChar`; the second rAF is a page proxy,
not OS compositor present, and screenshots are captured after frame two with
their real timestamps. Stage cleanup removes only processes marked for that
isolated stage and asserts none remain. Definitions, clock-domain rules, what
the sample covers, cold/warm meaning and unmeasurable links live in
[`desktop-first-body/README.md`](desktop-first-body/README.md). The L1 observer
check is `backend/tests/test_desktop_first_body_observer.py`, runnable with
`bash scripts/backend-python.sh -m pytest tests/test_desktop_first_body_observer.py -q`.

The joint #835 measurement extends that baseline in the same directory:
`desktop-first-body/joint_bench.py` replays the #827 sample plus the #834
`MATH_MIXED_SAMPLE` in one visible window on reserved port `18835`, aligns page,
worker-proxy and DSH replay rows to one request, and reports first-body wait,
poll call duration, poll wait interval, event-to-paint stages, scroll
displacement, formula re-typesetting and an incremental paint sequence. It
reuses the #827 isolated stage, controlled replay and cleanup helpers and keeps
raw per-run arrays plus evidence burst screenshots. L1 checks:
`bash scripts/backend-python.sh -m pytest tests/test_desktop_joint_measurement.py -q`.
Definitions and boundaries are in `desktop-first-body/README.md`.

## Learning paths (#1225)

`learning-paths/bench.py` is the repeatable entry for the three learning path
baselines: 开始学习, 生成本节讲解 and 巩固测试. Each run builds its own data root
under `--workdir`, refuses a non-empty data root, installs a synchronous
`httpx.HTTPTransport` network guard, and never reads the checked-out `data/`
root or a configured provider. The guard covers only that client transport; it
is not an all-protocol outbound sandbox. Use one command per
path (or `--path all`) from the repository root; replace `<run-id>` with a fresh
directory name for each run:

```bash
RUN=.logs/perf/learning-paths/<run-id>
for PATH_NAME in start-learning generate-explainer consolidation-test; do
  bash scripts/backend-python.sh "$PWD/scripts/perf/learning-paths/bench.py" \
    --path "$PATH_NAME" --runs 5 --workdir "$PWD/$RUN/$PATH_NAME" \
    --output "$PWD/$RUN/$PATH_NAME-result.json"
done
```

Each result is validated by `scripts/perf/learning-paths/schema.json`; the consumer test is
`bash scripts/backend-python.sh -m pytest tests/test_learning_path_perf_baseline.py -q`.
Every scenario records `runs`, `excludedSamples`, `p50Ms`, `p95Ms`, `minMs`,
`maxMs`, `rangeMs`, `errors`, `cacheState`, `modelCalls`, `retries` and
`machineLoad` at each stage: `total`, `pageRequestOrchestration` (client
sequencing/payload overhead excluding HTTP and JSON encode/decode),
`serialization` (client request/response JSON plus server request parse and JSON
response render), `modelCall`, `retry` (calls after the first attempt),
`persistence` (writable-connection SQL and commit time; cache reads and reuses
may write zero rows while still paying transaction overhead) and `httpRoundTrip`.
`p50Ms` is the median; `p95Ms` is nearest-rank.

These stages are non-mutually-exclusive observations, not an additive
breakdown: `modelCall`, `retry`, `persistence` and `serialization` occur inside
`httpRoundTrip`, and `pageRequestOrchestration` is residual client time after
subtracting HTTP and serialize/decode, so the stage durations must not be summed
to obtain `total`.

A failed run is recorded with its partial evidence in `samples`, marked
`excludedFromStatistics: true`, and excluded from every percentile block;
`stageMetrics` cover only valid runs and carry `excludedSamples`/`errors`. Any
failed run makes the scenario `FAILED` with `performanceClaim: false`; when all
runs fail, `stageMetrics` is omitted rather than reporting an empty or partial
statistic, and the CLI exits non-zero after writing the result. The test-only
`--simulate-failure SCENARIO:RUN:STEP[:before|validate]` option injects a
failure to verify this accounting (`before` fails before a step, `validate`
fails response validation after a model call or other completed response);
normal measurement runs must not pass it. An injected scenario outside the
selected `--path`, or a step number the target run does not have, fails with a
non-zero exit instead of being silently ignored.

`machineLoad.load1/load5/load15` and `memAvailableKiB/memTotalKiB` are `null`
when the platform cannot provide them (`availability` is `available`, `partial`
or `unavailable`); unknown values are never reported as `0`.

Scenarios are kept apart so a failure, a cache hit or a fake model is never
reported as product speed:

- `no_model_miss` expects `503 MODEL_NOT_CONFIGURED` with zero model calls and
  zero writes; it is `EXPECTED_UNAVAILABLE` and makes no performance claim.
- `cache_hit` measures cache read/replay only, with a cache row seeded outside
the timed window and no model calls; it is `CACHE_HIT_MEASURED`, not generation
speed.
- `isolated_fake_model_*` uses a deterministic fake at the existing
  `model_access.require_client` / `study_thread_coaching.require_client` seams to
  cover the full backend request path, model-call and retry accounting and
  persistence; it excludes provider network/model latency and is
  `ISOLATED_MEASURED`, not real provider performance.
- `real_provider` is `NOT RUN` / `BLOCKED`: paid provider calls are forbidden by
  the task, no provider is configured, and the synchronous `httpx` transport
  used by the current model client is guarded.

Guard scope limitation: the network hook does not intercept other protocols
such as `asyncio`, `urllib` or raw sockets. Not calling a paid provider here
also relies on the unconfigured provider and isolated data root; do not cite
this benchmark as proof of a general outbound network sandbox. Results are
in-process TestClient/ASGI measurements and exclude real provider network or
generation latency, browser rendering and desktop IPC.

## Study thread entry (#1226)

`study-thread-bootstrap/bench.sh` counts what the browser asks for when a user
opens one study thread, before any view switch. It runs an isolated backend,
builds one fixture through the public API (upload, organize units, open a
thread), then drives Chromium with the Playwright already installed in
`frontend/node_modules` and counts every `/api/` request through CDP
`Network.requestWillBeSent` / `Network.loadingFinished`. Both sides run
interleaved, each with its own build, because the API origin is baked in at
build time and the release CSP (`default-src 'self'`) blocks a cross-port
`fetch`; `serve.mjs` serves the page and proxies `/api/*` and `/health` to the
backend on the same origin so the measured page keeps the shipped policy.

```text
bash scripts/perf/study-thread-bootstrap/bench.sh \
  --workdir /path/to/worktree --base-ref <sha> --pairs 5
```

Measurement, fixed in `result.json` under `measurement`: the entry URL is
`/threads/{id}`, no view is switched, requests are every `/api/` call the page
sent, bytes are `encodedDataLength` plus request `postData`, and `visibleMs` is
`performance.now()` at the first frame where `h1[data-thread-revision]` exists.
Static assets and the dev HMR channel are not counted. Every run also records
`apiMs` (the page's total time inside `/api/` reads) and per-request
`durationMs`, so a request-count win that costs latency is visible in the same
report.

Reads are reported in two scopes. `entry` is every read the entry bootstrap now
answers (thread bundle and its subreads, unit reading, unit release, objective,
explainer cache, the bounded thread list, the workspace layout snapshot, the
thread transcript and its card refs, and the coach learning-context preview).
`shell` is everything else the page still asks for on its own — currently the
Agent capability and desktop config status pair, which #1227 owns. The driver
never hides a request: anything it cannot attribute stays in `shell`.

Everything a run writes stays under `<workdir>/.logs/perf/study-thread-bootstrap/`.

`clickToUsableMs` in that report keeps its #1226 meaning: the press on
「开始学习」 to `h1[data-thread-revision]` first existing in the DOM. It is a
title-DOM proxy, not the time until a learner can read a valid body; the
learning-continuity entry below measures that separately and does not replace
these counts.

## Learning continuity calibration (#1241)

`learning-continuity/bench.sh` calibrates the real 「资料 → 开始学习 → 原文对照」
journey on isolated uvicorn (empty provider set, isolated data root) and real
Chromium with reduced motion, against a synthetic fixture the script writes
itself. It does not replace the #1226 request/title-proxy numbers above.

```bash
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/bench.sh --runs 5 --out .logs/lc-1241/run-1

bash .logs/taskpack/isolated.sh bash scripts/frontend-node.sh node --test \
  ../scripts/perf/learning-continuity/observe.test.mjs \
  ../scripts/perf/learning-continuity/timeline.test.mjs \
  ../scripts/perf/learning-continuity/replay.test.mjs \
  ../scripts/perf/learning-continuity/probe.test.mjs
```

What one run records, all on the page's own `performance.now()` clock and
starting from a trusted press rather than driver waiting (a deliberate
pre-press delay is kept apart as `driverIdleMs`):

| Mark | Meaning |
| --- | --- |
| `marks.startStudy.feedbackMs` | 开始学习 press to the control showing the press landed |
| `marks.startStudy.titleMs` / `containerMs` | press to thread title / workbench container present |
| `marks.startStudy.actionEffectiveMs` | press to the unit's thread route existing |
| `marks.openSource.feedbackMs` | 原文对照 press to the source panel appearing |
| `marks.openSource.bodyVisibleMs` | 原文对照 press to valid body text readable |
| `activationToSatisfiedMs` | 开始学习 press to valid body text readable |
| `account.task` / `account.workbench` | interval unions of task waits (each from its trusted press to the target being met) and time with no usable learning action; satisfied time and driver latency between presses are excluded |

Valid body text means the 原文对照 panel is open, a `reading-source-text` block
reproduces the fixture paragraph this run uploaded, the reading body is
`loaded` (not a skeleton), its rect is fully inside the viewport on both axes,
and `document.elementFromPoint` hits it. DOM presence, a heading, a container,
a summary, a skeleton, an empty state or a finished transfer is not readable
body text; no length threshold or copy blacklist is used. A usable workbench
means at least one meaningful learning action is executable — a title, a
container or a clickable tab strip is not one. Capabilities this page/view
cannot look at are reported as `not_applicable`/`unobserved` or `unknown` and
listed as the measurement boundary, never as blocked or available.

`outcome.kind` separates `SATISFIED`, `UNOBSERVED`, `FAILED`, `CANCELLED` and
`TIMEOUT`; `summariseReports` refuses a `performanceClaim` when any run did not
settle. The entry applies exactly one write from the app, the 开始学习
`POST /api/study-threads/open-unit`; any other write or off-origin request is
recorded and fails the run. No model call is made.

Evidence stays under `--out`: `run-N/snapshot.json` (every probe frame and
activation), `run-N/report.json`, `run-N/meta.json`, `identity.json` (the
thread read back from the API is bound to the fixture unit), `summary.json`,
build/backend logs. Definitions, the shared re-export surface for LC-02–05 and
the boundary (Linux Chromium + isolated no-model path only) are in
[`learning-continuity/README.md`](learning-continuity/README.md).

In those reports `clickToUsableMs` keeps its `#1226` meaning: a title-DOM proxy only.

## Learning continuity: start, reopen and resume (#1242)

`learning-continuity/bench-start.sh` measures the three start-learning classes
(first creation on a fresh unit with no pre-built thread, reopening an existing
thread, resuming saved work from the 学习记录 list) and two proactive journeys
(the learner's own 原文对照 press, from a direct entry and from the 资料页 press;
and a real typed note edit confirmed by the API read-back). Each run records the
actual `open-unit` receipt (`applied`/201 created, `reused`/200, `already_applied`/200
replayed), the thread read-back (id, revision, frozen `sourceRef.contentRevisionId`),
the unit's thread list (no duplicate archive), all network requests with bytes and
failures, and the split before/after the learner's own press. Cold and warm
samples (fresh context vs second entry in the same context) are summarised apart.

```bash
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/bench-start.sh --out .logs/lc-1242/run-1

bash .logs/taskpack/isolated.sh bash scripts/perf/learning-continuity/run-tests.sh
```

A satisfied run is never claimed when a receipt, thread/source version, write
accounting, note read-back or restored state check fails; `summary.json` refuses
`performanceClaim` on any missing or failed sample. Definitions, scenario table
and the measurement boundary are in
[`learning-continuity/README.md`](learning-continuity/README.md).
## Learning continuity state switching (#1245)

`learning-continuity/switch-bench.sh` records the workbench state-switching and
restore baseline across a real thread round trip: 原文对照 paragraph and scroll,
坑点笔记 draft/selection/focus, the 巩固测验 surface, and a second learning
thread. The no-Provider baseline records what did not restore instead of failing
on it; it fails only on a broken driver, an unexpected app write, a model call or
an off-origin request. Two constructs are shaped by the driver and labelled in
the report: one held `entry-extras` background read (controlled late arrival)
and one public-API note revision change while away (controlled content
revision). No provider is configured and `provider_calls` / `answer_attempts`
are read back as zero from the isolated database.

```bash
flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
  bash .logs/taskpack/isolated.sh \
  bash scripts/perf/learning-continuity/switch-bench.sh --runs 2 --out .logs/lc-1245/switch-1

bash .logs/taskpack/isolated.sh bash scripts/perf/learning-continuity/run-tests.sh
```

Definitions, the per-dimension restore criteria, denominators, event causes and
the measurement boundary are in
[`learning-continuity/README.md`](learning-continuity/README.md).
