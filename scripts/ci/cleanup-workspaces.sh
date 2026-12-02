#!/usr/bin/env bash
# Clean the work directory of a self-hosted runner without racing a live job.
#
# Runs from a systemd timer installed by scripts/ci/install-runner.sh. It is the
# only thing that deletes runner state, so the two failure modes it must respect
# are (a) deleting files a running job still uses, and (b) leaving orphans that
# keep a port, a lock or memory after the job ended.
#
#   cleanup-workspaces.sh --work-dir /opt/actions-runner/_work \
#     --unit actions.runner.OWNER-REPO.NAME.service [options]
#
# Behaviour, in order:
#   1. If any Runner.Worker process is alive for the runner user, do nothing.
#      A running job owns every file below _work.
#   2. Otherwise remove child entries of each _work/<repo>/ directory and of
#      _work/_temp older than --max-age minutes (default 120).
#   3. Kill processes still owned by the runner user that are NOT in the runner
#      service's process tree. Identity comes from the process tree hanging off
#      the unit MainPID, not from command names: the service host is
#      `RunnerService.js`, which a name allowlist of `Runner.Listener` misses and
#      would kill. A process the service still owns keeps running; a leftover
#      from a finished job has been reparented to init, so it is not in the tree.
#   4. Never touch _work/_tool (tool cache) or _work/_actions unless
#      --purge-actions-cache is passed.
#   5. Optionally prune old files from the runner's default pip cache.
set -euo pipefail

WORK_DIR=""
RUNNER_USER="ghrunner"
MAX_AGE_MIN=120
PURGE_ACTIONS=0
DRY_RUN=0
KILL_GRACE=10
UNIT_NAME=""
PRUNE_PIP=0
CACHE_MAX_AGE_DAYS=30

usage() {
  cat >&2 <<'EOF'
USAGE: cleanup-workspaces.sh --work-dir <path> [options]

  --work-dir <path>         runner _work directory (required)
  --unit <name>             runner systemd unit, used to identify service processes
  --user <name>             runner service user, default: ghrunner
  --max-age <minutes>       delete workspace entries older than this, default: 120
  --purge-actions-cache     also delete _work/_actions
  --prune-pip-cache         prune old artifacts from the runner's default pip cache
  --cache-max-age <days>    age limit for --prune-pip-cache, default: 30
  --dry-run                 print what would be removed
  -h, --help                this text
EOF
}

log() { printf '[cleanup] %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --work-dir) [ $# -ge 2 ] || { usage; exit 2; }; WORK_DIR="$2"; shift 2 ;;
    --unit) [ $# -ge 2 ] || { usage; exit 2; }; UNIT_NAME="$2"; shift 2 ;;
    --user) [ $# -ge 2 ] || { usage; exit 2; }; RUNNER_USER="$2"; shift 2 ;;
    --max-age) [ $# -ge 2 ] || { usage; exit 2; }; MAX_AGE_MIN="$2"; shift 2 ;;
    --purge-actions-cache) PURGE_ACTIONS=1; shift ;;
    --prune-pip-cache) PRUNE_PIP=1; shift ;;
    --cache-max-age) [ $# -ge 2 ] || { usage; exit 2; }; CACHE_MAX_AGE_DAYS="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; exit 2 ;;
  esac
done

[ -n "$WORK_DIR" ] || { usage; exit 2; }
runner_uid=$(id -u -- "$RUNNER_USER" 2>/dev/null) || { log "unknown runner user: $RUNNER_USER"; exit 2; }
if [ "$EUID" -eq 0 ] || [ "$EUID" -ne "$runner_uid" ]; then
  log "run cleanup as the unprivileged runner user ($RUNNER_USER)"
  exit 2
fi
[ -d "$WORK_DIR" ] || { log "no work directory at $WORK_DIR; nothing to do"; exit 0; }
[[ "$MAX_AGE_MIN" =~ ^[0-9]+$ ]] || { log "max age must be an integer"; exit 2; }
[[ "$CACHE_MAX_AGE_DAYS" =~ ^[0-9]+$ ]] || { log "cache max age must be an integer"; exit 2; }

# --- 1. never run while a job is active --------------------------------------

worker_pattern='[R]unner\.Worker'
worker_status=0
pgrep -u "$RUNNER_USER" -f "$worker_pattern" >/dev/null || worker_status=$?
case "$worker_status" in
  0) log "a job is running (Runner.Worker); leaving everything alone"; exit 0 ;;
  1) ;;
  *) log "cannot check for active runner jobs; leaving everything alone"; exit 2 ;;
esac

remove() {
  local path="$1"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "would remove $path"
    return 0
  fi
  rm -rf -- "$path"
}

# --- 2. stale job workspaces -------------------------------------------------

for repo_dir in "$WORK_DIR"/*/; do
  [ -d "$repo_dir" ] || continue
  name=$(basename "$repo_dir")
  case "$name" in
    _tool) continue ;;
    _actions) [ "$PURGE_ACTIONS" -eq 1 ] || continue ;;
  esac
  while IFS= read -r -d '' stale; do
    remove "$stale"
  done < <(find "$repo_dir" -mindepth 1 -maxdepth 1 -mmin "+$MAX_AGE_MIN" -print0 2>/dev/null)
done

if [ -d "$WORK_DIR/_temp" ]; then
  while IFS= read -r -d '' stale; do
    remove "$stale"
  done < <(find "$WORK_DIR/_temp" -mindepth 1 -maxdepth 1 -mmin "+$MAX_AGE_MIN" -print0 2>/dev/null)
fi

# --- 3. orphan processes ----------------------------------------------------

# Use a single process snapshot for ownership and both protected trees.
orphan_pids() {
  local main_pid
  [ -n "$UNIT_NAME" ] || return 0
  main_pid=$(systemctl show -p MainPID --value -- "$UNIT_NAME") || return 0
  [[ "$main_pid" =~ ^[1-9][0-9]*$ ]] || return 0
  ps -eo pid=,ppid=,uid= | awk -v runner="$runner_uid" -v service="$main_pid" -v cleanup="$$" '
    { parent[$1] = $2; owner[$1] = $3 }
    END {
      if (!(service in owner) || owner[service] != runner) exit
      protected[service] = protected[cleanup] = 1
      changed = 1
      while (changed) {
        changed = 0
        for (pid in parent) {
          if (!(pid in protected) && (parent[pid] in protected)) {
            protected[pid] = 1
            changed = 1
          }
        }
      }
      for (pid in owner) {
        if (owner[pid] == runner && !(pid in protected)) print pid
      }
    }'
}

orphans=$(orphan_pids | while read -r pid; do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null) || continue
  case "$cmd" in
    *RunnerService.js*|*Runner.Listener*|*Runner.PluginHost*|*runsvc.sh*|'') continue ;;
  esac
  printf '%s %s\n' "$pid" "${cmd:0:60}"
done)

if [ -n "$orphans" ]; then
  while read -r pid label; do
    [ -n "$pid" ] || continue
    if [ "$DRY_RUN" -eq 1 ]; then
      log "would kill $pid ($label)"
    else
      log "killing orphan $pid ($label)"
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done <<< "$orphans"

  if [ "$DRY_RUN" -eq 0 ]; then
    sleep "$KILL_GRACE"
    while read -r pid label; do
      [ -n "$pid" ] || continue
      if kill -0 "$pid" 2>/dev/null; then
        log "orphan $pid survived SIGTERM; sending SIGKILL"
        kill -KILL "$pid" 2>/dev/null || true
      fi
    done <<< "$orphans"
  fi
fi

# --- 4. package cache hygiene ----------------------------------------------

if [ "$PRUNE_PIP" -eq 1 ]; then
  pip_cache="${XDG_CACHE_HOME:-$HOME/.cache}/pip"
  if [ ! -d "$pip_cache" ]; then
    log "no pip cache at $pip_cache; nothing to prune"
  else
    pruned=0
    while IFS= read -r -d '' stale; do
      remove "$stale"
      pruned=$((pruned + 1))
    done < <(find "$pip_cache" -type f -mtime "+$CACHE_MAX_AGE_DAYS" -print0 2>/dev/null)
    log "pruned $pruned pip cache file(s) older than $CACHE_MAX_AGE_DAYS day(s)"
  fi
fi

log "done"
