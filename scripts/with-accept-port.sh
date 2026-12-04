#!/usr/bin/env bash
# Run one command while holding the acceptance port pair, so two worktrees never
# drive the browser acceptance flow at the same time.
#
#   scripts/with-accept-port.sh <command...>
#
#   bash scripts/with-accept-port.sh \
#     env VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh
#
# `verify-backend-flow.sh` binds the fixed pair 4173 (Vite) and 3187 (backend),
# and only 4173 is in the backend CORS allowlist, so a second run cannot move to
# another port pair: it has to wait. The lock lives in the repository's git
# common dir, which every worktree shares, so the wait also covers a run started
# from a different checkout of the same repository.
#
# A lock whose owner pid is gone, or that is older than the stale window, is
# reclaimed: a run killed with SIGKILL would otherwise wedge the pair until
# someone removed the directory by hand.
#
# Environment:
#   ZF_ACCEPT_LOCK              lock directory (default: <git-common-dir>/zf-accept-pair.lock)
#   ZF_ACCEPT_LOCK_WAIT_SECS    how long to wait for the lock (default 1800)
#   ZF_ACCEPT_LOCK_POLL_SECS    poll interval while waiting (default 20)
#   ZF_ACCEPT_LOCK_STALE_MIN    minutes before a silent lock counts as stale (default 30)
#   ZF_ACCEPT_PORTS             ports named in the messages (default "4173 3187")
#
# Exit codes: the command's own exit code; 75 = BLOCKED, the lock never came free;
# 2 = usage.

set -uo pipefail

usage() {
  echo "USAGE: $*" >&2
  echo "  scripts/with-accept-port.sh <command...>" >&2
  exit 2
}

[ $# -gt 0 ] || usage "a command is required"
command -v git >/dev/null 2>&1 || usage "git is required to locate the shared lock"

COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
if [ -z "$COMMON_DIR" ]; then
  COMMON_DIR="$(git rev-parse --git-common-dir 2>/dev/null)" || usage "not inside a Git repository"
  case "$COMMON_DIR" in
    /*) ;;
    *) COMMON_DIR="$(git rev-parse --show-toplevel)/$COMMON_DIR" ;;
  esac
fi
[ -d "$COMMON_DIR" ] || usage "cannot resolve the git common dir"

LOCK="${ZF_ACCEPT_LOCK:-$COMMON_DIR/zf-accept-pair.lock}"
WAIT_SECS="${ZF_ACCEPT_LOCK_WAIT_SECS:-1800}"
POLL_SECS="${ZF_ACCEPT_LOCK_POLL_SECS:-20}"
STALE_MIN="${ZF_ACCEPT_LOCK_STALE_MIN:-30}"
PORTS="${ZF_ACCEPT_PORTS:-4173 3187}"

case "$WAIT_SECS" in ''|*[!0-9]*) usage "ZF_ACCEPT_LOCK_WAIT_SECS must be a whole number" ;; esac
case "$POLL_SECS" in ''|*[!0-9]*) usage "ZF_ACCEPT_LOCK_POLL_SECS must be a whole number" ;; esac

is_stale() {
  [ -d "$LOCK" ] || return 1
  if [ -f "$LOCK/pid" ]; then
    local owner
    owner="$(cat "$LOCK/pid" 2>/dev/null || true)"
    if [ -n "$owner" ] && ! kill -0 "$owner" 2>/dev/null; then
      return 0
    fi
  fi
  [ -n "$(find "$LOCK" -maxdepth 0 -mmin "+$STALE_MIN" 2>/dev/null)" ]
}

attempts=$(( WAIT_SECS / (POLL_SECS > 0 ? POLL_SECS : 1) + 1 ))
[ "$attempts" -ge 1 ] || attempts=1

held=0
attempt=0
reclaimed=0
while : ; do
  if mkdir "$LOCK" 2>/dev/null; then
    printf '%s\n' "$$" > "$LOCK/pid"
    trap 'rm -rf "$LOCK"' EXIT INT TERM
    held=1
    break
  fi
  if is_stale; then
    # Reclaiming does not consume waiting time, but a lock that keeps reappearing
    # must not spin forever.
    reclaimed=$((reclaimed + 1))
    if [ "$reclaimed" -gt 3 ]; then
      echo "BLOCKED: lock $LOCK keeps reappearing after reclaiming it 3 times" >&2
      exit 75
    fi
    echo "with-accept-port: reclaiming stale lock $LOCK (owner $(cat "$LOCK/pid" 2>/dev/null || echo unknown))" >&2
    rm -rf "$LOCK"
    continue
  fi
  [ "$attempt" -lt "$attempts" ] || break
  attempt=$((attempt + 1))
  sleep "$POLL_SECS"
done

if [ "$held" != 1 ]; then
  echo "BLOCKED: acceptance ports $PORTS stayed locked for ${WAIT_SECS}s (owner $(cat "$LOCK/pid" 2>/dev/null || echo unknown), lock $LOCK)" >&2
  exit 75
fi

echo "with-accept-port: holding $LOCK (pid $$) for ports $PORTS" >&2
"$@"
status=$?
echo "with-accept-port: released $LOCK (pid $$), command exit $status" >&2
exit "$status"
