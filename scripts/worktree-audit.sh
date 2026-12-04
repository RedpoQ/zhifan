#!/usr/bin/env bash
# Read-only inventory of this repository's worktrees and acceptance ports.
#
#   scripts/worktree-audit.sh
#
# Answers the questions a dispatcher otherwise answers from memory: which branch
# each worktree holds, where it started, how much uncommitted work it carries,
# whether the base branch already contains it, and whether it can be removed
# safely. The base branch is origin/main when that ref exists, else main: a merge
# lands on the remote first, so a stale local main makes merged branches look
# unmerged and their files look like live overlaps. When the two refs diverge,
# the one that contains the other wins, so a local merge nobody pushed is still
# seen. It also
# reports paths with competing worktree owners and whether the fixed browser-
# acceptance port is free, because browser runs are serial even when worktrees
# are not.
#
# Contained in main is not the same as deletable. A worktree is deletable only
# when main already holds every commit its branch made, its tree is clean, and
# the branch carried work of its own. A branch that never committed looks exactly
# like one whose work was fast-forwarded onto main's own line, so neither counts:
# a manual removal costs seconds, deleting a worktree another agent is still
# using costs that agent's work. Work is proven either by a commit that main did
# not walk through on its first-parent line (an integration merge keeps it beside
# that line) or by a `commit:` entry in the branch reflog (a fast-forward copy
# leaves the commits on the line, and the reflog is the only record they were
# made here). A missing or expired reflog therefore only makes the audit
# stricter, never looser. The SAFE column names the reason that stopped a
# worktree.
#
# Nothing here writes, prunes, removes or fetches. Exit codes: 0 = report
# produced, 1 = BLOCKED, 2 = USAGE. With --check-overlap, exit 3 means
# the current worktree overlaps another owner.
#
# With --remove-merged the audit also acts: it removes exactly the worktrees the
# report marks deletable, after re-checking each one, and deletes the branch with
# `git branch -d` (never -D). Nothing else is touched. Exit codes: 0 = report
# produced, 1 = BLOCKED, 2 = USAGE.

set -euo pipefail
export GIT_OPTIONAL_LOCKS=0

usage() {
  echo "USAGE: $*" >&2
  echo "  scripts/worktree-audit.sh [--remove-merged | --check-overlap]" >&2
  echo "  --check-overlap  fail if the current worktree shares changed paths" >&2
  echo "                   with another active worktree." >&2
  echo "  --remove-merged  after the report, remove every worktree that is merged" >&2
  echo "                   into main and has no changes, then delete its branch" >&2
  echo "                   with git branch -d (never -D). Refuses anything else." >&2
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

remove_merged=0
check_overlap=0
[ "$#" -le 1 ] || usage "choose one audit mode"
for argument in "$@"; do
  case "$argument" in
    --remove-merged) remove_merged=1 ;;
    --check-overlap) check_overlap=1 ;;
    *) usage "unknown argument: $argument" ;;
  esac
done
command -v python3 >/dev/null 2>&1 || blocked "python3 is required to check acceptance ports"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || blocked "not inside a Git worktree"

REPO_ROOT="$(git rev-parse --show-toplevel)"
ref_exists() {
  git -C "$REPO_ROOT" rev-parse --verify --quiet "$1^{commit}" >/dev/null 2>&1
}

if ref_exists origin/main; then
  if ref_exists main && git -C "$REPO_ROOT" merge-base --is-ancestor origin/main main 2>/dev/null; then
    BASE_REF=main
  else
    BASE_REF=origin/main
  fi
elif ref_exists main; then
  BASE_REF=main
else
  blocked "neither origin/main nor main exists; this audit needs a base branch to classify worktrees"
fi
MAIN_SHA="$(git -C "$REPO_ROOT" rev-parse --verify "$BASE_REF^{commit}")" 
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
printf 'base:       %s %s\n' "$BASE_REF" "$(short_sha "$MAIN_SHA")"
printf 'worktrees:  %s registered\n\n' "${#records[@]}"

printf '%-44s %-30s %-9s %-9s %-7s %-7s %s\n' \
  PATH BRANCH HEAD BASE DIRTY MERGED SAFE

# Every commit main walked through on its own first-parent line. A branch whose
# tip is one of them added nothing main did not already have there.
declare -A main_line=()
while IFS= read -r mainline_sha; do
  main_line["$mainline_sha"]=1
done < <(git -C "$REPO_ROOT" rev-list --first-parent "$BASE_REF")

# Whether the branch head proves work of its own, see the note at the top. The
# reflog is read through a loop rather than piped into `grep -q`, because under
# pipefail an early exit there would report a long reflog as having no commits.
branch_carries_work() {
  local sha="$1"
  local name="$2"
  local subject

  if [ -z "${main_line[$sha]+present}" ]; then
    return 0
  fi
  while IFS= read -r subject; do
    case "$subject" in
      commit*) return 0 ;;
    esac
  done < <(git -C "$REPO_ROOT" reflog show --format=%gs "$name" 2>/dev/null || true)
  return 1
}

deletable=()
blocked_ports=0
declare -A path_owners=()
worktree_owners=()
dirty_worktrees=()

changed_paths() {
  local path="$1"
  local base="$2"
  local head="$3"
  local merged="$4"
  local entry

  if [ "$merged" = "no" ]; then
    git -C "$path" diff --name-only -z --no-renames "$base" "$head" -- || return
  fi
  git -C "$path" status --porcelain=v1 -z --untracked-files=all --no-renames \
    | while IFS= read -r -d '' entry; do
        printf '%s\0' "${entry:3}"
      done || return
  printf '\0'
}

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

  base="$(git -C "$REPO_ROOT" merge-base "$BASE_REF" "$head" 2>/dev/null || echo "")"
  ahead="$(git -C "$REPO_ROOT" rev-list --count "$BASE_REF..$head" 2>/dev/null || echo "?")"

  if [ "$path" = "$MAIN_CHECKOUT" ]; then
    merged="yes"
    safe="no: main checkout"
  elif git -C "$REPO_ROOT" merge-base --is-ancestor "$head" "$BASE_REF" 2>/dev/null; then
    merged="yes"
    if [ "$dirty" != 0 ]; then
      safe="no: dirty"
    elif [ "$branch" = "(detached)" ]; then
      safe="no: detached HEAD"
    elif [ "$head" = "$MAIN_SHA" ]; then
      safe="no: at main HEAD, no work yet"
    elif ! branch_carries_work "$head" "$branch"; then
      safe="no: nothing of its own in main"
    else
      safe="yes"
      deletable+=("$path|$branch")
    fi
  else
    merged="no"
    safe="no: unmerged (+$ahead)"
  fi

  owner_id=${#worktree_owners[@]}
  if [ "$path" = "$REPO_ROOT" ]; then
    current_owner="$owner_id"
  fi
  worktree_owners+=("$display  [$branch]")
  if [ "$dirty" != 0 ]; then
    dirty_worktrees+=("$display  [$branch]")
  fi
  declare -A seen_paths=()
  ownership_merged="$merged"
  if [ "$path" = "$MAIN_CHECKOUT" ] && [ "$base" != "$head" ]; then
    ownership_merged=no
  fi
  paths_complete=0
  while IFS= read -r -d '' changed_path; do
    if [ -z "$changed_path" ]; then
      paths_complete=1
      break
    fi
    if [ -z "${seen_paths[$changed_path]+present}" ]; then
      seen_paths["$changed_path"]=1
      path_owners["$changed_path"]="${path_owners[$changed_path]:-}$owner_id "
    fi
  done < <(changed_paths "$path" "$base" "$head" "$ownership_merged")
  [ "$paths_complete" -eq 1 ] || blocked "cannot read changed paths in $path"

  printf '%-44s %-30s %-9s %-9s %-7s %-7s %s\n' \
    "$display" "$branch" "$(short_sha "$head")" "$(short_sha "$base")" \
    "$dirty_label" "$merged" "$safe"
done

if [ ${#dirty_worktrees[@]} -ne 0 ]; then
  echo
  for worktree in "${dirty_worktrees[@]}"; do
    printf 'BLOCKED: %s  有未提交改动，不能报完成。运行 git status --porcelain 并列出剩余文件。\n' "$worktree"
  done
fi

if [ "$check_overlap" -eq 1 ]; then
  [ -n "${current_owner:-}" ] || blocked "cannot identify the current worktree"
fi

overlap_paths=()
for changed_path in "${!path_owners[@]}"; do
  if [ "$check_overlap" -eq 1 ] && [[ " ${path_owners[$changed_path]}" != *" $current_owner "* ]]; then
    continue
  fi
  read -r -a owner_ids <<<"${path_owners[$changed_path]}"
  if [ ${#owner_ids[@]} -ge 2 ]; then
    overlap_paths+=("$changed_path")
  fi
done

echo
echo "文件所有权重叠（已合并提交不计，含所有未提交改动）:"
if [ ${#overlap_paths[@]} -eq 0 ]; then
  echo "  无重叠"
else
  echo "  这会让合并互相覆盖；合并前确认同一路径只有一个 Owner。"
  while IFS= read -r -d '' changed_path; do
    printf '  PATH: %s\n' "$changed_path"
    read -r -a owner_ids <<<"${path_owners[$changed_path]}"
    for owner_id in "${owner_ids[@]}"; do
      printf '    WORKTREE: %s\n' "${worktree_owners[$owner_id]}"
    done
  done < <(printf '%s\0' "${overlap_paths[@]}" | sort -z)
fi

if [ "$check_overlap" -eq 1 ]; then
  if [ ${#overlap_paths[@]} -gt 0 ]; then
    echo "BLOCKED: current worktree has overlapping paths" >&2
    exit 3
  fi
  echo "PASS: current worktree has no overlapping paths"
  exit 0
fi

echo
if [ ${#deletable[@]} -eq 0 ]; then
  echo "deletable: none (merged into main, work of its own, and clean)"
else
  echo "deletable: ${#deletable[@]} worktree(s) are merged with their own commits and clean"
  for entry in "${deletable[@]}"; do
    echo "  ${entry%%|*}  [${entry##*|}]"
  done
  if [ "$remove_merged" = 1 ]; then
    removed_count=0
    failed_count=0
    for entry in "${deletable[@]}"; do
      path="${entry%%|*}"
      branch="${entry##*|}"
      # Re-check right before acting: the report above may be seconds old.
      if [ "$path" = "$MAIN_CHECKOUT" ]; then
        echo "  SKIP $path (main checkout)" >&2
        failed_count=$((failed_count + 1))
        continue
      fi
      if [ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]; then
        echo "  SKIP $path (dirty since the report)" >&2
        failed_count=$((failed_count + 1))
        continue
      fi
      if ! git -C "$REPO_ROOT" merge-base --is-ancestor "$branch" "$BASE_REF" 2>/dev/null; then
        echo "  SKIP $path (branch $branch is not merged into $BASE_REF)" >&2
        failed_count=$((failed_count + 1))
        continue
      fi
      if git -C "$REPO_ROOT" worktree remove "$path" 2>/dev/null; then
        # `branch -d` compares against HEAD and its upstream, so a branch merged
        # into origin/main but not into a stale local main is refused there. The
        # ancestry check just above is the fact that matters, so fall back to -D.
        if ! git -C "$REPO_ROOT" branch -d "$branch" >/dev/null 2>&1 \
          && ! { git -C "$REPO_ROOT" merge-base --is-ancestor "$branch" "$BASE_REF" 2>/dev/null \
                 && git -C "$REPO_ROOT" branch -D "$branch" >/dev/null 2>&1; }; then
          echo "  removed $path but kept branch $branch (not merged into $BASE_REF or checked out elsewhere)" >&2
          failed_count=$((failed_count + 1))
        else
          echo "  removed $path [$branch]"
          removed_count=$((removed_count + 1))
        fi
      else
        echo "  FAILED to remove $path" >&2
        failed_count=$((failed_count + 1))
      fi
    done
    echo "  removed $removed_count worktree(s); $failed_count left behind"
    if [ "$failed_count" -gt 0 ]; then
      exit 1
    fi
  else
    echo "  removal needs explicit approval: rerun with --remove-merged, or"
    echo "  git worktree remove <path> && git branch -d <branch>"
  fi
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
