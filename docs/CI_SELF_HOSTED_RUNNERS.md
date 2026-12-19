# CI self-hosted runners

Status: **ACTIVE.** All jobs in `architecture-gate` target the repository's
local WSL runner pool. GitHub Actions schedules jobs and records their results.
The `zhifan-ci-fast` label identifies the local pool. The VPS setup and
measurements below document the earlier deployment.

Host addresses and access live outside this repository, in the private ops
runbook. This page records the design, the measured behaviour and the recovery
paths.

## Why

`architecture-gate` bills per job, rounded up to the minute, on private
repositories. November 2026 through the 27th: **894 billable minutes** across 92
runs — `backend` 525, `frontend` 203, `tauri` 104, `docs` 45, `plan` 17. The last
three days alone (25th–27th) were 666 of those minutes, so the burn rate is
climbing as parallel work increases.

This was the starting point for shifting CI off the hosted pool. The earlier
backend, docs, and plan routing accounted for 587 of those 894 minutes (66%).

## Hosts

The local WSL pool has four repository-scoped runners. Each has a separate
installation and work directory. The older VPS runner uses different labels.

| Role | Size (measured) | Services | Runner |
| --- | --- | --- | --- |
| `vps-03` | 2 vCPU (Xeon Platinum), 1613 MiB RAM, 40 GB disk, Ubuntu 24.04.2, `ecs.e-c1m1.large` | none beyond sshd | `vps-03-01`, labels `zhifan-ci-light`, `zhifan-ci-standard` |
| `vps-01` | 1 vCPU, 961 MiB RAM, 1 GiB swap, 19 GB disk | x-ui proxy, cloudflared, cf-probe, fail2ban | none — proxy host |
| `vps-02` | 1 vCPU, 961 MiB RAM, 1 GiB swap, 19 GB disk | x-ui proxy, cloudflared, cf-probe | none — proxy host |

`vps-01` and `vps-02` both terminate a public `443` proxy listener. A runner
executes repository code on the same kernel and can read everything its user can
read, including proxy configuration and peer credentials. They stay out of the
CI pool. Their measured 961 MiB is also below what a `frontend` job peaked at
(767 MiB before the browser tests), so running one there would contend with the
proxy service.

Provisioning applied to `vps-03` and not obvious from the installer alone:

- **2 GiB swap file** (`/swapfile`, in `/etc/fstab`). The host shipped with no
  swap; without it a peak would invoke the kernel OOM killer and could take sshd
  with it. Measured swap use during the heaviest job: **0 KiB**, so this is a
  safety net, not part of normal operation.
- **Domestic package mirrors.** The host reaches `files.pythonhosted.org` at
  **13.8 KB/s** (a 15.7 MB wheel took 16 m 26 s) and `objects.githubusercontent.com`
  at **17.5 KB/s**. `/etc/pip.conf` points at the Tsinghua PyPI mirror (5.2 MB/s
  measured), and the runner's Node install carries `registry=https://registry.npmmirror.com`.
  npm honours the mirror because `replace-registry-host` defaults to rewriting
  `registry.npmjs.org` URLs.
- **Tool cache seeded from a fast link.** `actions/setup-python` and
  `actions/setup-node` would otherwise download from the same 17 KB/s CDN.
  `_work/_tool/Python/3.12.14/x64` and `_work/_tool/node/24.21.0/x64` are
  pre-populated with the exact versions from `backend/.python-version` and
  `.node-version`, each with the `<arch>.complete` marker that
  `@actions/tool-cache` `find()` requires.
- **`/opt/hostedtoolcache` symlink.** The `actions/python-versions` interpreter is
  built with `RUNPATH=/opt/hostedtoolcache/Python/<version>/<arch>/lib`. On a host
  whose tool cache lives elsewhere the RPATH does not resolve and the binary
  silently loads the *system* `libpython3.12` — a mixed 3.12.3/3.12.14 install.
  The symlink points the baked-in path at the real cache.
- **Runner installed from a local tarball** with `--disable-update`. A
  self-update would need the same 17 KB/s CDN. Updates are manual: fetch the
  tarball and its published sha256 on a fast link, upload, re-run the installer
  with `--tarball` and `--force`.

## Source transport: SSH, not HTTPS

`actions/checkout` clones over HTTPS by default. From this runner pool that path
does not work, so every job's first step was a coin flip against a five-minute
timeout.

Measured on the runner host (WSL, `dev`), 2026-12-01:

| Path | Command | Result |
| --- | --- | --- |
| HTTPS | `git ls-remote https://github.com/RedpoQ/zhifan-learning main`, 6 attempts | **0/6 succeeded**; each was killed at the 25 s timeout |
| SSH | `git ls-remote --heads origin main` (`origin` is `git@github.com:`), 10 attempts | **10/10 succeeded** |
| HTTPS rewritten to SSH | `git -c url."git@github.com:".insteadOf="https://github.com/" clone --depth 1 https://github.com/RedpoQ/zhifan-learning` | **succeeded in 6.7 s** |

The observed CI symptom matches. In run `46694331672` (`main@aaed7324`, the merge
of #306) the `frontend` job's checkout retried three times, each ending in
`GnuTLS recv error (-110): The TLS connection was non-properly terminated`, and
failed after **5 m 06 s**. The same run's `backend` and `tauri` checkouts
succeeded in tens of seconds, so the failures are not bandwidth contention
between jobs. Because `plan` gates the other three jobs, one such failure skips
the whole run.

Every job therefore runs one inline step before `actions/checkout`:

```yaml
- name: Route github.com over SSH
  run: |
    authenticated="$(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -T git@github.com 2>&1 || true)"
    case "$authenticated" in
      *"successfully authenticated"*) ;;
      *) echo "::error::..."; exit 1 ;;
    esac
    git config --global url."git@github.com:".insteadOf "https://github.com/"
```

Three properties matter:

- It is a step, not a local composite action. A job cannot use
  `./.github/actions/*` before the repository exists in its workspace, so the
  first checkout has to be configured by inline shell.
- It verifies the SSH path first and fails with the real reason. Without it, a
  missing runner key would resurface as a generic TLS timeout.
- The rewrite is in the job's `git config --global`, so the later `git diff` and
  `git fetch` steps in `plan` also take the working path.

**Revert**: delete the four `Route github.com over SSH` steps. Nothing else
depends on the rewrite, and no workflow logic changes.

**When to remove it for good**: when HTTPS from the runner host succeeds
repeatedly (`git ls-remote https://github.com/...` ten times in a row). Re-measure
rather than assuming the link recovered.

## Routing

Each role variable accepts a JSON array of runner labels. All roles default to
`["self-hosted","zhifan-ci-fast"]` when their variable is unset.

| Variable | Jobs |
| --- | --- |
| `ZHIFAN_CI_RUNNER_LIGHT` | `plan` |
| `ZHIFAN_CI_RUNNER_BACKEND` | `backend` |
| `ZHIFAN_CI_RUNNER_FRONTEND` | `frontend` |
| `ZHIFAN_CI_RUNNER_TAURI` | `tauri` |

Documentation checks run inside the `plan` job. They take under a second and the
job already has a checkout and an interpreter, so a separate job bought a runner
slot and a queue wait for no extra coverage.

## Coach Podman smoke job

`coach-smoke` is a manual (`workflow_dispatch`) job on `main` that checks the
scoring contract in `backend/tests/test_coach_judge.py` and a real browser smoke
that creates and reopens a study thread without a model. A live Judge call runs
only when the dispatch input `live_judge` is explicitly enabled. The container image is defined by
`scripts/ci/coach/Containerfile`; `scripts/ci/coach/browser.sh` archives `HEAD`,
builds the image with `podman build --layers`, and runs an ephemeral container
with `--network none --cap-drop=all --security-opt=no-new-privileges --cpus=2
--memory=3g --shm-size=512m`. No host `node_modules`, `backend/.venv` or
repository data is mounted into the container; the archived source is copied
inside the container and `ZHIFAN_LLM_ENABLED=0` keeps the model runtime absent.

Runner requirements and behaviour:

- Rootless Podman with `crun`, `newuidmap`/`newgidmap`, and `/etc/subuid` plus
  `/etc/subgid` entries for the runner account. They are already provisioned
  for `ghrunner` on this host.
- A cgroup v2 kernel with `/sys/fs/cgroup/cgroup.controllers` present. The job
  creates `$RUNNER_TEMP/xdg-runtime` and exports `XDG_RUNTIME_DIR`, so the runner
  service does not need an interactive login session or lingering user manager.
  Without a user systemd session Podman falls back to its cgroupfs manager; CPU
  and memory limits still apply.
- The first run pulls the two pinned base images into the runner account's
  rootless container storage and builds the Playwright layer. Later runs reuse
  the cached image layers; the container runs with `--rm` and the temporary
  checkout is removed by the script trap.
- Runner labels default to `["self-hosted", "zhifan-ci-fast"]` and can be
  overridden with the `ZHIFAN_CI_RUNNER_BACKEND` repository variable, matching
  the backend job in `architecture-gate.yml`.

The evaluation corpus in `backend/tests/evals/coach_cases.json` contains 32
cases (22 dev, 10 holdout). Its materials are inline synthetic excerpts in
`context.material.units`, so expanding the corpus never imports user documents
or touches the database. The Judge prompt gives 1.0 / 0.5 / 0.0 anchors for each
rubric item, and its observation reports weighted `teachingQuality` alongside
the raw rubric scores.

Real-model scoring is opt-in per run: the workflow's `live_judge` input defaults
to `false`, and only when set to `true` does it run `scripts/ci/coach/judge.py`
with `--live` and repository secret `MAGPIE_JUDGE_KEY` for model
`auto/deepseek-v4.1-flash` (the recorded real call served
`group/auto-deepseek-v4-1-flash`). Checked in 2026-12-19 with a short-lived
budget-limited key and removed after the call. Use a budget-limited Magpie
gateway key (restrict models, tokens and cost with `magpie gateway-key`) and
never commit the key. The gateway is reached at `127.0.0.1:3425` on the same
host; the same call can be run manually:

```bash
MAGPIE_JUDGE_KEY=... backend/.venv/bin/python scripts/ci/coach/judge.py \
  --case dev-06-consecutive-wrong-answers \
  --live --model auto/deepseek-v4.1-flash --reply '<synthetic coach reply>'
```

## Package caches stay on the host

`~/.npm` and `~/.cache/pip` live on the runner host and are shared across
branches. The workflow does not route them through the Actions cache service.
Measured on 2026-12-01, so the decision rests on numbers rather than preference:

- The Actions cache entry for `~/.npm` compressed to **994 MB**. Restoring it in
  run `46659545476` never completed (`Failed to restore: The operation cannot be
  completed in timeout`), and the same run's post step uploaded **1 187 MB**.
- `npm ci` in that job installed 266 packages in **13 s** from the host cache, so
  the transfer contributed nothing to the install.
- `actions/setup-node` step time over the last 30 runs: `frontend` median **70 s**
  (n=17, max 606 s), `tauri` median **78 s** (n=10, max 90 s). Node itself was
  already found in `_work/_tool`, so that time was the cache transfer.
- `actions/setup-python` with `cache: pip` restored **72 MB** on every job that
  used the composite action.

With both cache settings gone, `setup-node` and `setup-python` only locate the
pre-seeded tool cache, and `npm ci` / `pip install` read the host caches directly.
A cold host still downloads once from the configured mirrors; that is the same
path the tool cache seeding already uses.

Before adding a runner to `zhifan-ci-fast`, provision Cargo, Rust, `pkg-config`,
`patchelf`, and the Linux development packages `libwebkit2gtk-4.1-dev`,
`libayatana-appindicator3-dev`, and `librsvg2-dev` on the host. The Tauri job
checks these prerequisites and runs `bash scripts/verify.sh tauri`. Host
provisioning stays outside the workflow.

## Measured behaviour on `vps-03`

Same commit (`db63774d`), same commands as CI (`scripts/verify.sh`), measured with
`scripts/ci/bench-job.sh`. Results in `.logs/bench/results.csv` on that host.

| Job shape | Cold | Warm | Peak RSS | Swap used |
| --- | --- | --- | --- | --- |
| `docs` | < 1 s | < 1 s | 16 MiB | 0 |
| `python-deps` (venv + `pip install -e ./backend[dev]`) | 29 s | 8 s | 207 MiB | 0 |
| `backend` targeted (1 test + 4 architecture gates) | 14 s | — | 95 MiB | 0 |
| `backend --full` | **16 m 53 s** | — | **331 MiB** | 0 |
| `frontend-deps` (`npm ci`) | 21 s | 14 s | 301 MiB | 0 |
| `frontend --full` | 12 m 25 s | 12 m 24 s | 767 MiB | 0 |

GitHub-hosted reference for the same commit: `backend` 10 m 8 s, `frontend` 4 m 42 s,
total run about 10 minutes wall clock.

Two conclusions that shaped the routing:

1. **Memory is not the constraint.** The heaviest backend shape peaks at 331 MiB
   and never touches swap. `frontend` peaks at 767 MiB, which fits the host but
   not the 961 MiB proxy hosts.
2. **Disk I/O is the constraint.** `vmstat` shows 15–20% iowait with 0% steal;
   the instance class has a shared, IOPS-limited disk. The backend suite is
   single-threaded and I/O bound, so 2 vCPU with a slow disk lands at roughly
   **1.7× the hosted wall time**.

In the VPS trial, `ReadingPage.integration.test.tsx` passed on GitHub-hosted
at this commit and failed three cases on `vps-03` in two runs:

```
navigates from the real learning map to body and back to the real workbench
enters basic recall directly from a unit without a reading prerequisite
opens real persisted question evidence from the workbench and returns to the same unit
  Unable to find role="link"  name "阅读完整正文"
  Unable to find role="button" name "开始主动回忆"
  Unable to find role="button" name "跳过本题"
```

The suite starts a real backend (`scripts/backend-python.sh tests/reading_server.py`)
and nine of twelve cases pass, so the server is reachable; the failing three are
the ones that need a seeded learning unit rendered through `AnalysisPage`. No
runner-related cause was established in that trial. The observation applies to
`vps-03`, while the current frontend job uses the local WSL pool.

## Measured behaviour on the local WSL pool (#423)

Measured 2026-12-04 on the 16-core WSL host that carries
`zhifan-local-wsl{,-2,-3,-4}`, from a git worktree on ext4 at commit `b9cb4224`.
Baseline load average during every round was **3 to 5** from unrelated agent
processes on the same machine; each round records its own load. Repro commands
are inline, so a later round can re-measure instead of trusting these numbers.

### Rust/Tauri build cache (`scripts/verify.sh tauri`, `frontend/src-tauri`)

```bash
cd frontend/src-tauri && /usr/bin/time -f 'REAL=%e' cargo test
cd frontend && /usr/bin/time -f 'REAL=%e' npm run tauri build -- --no-bundle
```

| State | `cargo test` | `tauri build --no-bundle` | `verify.sh tauri` |
| --- | --- | --- | --- |
| Empty target directory | **84.5 s** | **130.4 s** | **208.2 s** |
| Second run, same target directory | **4.3 s** | **34.9 s** | **42.2 s** |
| Speed-up | 19.7x | 3.7x | 4.9x |

Of the 34.9 s warm `tauri build`, about 14 s is the Vite frontend build that
`beforeBuildCommand` always reruns; only the remaining 21 s is Cargo. So the
increment `cargo test` plus Cargo part of the build is what a warm cache removes.
The target directory for both profiles is **4.8 GiB**.

**Two concurrent jobs on one shared target directory.** Two source trees at the
same commit, one `CARGO_TARGET_DIR`, started together:

| Scenario | Job A | Job B | Outcome |
| --- | --- | --- | --- |
| Both cold, empty shared directory | 82.0 s | 93.4 s | both compiled and both ran the tests |
| Both warm, different trees | 13.6 s | 1.0 s | `Blocking waiting for file lock on build directory` x1 |
| Both warm, same tree | 1.1 s | 1.1 s | lock waits x4 and x3 |
| `verify.sh tauri` warm, different trees | 90.1 s | 47.2 s | both `PASS` |

Cargo serialises the overlap on its build-directory lock. Nothing errored, and
no test failure came from the sharing. The cost of the sharing is a partial
rebuild when the source path changes: tree A alone took 3.4 s warm, then 12.3 s
immediately after tree B had used the directory, then 53.0 s alone again after
the concurrent `verify.sh tauri` pair (against 42.2 s fully warm). That is a
penalty of a few seconds to about 11 s, never a return to 208 s.

**Does a warm directory hide a clean-build-only error?** No, in the four cases
tested. Each of these produced exactly one `Compiling zhifan-desktop` before the
tests ran:

| Change | Rebuild | Time |
| --- | --- | --- |
| `touch frontend/src-tauri/build.rs` | yes | 3.9 s |
| `touch frontend/src-tauri/tauri.conf.json` | yes | 3.0 s |
| `touch frontend/src-tauri/capabilities/default.json` | yes | 4.3 s |
| edit `frontend/src-tauri/src/lib.rs` | yes | 2.5 s |

### Concurrency in the runner pool

One heavy job shape per round, one git clone under `$HOME/code` per concurrent
job so no two jobs share a database, a temporary directory, or `data/`.
`bash scripts/verify.sh backend --full` at the workflow's `BACKEND_JOBS=4`:

| Concurrent jobs | Per-job wall clock (every run) | Median | Amplification | Failures |
| --- | --- | --- | --- | --- |
| 1 | 81.1, 90.0 | **85.6 s** | 1.00x | 0 of 2 |
| 2 | 103.0, 113.7, 105.4, 105.5 | **105.4 s** | 1.23x | 0 of 4 |
| 3 | 215.1, 215.6, 224.3, 158.7, 158.7, 158.5 | **187.2 s** | 2.19x | 0 of 6 |
| 4 | 200.3, 200.5, 200.0, 209.8, 172.1, 171.9, 171.6, 172.1 | **186.2 s** | 2.18x | 0 of 8 |

`bash scripts/verify.sh frontend --full`:

| Concurrent jobs | `VITEST_MAX_WORKERS` | Per-job wall clock | Median | Amplification | Failures |
| --- | --- | --- | --- | --- | --- |
| 1 | 4 | 109.5, 109.5, 133.2 | **109.5 s** | 1.00x | 0 of 3 |
| 1 | 2 | 145.4, 148.3, 153.8 | **148.3 s** | 1.35x | 1 of 3 |
| 4 | 4 | 271.4, 271.6, 271.7, 271.5 | **271.5 s** | 2.48x | 0 of 4 |
| 4 | 2 | 323.4, 324.6, 326.1, 327.8 | **325.9 s** | 2.98x | 0 of 4 |

The single failure at `VITEST_MAX_WORKERS=2` was
`NotesPage > 确认与取消都能用键盘完成` losing focus (`toHaveFocus` received
`<body>`); the same configuration passed twice afterwards, so it is a load-sensitive
flake rather than a systematic break. Load average reached 18 with three concurrent
backend jobs and 25 with four concurrent frontend jobs; memory never came under
pressure (minimum 4.7 GiB available, swap untouched). The plateau at four jobs is
therefore CPU and I/O contention, not RAM.

**Lowering the per-job worker counts makes every cell worse.**

| Shape | `*_JOBS=4` | `*_JOBS=2` | Effect of 2 |
| --- | --- | --- | --- |
| `backend --full`, 1 job | 85.6 s | **151.3 s** | +77% |
| `backend --full`, 4 jobs | 186.2 s | **222.4 s** | +19% |
| `frontend --full`, 1 job | 109.5 s | **148.3 s** | +35% |
| `frontend --full`, 4 jobs | 271.5 s | **325.9 s** | +20% |

Failures did not fall with the lower counts: 0 in every one of these rounds.
A single one-off probe at `BACKEND_JOBS=8` with no other job running finished the
suite in **66.7 s** against 85.6 s, but it has not been measured with concurrent
jobs, so it is a candidate and not a setting.

Three conclusions the pool configuration rests on:

1. **Four heavy jobs on this host is still a throughput win.** Per-job latency
   roughly triples, but the host finishes 4 jobs in the time it needs for 1.8, so
   serialising the pool would trade away half the capacity. The pool keeps four
   slots and the per-job worker counts it already has. `BACKEND_JOBS=2` and
   `VITEST_MAX_WORKERS=2` were measured as candidates and both make every cell
   worse, so neither is applied.
2. **A separate Tauri label buys nothing today.** A label only adds capacity when
   it names a different host. `vps-03` is not provisioned for it and its measured
   2 vCPU already take 16 m 53 s for `backend --full`. The remaining Tauri cost is
   better removed with the shared target directory than moved to another queue.
3. **One git clone per concurrent job matters more than any other setting here.**
   Clones under `/tmp` failed three cases of
   `tests/test_backup_restore_sandbox.py` with `BACKUP_NOT_FOUND` where the same
   commit under `$HOME/code` passed, so a local concurrency measurement that reuses
   one checkout or places it on the wrong filesystem reports failures that are not
   real.

## Rust build cache

The `tauri` job reuses one host directory as `CARGO_TARGET_DIR`. Two repository
variables control it, so no host path appears in this repository:

| Variable | Effect |
| --- | --- |
| `ZHIFAN_CI_CARGO_TARGET_DIR` | Absolute host path. Unset, the job compiles from scratch into the checkout as before. |
| `ZHIFAN_CI_CARGO_CLEAN` | `true` deletes that path once, before the build. |

The `tauri` job's `Prepare the Rust build cache` step validates the path, applies
the clean switch, writes `CARGO_TARGET_DIR` to `$GITHUB_ENV`, prints the current
size and free space, and fails when the filesystem has under 5 GiB free. That
floor is the one `install-runner.sh` already refuses to run under, so it is not a
second invented threshold.

One value is enough for the whole local pool. The setting assumes the runners on
the host share an account and therefore a `$HOME`; if a host gives each runner its
own account, give each the same directory explicitly rather than relying on
`$HOME` expansion.

Size: **4.8 GiB** for the debug and release profiles of this workspace. It was
still 4.8 GiB after a second source tree had built into it, so the dependency
artifacts are shared and a second tree adds a partial rebuild rather than a second
tree. Treat 4.8 GiB as the budget for one host, not one branch.

When to revert: clear `ZHIFAN_CI_CARGO_TARGET_DIR` and delete the directory. The
step then prints a notice and the job compiles from scratch, which is the
pre-#423 behaviour with no other change.

When to force a clean: after a Cargo, `rustc`, or system library change that leaves
the cache in a state you do not trust. Cargo's own fingerprints already cover a
source, `build.rs`, `tauri.conf.json`, capability, dependency and `rustc` version
change, so a clean is a recovery action, not routine maintenance.

## One runner, one job

A single runner executes one job at a time. The pool runs independent jobs
concurrently. Keep each runner's install tree and work directory separate.
The workflow caps parallelism per backend and frontend job to share the host.
The one deliberate exception is the Rust build cache: shared crates are worth
reusing across runners, and Cargo's build-directory lock makes the sharing safe
at the cost of a short wait, as measured above.

## VPS install

On the host, as root, with the scripts from a checkout of this repository:

```bash
gh api -X POST repos/RedPoQ/zhifan-learning/actions/runners/registration-token \
  --jq .token \
  | bash scripts/ci/install-runner.sh --repo RedPoQ/zhifan-learning \
      --labels zhifan-ci-light,zhifan-ci-standard --name vps-03-01 \
      --tarball /tmp/actions-runner.tar.gz --disable-update
```

The installer prints `cpus`, `MemTotal`, `SwapTotal` and free disk, refuses to run
under 5 GiB free, creates the `ghrunner` user with no sudo and no
`docker`/`adm`/`wheel` membership, refuses an account with sudoers rights outside
group membership, verifies the tarball against the sha256 pinned in the script,
registers with `config.sh --unattended --replace` (so a re-run replaces the same
name instead of adding a second runner), installs the systemd unit, checks that
`.credentials` is `0600`, and installs a daily cleanup timer.

Re-running is a no-op when the runner is already registered and the unit is
active. `--force` re-registers; `--no-cleanup-timer` skips the timer.

## VPS operation

Unit name: `actions.runner.RedPoQ-zhifan-learning.vps-03-01.service`.

| Task | Command |
| --- | --- |
| Status | `systemctl status actions.runner.RedPoQ-zhifan-learning.vps-03-01.service` |
| Logs | `journalctl -u actions.runner.RedPoQ-zhifan-learning.vps-03-01.service -f` |
| Restart | `systemctl restart actions.runner.RedPoQ-zhifan-learning.vps-03-01.service` |
| Update | fetch tarball + sha256 elsewhere, upload, re-run the installer with `--tarball` and `--force` |
| Unregister | `gh api -X POST repos/RedPoQ/zhifan-learning/actions/runners/remove-token --jq .token \| bash scripts/ci/uninstall-runner.sh --repo RedPoQ/zhifan-learning` |
| Full removal | same, plus `--purge` |

## VPS workspace, cache and credential hygiene

`scripts/ci/cleanup-workspaces.sh` runs daily from
`gh-runner-workspace-cleanup.timer` and is the only thing that deletes runner
state:

1. If any `Runner.Worker` is alive, it does nothing — a running job owns every
   file below `_work`.
2. Otherwise it prunes `_work/<repo>/*` and `_work/_temp/*` older than 120 minutes.
3. It then kills processes owned by `ghrunner` that are **not** in the systemd
   unit's process tree. Identity comes from the tree under `MainPID`, not from a
   command-name allowlist. The first deployment used a name allowlist and killed
   `RunnerService.js` — the unit's actual service host — two seconds after the
   runner came online. Command names are not a reliable identity here.
4. `_work/_tool` and `_work/_actions` survive unless `--purge-actions-cache` is
   passed.

`actions/checkout` stores its token in the checkout's git config for the duration
of the job and removes it in its post step. A job killed hard can leave it behind;
the cleanup timer is the backstop. `~/.cache/pip` and `~/.npm` are per host and
shared across branches, so they speed installs but must never be trusted for
correctness.

## Package cache retention

The installer puts the cleanup script in `/usr/local/libexec` and configures
the timer service to run as the unprivileged runner account. Rerun the installer
for an existing VPS runner to update its timer.

When the runner has no active job, the timer prunes files in the default pip
cache older than 30 days. If a corrupt download blocks installs, wait for any
active job to finish and run `python -m pip cache purge` as the runner account
with the job's cache configuration. The next install fetches fresh artifacts.

## Security boundaries

- Repository-scoped registration only. Never organisation or enterprise scope.
- Give each runner its own work directory, including when runners share a host.
- No inbound port is opened for the runner. It connects outbound over 443.
- The VPS installer uses a dedicated runner user without sudo, `docker`, or `adm`.
  Run Tauri dependency provisioning as a host operation.
- The self-hosted labels are only reachable from workflows in this repository.
  While the repository is private, that means repository collaborators. **If the
  repository ever becomes public, every self-hosted job must first be gated on
  `github.event.pull_request.head.repo.full_name == github.repository`**, and the
  setting that requires approval for fork workflows must stay on, or a fork PR
  executes on this host.
- No token, key or host address belongs in this repository, its logs or its
  workflow files. The registration and removal tokens are single use, valid for
  an hour, and read from stdin.

## Failure and fallback

1. A dead host leaves queued jobs waiting; `timeout-minutes` on each job bounds a
   job that started, not one that is queued.
2. Recovery: restore an online local runner with the selected labels, or point
   the affected role variable at another prepared local pool. Re-run the failed
   jobs. Clearing the variable selects the default local WSL pool.
3. For a stale VPS runner, use `systemctl stop`. The cleanup timer and
   `uninstall-runner.sh` make it disposable.
4. Disk pressure is the realistic failure mode (19–40 GB, shared IOPS). The
   installer refuses to start under 5 GiB free. Allow space for each checkout,
   the tool cache, and the Rust build artifacts.
