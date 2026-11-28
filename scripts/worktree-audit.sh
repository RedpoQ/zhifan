#!/usr/bin/env bash
# Read-only inventory of this repository's worktrees and acceptance ports.
#
#   scripts/worktree-audit.sh
#
# Answers the questions a dispatcher otherwise answers from memory: which branch
# each worktree holds, where it started, how much uncommitted work it carries,
# whether main already contains it, and whether it can be removed safely. It also
# reports whether the fixed browser-acceptance port is free, because browser runs
# are serial even when the worktrees are not.
#
# Nothing here writes, prunes, removes or fetches. Exit codes: 0 = report
# produced, 1 = BLOCKED, 2 = USAGE.

set -euo pipefail

usage() {
  echo "USAGE: $*" >&2
  echo "  scripts/worktree-audit.sh" >&2
  exit 2
}

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

port_free() {
  python3 - "$1" <<'PY'
import socket
import sys

try:
    port = int(sys.argv[1])
except ValueError:
    sys.exit(2)
sock = socket.socket()
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    sock.bind(("127.0.0.1", port))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
}

port_state() {
  if port_free "$1"; then
    echo "free"
  else
    echo "IN USE"
  fi
}

[ $# -eq 0 ] || usage "expected no arguments, got $#"
command -v python3 >/dev/null 2>&1 || blocked "python3 is required to check acceptance ports"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || blocked "not inside a Git worktree"

REPO_ROOT="$(git rev-parse --show-toplevel)"
MAIN_SHA="$(git -C "$REPO_ROOT" rev-parse --verify --quiet 'refs/heads/main^{commit}')" \
  || blocked "refs/heads/main is missing; this audit needs main to classify worktrees"
MAIN_CHECKOUT="$(git -C "$REPO_ROOT" worktree list --porcelain | sed -n '1s/^worktree //p')"
HOME_PREFIX="${HOME%/}/"

short_sha() {
  local sha="$1"
  if [ -z "$sha" ]; then
    echo "-"
  else
    echo "${sha:0:8}"
  fi
}

# porcelain separates records with a blank line; add one more to flush the last.
records=()
current=""
while IFS= read -r line; do
  if [ -z "$line" ]; then
    if [ -n "$current" ]; then
      records+=("$current")
    fi
    current=""
    continue
  fi
  current+="$line"$'\n'
done < <(git -C "$REPO_ROOT" worktree list --porcelain; echo)
if [ -n "$current" ]; then
  records+=("$current")
fi
[ ${#records[@]} -gt 0 ] || blocked "git worktree list returned no worktrees"

printf 'repository: %s\n' "$REPO_ROOT"
printf 'main:       %s\n' "$(short_sha "$MAIN_SHA")"
printf 'worktrees:  %s registered\n\n' "${#records[@]}"

printf '%-44s %-30s %-9s %-9s %-7s %-7s %s\n' \
  PATH BRANCH HEAD BASE DIRTY MERGED SAFE

deletable=()
blocked_ports=0

for record in "${records[@]}"; do
  path="$(sed -n 's/^worktree //p' <<<"$record")"
  head="$(sed -n 's/^HEAD //p' <<<"$record")"
  branch_ref="$(sed -n 's/^branch //p' <<<"$record")"
  if [ -n "$branch_ref" ]; then
    branch="${branch_ref#refs/heads/}"
  else
    branch="(detached)"
  fi

  display="${path/#$HOME_PREFIX/\~/}"

  if [ ! -d "$path" ]; then
    printf '%-44s %-30s %-9s %-9s %-7s %-7s %s\n' \
      "$display" "$branch" "$(short_sha "$head")" "-" "-" "-" "no: missing dir"
    continue
  fi

  dirty="$(git -C "$path" status --porcelain 2>/dev/null | wc -l | tr -d ' ')"
  untracked="$(git -C "$path" ls-files --others --exclude-standard 2>/dev/null | wc -l | tr -d ' ')"
  if [ "$dirty" != 0 ] && [ "$untracked" != 0 ]; then
    dirty_label="$dirty(+$untracked)"
  else
    dirty_label="$dirty"
  fi

  base="$(git -C "$REPO_ROOT" merge-base main "$head" 2>/dev/null || echo "")"
  ahead="$(git -C "$REPO_ROOT" rev-list --count "main..$head" 2>/dev/null || echo "?")"

  if [ "$path" = "$MAIN_CHECKOUT" ]; then
    merged="yes"
    safe="no: main checkout"
  elif git -C "$REPO_ROOT" merge-base --is-ancestor "$head" main 2>/dev/null; then
    merged="yes"
    if [ "$dirty" = 0 ]; then
      safe="yes"
      deletable+=("$path|$branch")
    else
      safe="no: dirty"
    fi
  else
    merged="no"
    safe="no: unmerged (+$ahead)"
  fi

  printf '%-44s %-30s %-9s %-9s %-7s %-7s %s\n' \
    "$display" "$branch" "$(short_sha "$head")" "$(short_sha "$base")" \
    "$dirty_label" "$merged" "$safe"
done

echo
if [ ${#deletable[@]} -eq 0 ]; then
  echo "deletable: none (a worktree must be merged into main and clean)"
else
  echo "deletable: ${#deletable[@]} worktree(s) are merged into main and clean"
  for entry in "${deletable[@]}"; do
    echo "  ${entry%%|*}  [${entry##*|}]"
  done
  echo "  removal needs explicit approval: git worktree remove <path> && git branch -d <branch>"
fi

prunable="$(git -C "$REPO_ROOT" worktree prune -n -v 2>&1 || true)"
if [ -n "$prunable" ]; then
  echo
  echo "prunable metadata (read-only dry run, nothing removed):"
  printf '%s\n' "$prunable" | sed 's/^/  /'
fi

echo
echo "acceptance ports (one browser instance at a time):"
printf '  4173 browser UI : %s\n' "$(port_state 4173)"
printf '  3187 backend API: %s\n' "$(port_state 3187)"
for reserved in 8010 5173 3199; do
  printf '  %s reserved    : %s\n' "$reserved" "$(port_state "$reserved")"
done
if ! port_free 4173; then
  blocked_ports=1
  echo "  -> browser acceptance waits for the run holding 4173; only that UI port"
  echo "     is in the backend CORS allowlist, so do not pick a second one."
fi

manual_port=""
for candidate in $(seq 18100 18199); do
  if port_free "$candidate"; then
    manual_port="$candidate"
    break
  fi
done
if [ -n "$manual_port" ]; then
  echo "  next free 18xxx for manual (non-browser) runs: $manual_port"
else
  echo "  no free port in 18100-18199"
fi

if [ "$blocked_ports" -eq 1 ]; then
  echo
  echo "browser acceptance is serial: wait, do not kill the process holding 4173."
fi
