#!/usr/bin/env bash
# Reuse a warm worktree for a new task branch instead of creating another one.
#
# Why this exists: ``worktree-new.sh`` gives every ticket its own worktree *and
# its own dependency install*, so each new branch costs a fresh
# ``node_modules`` + Python venv (about 460 MB and a slow first test run) and an
# extra ``target/`` directory. Measured on this repo: ten finished trees held
# ~5 GB between them. Switching an existing tree to a new branch costs nothing,
# because the branch name is the only thing a task needs to be separate.
#
# When NOT to reuse: two agents must never share one worktree, and a tree that
# has uncommitted work belongs to the task that made it. Both are refused below
# rather than left to the caller to remember.
#
# Usage:
#   bash scripts/worktree-switch.sh <branch> <path> [--dry-run] [--force]
#
# <branch> is created from (or reset to) the freshly fetched origin/main, so the
# tree always starts from the same base ``worktree-new.sh`` would have used.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

blocked() {
    echo "BLOCKED: $*" >&2
    exit 1
}

usage() {
    sed -n '2,25p' "${BASH_SOURCE[0]}" | sed -E 's/^# ?//'
    exit 2
}

BRANCH=""
TARGET=""
DRY_RUN=0
FORCE=0

while (($#)); do
    case "$1" in
        --dry-run) DRY_RUN=1; shift ;;
        --force) FORCE=1; shift ;;
        -h|--help) usage ;;
        -*) blocked "unknown option: $1" ;;
        *)
            if [[ -z "$BRANCH" ]]; then BRANCH="$1"
            elif [[ -z "$TARGET" ]]; then TARGET="$1"
            else blocked "unexpected argument: $1"
            fi
            shift
            ;;
    esac
done

[[ -n "$BRANCH" && -n "$TARGET" ]] || usage
[[ -d "$TARGET" ]] || blocked "$TARGET does not exist; use scripts/worktree-new.sh for a new tree"

TARGET="$(cd -- "$TARGET" && pwd -P)"
# The repo this tree belongs to, not the repo the script file happens to sit in:
# a worktree anywhere on disk resolves to its own checkout this way.
REPO_ROOT="$(cd -- "$TARGET" && git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" \
    || blocked "$TARGET is not inside a git checkout"
REPO_ROOT="$(dirname -- "$REPO_ROOT")"

# A path is only reusable if git already knows it as a worktree of this repo.
registered=0
while read -r line; do
    case "$line" in
        "worktree $TARGET") registered=1 ;;
    esac
done < <(git -C "$TARGET" worktree list --porcelain)
((registered)) || blocked "$TARGET is not a registered worktree of $REPO_ROOT"

[[ "$TARGET" != "$REPO_ROOT" ]] || blocked "that is the main checkout; never switch it"

# Uncommitted work belongs to whoever made it.
if [[ -n "$(git -C "$TARGET" status --porcelain)" ]]; then
    if ((FORCE)); then
        echo "WARN: $TARGET has uncommitted changes; --force was given, continuing" >&2
    else
        blocked "$TARGET has uncommitted changes; commit, stash, or pass --force"
    fi
fi

# Two agents in one tree is the one thing this script must never allow: they
# would commit each other's edits and fight over ports. Any live process whose
# working directory is inside the tree counts as an owner.
owners=""
while read -r pid; do
    [[ "$pid" == "$$" ]] && continue
    cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null || true)"
    case "$cwd" in
        "$TARGET"|"$TARGET"/*)
            owners+="  pid $pid: $(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-80)"$'\n'
            ;;
    esac
done < <(pgrep -f . 2>/dev/null || true)
if [[ -n "$owners" ]]; then
    if ((FORCE)); then
        echo "WARN: live processes still work in $TARGET; --force was given" >&2
        echo "$owners" >&2
    else
        blocked "live processes are working in $TARGET (finish or stop them first):
$owners"
    fi
fi

GIT_TERMINAL_PROMPT=0 git -C "$REPO_ROOT" fetch --no-tags origin \
    refs/heads/main:refs/remotes/origin/main \
    || blocked "cannot refresh origin/main"
BASE_SHA="$(git -C "$REPO_ROOT" rev-parse --verify 'refs/remotes/origin/main^{commit}')" \
    || blocked "fetched origin/main does not resolve to a commit"

if ((DRY_RUN)); then
    echo "would switch $TARGET to $BRANCH at $BASE_SHA (dependencies untouched)"
    exit 0
fi

git -C "$TARGET" checkout --quiet --no-track -B "$BRANCH" "$BASE_SHA" \
    || blocked "could not switch $TARGET to $BRANCH"

# The whole point is skipping the install, so say whether that is actually true
# instead of leaving a missing venv to fail at request time.
missing=()
[[ -d "$TARGET/frontend/node_modules" ]] || missing+=("frontend/node_modules")
[[ -d "$TARGET/backend/.venv" ]] || missing+=("backend/.venv")
if ((${#missing[@]})); then
    echo "note: dependencies are missing (${missing[*]}); run:"
    echo "  bash $(printf '%q' "$SCRIPT_DIR/worktree-install.sh") $TARGET"
else
    echo "dependencies: reusable (no install)"
fi

echo
echo "branch=$BRANCH"
echo "base_sha=$BASE_SHA"
echo "worktree=$TARGET"
