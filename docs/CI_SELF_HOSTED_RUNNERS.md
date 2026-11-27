# CI self-hosted runners

Status: **ACTIVE.** One repository-scoped runner (`vps-03-01`) is deployed and
online, and the `backend` job is routed to it through a repository variable. The
numbers below are measured on the host, not estimated. `frontend` and `tauri`
stay on GitHub-hosted runners for the reasons in [Routing](#routing).

Host addresses and access live outside this repository, in the private ops
runbook. This page records the design, the measured behaviour and the recovery
paths.

## Why

`architecture-gate` bills per job, rounded up to the minute, on private
repositories. November 2026 through the 27th: **894 billable minutes** across 92
runs — `backend` 525, `frontend` 203, `tauri` 104, `docs` 45, `plan` 17. The last
three days alone (25th–27th) were 666 of those minutes, so the burn rate is
climbing as parallel work increases.

Self-hosted runners are not billed. Moving `backend`, `docs` and `plan` off the
hosted pool removes 587 of those 894 minutes (66%) while keeping the checks
identical.

## Hosts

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

Each job reads a JSON label array from a repository variable and falls back to
GitHub-hosted when the variable is unset:

| Variable | Jobs | Current value |
| --- | --- | --- |
| `ZHIFAN_CI_RUNNER_LIGHT` | `plan`, `docs` | unset (hosted) |
| `ZHIFAN_CI_RUNNER_BACKEND` | `backend` | `["self-hosted","zhifan-ci-standard"]` |
| `ZHIFAN_CI_RUNNER_FRONTEND` | `frontend` | unset (hosted) |

`tauri` never reads a variable: the job runs `apt-get install` for the WebKit
toolchain, and a runner user without sudo cannot. It stays hosted.

To take a host out of rotation, delete or clear the variable and re-run the
failed jobs. GitHub does **not** move a queued self-hosted job onto a hosted
runner by itself, so this switch is the whole recovery plan for a dead host.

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

`frontend` is not routed to the runner yet. `ReadingPage.integration.test.tsx`
passes on GitHub-hosted at this commit but fails three cases on `vps-03`, twice,
deterministically:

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
runner-related cause is proven yet. Until it is, `frontend` stays hosted: a gate
that fails on the runner but passes on the hosted machine is a broken gate, not a
slower one.

## One runner, one job

A single runner executes one job at a time. `backend`, `frontend`, `docs` and
`tauri` are parallel *on GitHub*; with one runner they serialise behind whichever
job lands first. That is why only the heaviest billable job was moved: it removes
most of the cost without turning the other three into a queue.

Adding a second runner on the same host needs a second install tree and a
separate work directory; the measured peak memory of `backend` plus `frontend`
together (1.1 GiB) would fit in 1613 MiB only with no margin, so it is not
recommended without measurement.

## Install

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

## Operate

Unit name: `actions.runner.RedPoQ-zhifan-learning.vps-03-01.service`.

| Task | Command |
| --- | --- |
| Status | `systemctl status actions.runner.RedPoQ-zhifan-learning.vps-03-01.service` |
| Logs | `journalctl -u actions.runner.RedPoQ-zhifan-learning.vps-03-01.service -f` |
| Restart | `systemctl restart actions.runner.RedPoQ-zhifan-learning.vps-03-01.service` |
| Update | fetch tarball + sha256 elsewhere, upload, re-run the installer with `--tarball` and `--force` |
| Unregister | `gh api -X POST repos/RedPoQ/zhifan-learning/actions/runners/remove-token --jq .token \| bash scripts/ci/uninstall-runner.sh --repo RedPoQ/zhifan-learning` |
| Full removal | same, plus `--purge` |

## Workspace, cache and credential hygiene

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
- One runner per host.
- No inbound port is opened for the runner; it dials out over 443.
- The runner user has no sudo, no `docker`, no `adm`.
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
2. Recovery: clear the routing variable for the affected job, re-run the failed
   jobs. No file edit, no review round trip.
3. A stale host is stopped with `systemctl stop`; the cleanup timer and
   `uninstall-runner.sh` make it disposable.
4. Disk pressure is the realistic failure mode (19–40 GB, shared IOPS). The
   installer refuses to start under 5 GiB free, and `docs/CI_SELF_HOSTED_RUNNERS.md`
   keeps the measured disk cost of a full toolchain plus two dependency trees
   around 1.5 GiB per checkout.

## Open items

- Root cause of the three `ReadingPage.integration.test.tsx` failures on this
  host, before `frontend` can move.
- Whether a second runner on `vps-03` is worth it once parallel usage grows.
