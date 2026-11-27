# CI self-hosted runners

Status: **DRAFT — design and tooling committed, deployment not executed.** The scripts in
`scripts/ci/` have been syntax-checked only. No runner is registered against this
repository, and no benchmark number in this file comes from a real run yet.
Treat every table row below as a target to verify, not a result.

The canonical fact owners stay: workflow behaviour is owned by
`docs/TEST_GATE.md` and `.github/workflows/architecture-gate.yml`; host addresses
and access live outside this repository, in the private ops runbook.

## Why

`architecture-gate` bills roughly 18–26 minutes of GitHub-hosted runner time per
full run and roughly 8–15 per pull-request run. Measured over the 30 days to
2026-11-27: **718 billable minutes**, split `backend` 472, `frontend` 165,
`tauri` 39, `docs` 35, `plan` 7. Moving the backend and frontend jobs to a
self-hosted runner removes that share from the bill; the official runner stays for
everything a 1 vCPU / 2 GiB host cannot carry.

## Host roles

Three hosts are candidates. Their addresses are recorded in the ops runbook, not
here. Sizing below comes from a real audit, not from the sales page.

| Role | CPU | RAM | Swap | Disk free | Current services | Runner role |
| --- | --- | --- | --- | --- | --- | --- |
| `vps-01` | 1 vCPU | 961 MiB | 1 GiB (42 MiB used) | 12 GiB | x-ui, cloudflared, cf-probe, fail2ban | **blocked: proxy host** |
| `vps-02` | 1 vCPU | 961 MiB | 1 GiB (42 MiB used) | 14 GiB | x-ui, cloudflared, cf-probe | **blocked: proxy host** |
| `vps-03` | 2 vCPU | ~2 GiB | to be confirmed | to be confirmed | to be confirmed | experiment host |

`vps-01` and `vps-02` both terminate a proxy service (`x-ui` with a public `443`
listener). A self-hosted runner executes repository code on the same kernel as
that service and can read every file the runner user can read, including the
proxy configuration and its peer credentials. They are **not** deployment
targets. Deploying there needs an explicit decision from the owner that accepts
that isolation cost.

`vps-03` is the intended experiment host because it is the only candidate with
2 vCPUs, and because it does not run the proxy stack. It still needs an
isolation review before the first job runs: confirm there is no leftover
service, no shared credential store, and no port opened for the runner.

**A runner must never be the host of a service whose credentials matter.** If a
candidate host runs anything in that category, stop and report instead of
deploying.

## Labels

Labels describe what a host can carry, not what it is. Two labels are the
starting design:

- `zhifan-ci-light` — jobs that finish inside 1.5 GiB RSS and one core: `plan`,
  `docs`.
- `zhifan-ci-standard` — jobs that need several cores or over 1.5 GiB RSS:
  `backend`, `frontend`.

Nothing moves to a label until the benchmark in this file shows it fits. A job
that needs `sudo apt-get` (the `tauri` job today) cannot run under a runner user
without sudo at all, and stays on `ubuntu-latest`.

Jobs are routed with `runs-on: [self-hosted, <label>]`. Keep a
`workflow_dispatch` input or a repository variable default so the switch can be
reverted without editing and re-reviewing the workflow.

## Install

Run on the host, as root:

```bash
curl -fsSL -o /tmp/zhifan.tar.gz \
  https://github.com/RedPoQ/zhifan-learning/archive/refs/heads/main.tar.gz
tar -xzf /tmp/zhifan.tar.gz -C /tmp
cd /tmp/zhifan-learning-main

gh api -X POST repos/RedPoQ/zhifan-learning/actions/runners/registration-token \
  --jq .token \
  | bash scripts/ci/install-runner.sh --repo RedPoQ/zhifan-learning \
      --labels zhifan-ci-standard --name vps-03-01
```

`install-runner.sh` does, in order:

1. Prints `cpus`, `MemTotal`, `SwapTotal` and free disk, and refuses to continue
   under 5 GiB free.
2. Creates `ghrunner` (no sudo, no docker, no adm group membership) or reuses it.
3. Downloads `actions-runner-linux-<arch>-<version>.tar.gz` and verifies the
   sha256 pinned in the script against the hash published in the
   `actions/runner` release notes.
4. Registers with `config.sh --unattended --replace --work _work`, so a repeat
   run replaces the same runner name instead of adding a second one.
5. Installs and enables the systemd unit through `svc.sh install ghrunner`.
6. Installs a daily `gh-runner-workspace-cleanup.timer` that prunes stale
   `_work/<repo>` directories and `_work/_temp`.

Re-running the script is a no-op when the runner is already registered and the
unit is active. `--force` re-registers; `--no-cleanup-timer` skips the timer.

The registration token is fed on stdin, is valid for one hour and registers one
runner. It stays out of the shell history and the log files.

## Operate

| Task | Command |
| --- | --- |
| Status | `systemctl status $(cat /opt/actions-runner/.service)` |
| Logs | `journalctl -u $(cat /opt/actions-runner/.service) -f` |
| Restart | `systemctl restart $(cat /opt/actions-runner/.service)` |
| Update | `systemctl stop …; chown -R ghrunner /opt/actions-runner; runuser -u ghrunner -- /opt/actions-runner/run.sh` once, or bump the pinned version and sha in `install-runner.sh` |
| Drain before maintenance | `gh api -X DELETE repos/RedPoQ/zhifan-learning/actions/runners/<id>` after the removal token step below, or simply stop the unit and wait for the queue |
| Unregister | `gh api -X POST repos/RedPoQ/zhifan-learning/actions/runners/remove-token --jq .token \| bash scripts/ci/uninstall-runner.sh --repo RedPoQ/zhifan-learning` |
| Full removal | same, plus `--purge` |

The runner self-updates between jobs unless it is started with a pinned tarball
and left untouched; keep `install-runner.sh`'s pinned version current, because
GitHub eventually rejects runners that fall too far behind.

## Workspace, cache and credential hygiene

- Every job gets `_work/<repo>/<repo>`. The runner removes the checkout when the
  job ends; it does not remove the tool caches.
- `_work/_tool` (setup-python / setup-node toolcache) and `_work/_actions`
  (downloaded actions) persist by design. They are content caches, not
  credentials, but they are shared across every job of every branch on that host,
  including pull-request jobs.
- The cleanup timer prunes stale workspaces after two hours. `--purge-actions-cache`
  also drops `_work/_actions`, at the cost of re-downloading actions.
- `actions/checkout` stores its token in the checkout's git config for the
  duration of the job and removes it in its post step. A job that is killed
  hard can leave it behind; the cleanup timer is the backstop.
- `backend/.venv` and `frontend/node_modules` live in the workspace and are
  rebuilt by the job. Nothing from the host leaks into them, but a warm
  `~/.cache/pip` and `~/.npm` do speed up installs — that cache is per host and
  shared across branches, so it must never be trusted for correctness.

## Security boundaries

- Repository-scoped registration only. Never an organisation or enterprise
  runner: those accept work from every repository the scope covers.
- One runner per host in the first phase, so a runaway job cannot starve a
  second one.
- No inbound port is opened for the runner. It dials out to GitHub over 443.
- The runner user has no sudo and no membership in `docker` or `adm`. A job that
  needs root cannot run here by construction.
- Only trusted code: `architecture-gate` runs `pull_request` events. Before a
  `pull_request` job is allowed on a self-hosted runner it must be gated on
  `github.event.pull_request.head.repo.full_name == github.repository`, so a fork
  cannot execute code on the host. A private repository with no outside
  collaborators is not enough of a guarantee on its own.
- Rotate the registration token rather than storing one. Nothing in this
  repository, its logs or its workflow files may hold a token, an SSH key or a
  host address.

## Benchmark procedure

Run on the candidate host, from a checkout of the commit under test:

```bash
git rev-parse HEAD                 # record it; both sides must match
bash scripts/ci/bench-job.sh --job docs   --label cold
bash scripts/ci/bench-job.sh --job docs   --label warm
bash scripts/ci/bench-job.sh --job python-deps --label cold
bash scripts/ci/bench-job.sh --job backend-targeted --label cold
bash scripts/ci/bench-job.sh --job backend-full --label cold
bash scripts/ci/bench-job.sh --job frontend-deps --label cold
bash scripts/ci/bench-job.sh --job frontend --label cold
bash scripts/ci/bench-job.sh --job tauri --label cold
```

Each run writes `.logs/bench/<job>-<label>-<utc>.{log,time,vmstat,meta}` and one
row in `.logs/bench/results.csv` with elapsed seconds, peak RSS, peak swap in use
and total swap-out. To get a cold cache, delete `~/.cache/pip`, `~/.npm` and
`_work/_actions` between runs and say so in `--label`.

Compare against the GitHub-hosted job duration from
`gh api repos/RedPoQ/zhifan-learning/actions/runs/<id>/jobs`. The comparison is
only meaningful for the same commit and the same `scripts/verify.sh` selection.

Never make a benchmark pass by dropping tests, loosening assertions or lowering a
gate. A job that does not fit is a job that stays on `ubuntu-latest`.

## Failure and fallback

GitHub does not move a queued self-hosted job to an official runner when the
self-hosted runner is offline. A job whose `runs-on` matches only a self-hosted
label waits until the runner comes back, and the workflow eventually fails on
timeout. Recovery therefore has to be explicit:

1. The routing label for a migrated job is written once, in a place that can be
   changed without touching the job body (a repository variable or the workflow
   `env` block).
2. The documented fallback is: set the routing variable back to `ubuntu-latest`,
   re-run the failed jobs. No file edit, no review round trip.
3. A stale host is drained by stopping its unit; the queued jobs are re-run after
   the fallback switch, not left waiting.
4. The cleanup timer, the systemd unit and `uninstall-runner.sh` are the three
   pieces that make a host disposable. Nothing else on the host is required.

## Open items

- `vps-03` access, isolation review and sizing confirmation.
- The benchmark table, filled with real cold and warm numbers.
- The routing change itself, in a separate branch, after the numbers exist.
