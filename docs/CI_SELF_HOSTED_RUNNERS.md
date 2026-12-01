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

## One runner, one job

A single runner executes one job at a time. The pool runs independent jobs
concurrently. Keep each runner's install tree and work directory separate.
The workflow caps parallelism per backend and frontend job to share the host.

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
