#!/usr/bin/env bash
# Create a new task branch from a freshly fetched origin/main and install its own dependencies.
#
#   scripts/worktree-new.sh <branch> <worktree-dir>
#
# If dependency setup fails, rerun the installer from this checkout against
# the target worktree after fixing the reported error.
#
# Exit codes: 0 = worktree created, 1 = BLOCKED, 2 = USAGE.

set -euo pipefail

usage() {
  echo "USAGE: $*" >&2
  echo "  scripts/worktree-new.sh <branch> <worktree-dir>" >&2
  exit 2
}

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

# Free means "bindable on loopback now". SO_REUSEADDR keeps a socket in
# TIME_WAIT from reading as busy, so a released acceptance port is usable again.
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

[ $# -eq 2 ] || usage "expected exactly two arguments, got $#"
BRANCH="$1"
TARGET_ARG="$2"

[ -n "$BRANCH" ] || usage "branch must not be empty"
[ -n "$TARGET_ARG" ] || usage "worktree directory must not be empty"
case "$BRANCH" in
  -*|*' '*|*$'\t'*|*$'\n'*) usage "invalid branch name: $BRANCH" ;;
  main|master|HEAD) blocked "branch '$BRANCH' is not a task branch; run scripts/worktree-audit.sh instead" ;;
esac
git check-ref-format "refs/heads/$BRANCH" >/dev/null 2>&1 \
  && git check-ref-format --branch "$BRANCH" >/dev/null 2>&1 \
  || usage "not a valid Git branch name: $BRANCH"

command -v python3 >/dev/null 2>&1 || blocked "python3 is required to check acceptance ports"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || blocked "not inside a Git worktree"

REPO_ROOT="$(git rev-parse --show-toplevel)"
MAIN_CHECKOUT="$(git -C "$REPO_ROOT" worktree list --porcelain | sed -n '1s/^worktree //p')"
[ -n "$MAIN_CHECKOUT" ] || blocked "cannot identify the main checkout from git worktree list"

case "$TARGET_ARG" in
  /*) TARGET="$TARGET_ARG" ;;
  *) TARGET="$PWD/$TARGET_ARG" ;;
esac
TARGET="${TARGET%/}"
[ -n "$TARGET" ] || usage "worktree directory resolves to '/'"

if git -C "$REPO_ROOT" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  blocked "branch '$BRANCH' already exists; pick a new name or use git worktree add explicitly"
fi
[[ ! -e "$TARGET" && ! -L "$TARGET" ]] \
  || blocked "$TARGET already exists; this script never overwrites a directory"

GIT_TERMINAL_PROMPT=0 git -C "$REPO_ROOT" fetch --no-tags origin \
  refs/heads/main:refs/remotes/origin/main \
  || blocked "cannot refresh origin/main; no task branch or worktree was created"
BASE_SHA="$(git -C "$REPO_ROOT" rev-parse --verify 'refs/remotes/origin/main^{commit}')" \
  || blocked "fetched origin/main does not resolve to a commit"

echo "creating worktree"
echo "  branch=$BRANCH"
echo "  base_sha=$BASE_SHA"
echo "  path=$TARGET"
echo "  main_checkout=$MAIN_CHECKOUT"

git -C "$REPO_ROOT" worktree add --quiet --no-track -b "$BRANCH" "$TARGET" "$BASE_SHA" \
  || blocked "git worktree add failed for $TARGET"

INSTALLER="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/worktree-install.sh"
bash "$INSTALLER" "$TARGET" \
  || blocked "setup failed; retry with $(printf 'bash %q %q' "$INSTALLER" "$TARGET")"

# Browser acceptance binds one fixed origin pair, so 4173 is a serial resource:
# the backend CORS allowlist in the current scripts only accepts that UI port.
echo
echo "base_sha=$BASE_SHA"
echo "branch=$BRANCH"
echo "worktree=$TARGET"
if port_free 4173; then
  echo "acceptance: free now -> VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh"
  echo "  VERIFY_PORT=3187 VERIFY_UI_PORT=4173"
  if ! port_free 3187; then
    echo "  note: 3187 is busy; the default backend port is taken by another run"
  fi
else
  echo "acceptance: BLOCKED by port 4173, which another run holds."
  echo "  Browser acceptance is serial; wait for that run to finish instead of"
  echo "  picking a second UI port (only 4173 is in the backend CORS allowlist)."
  echo "  Non-browser work may use 18xxx, for example VERIFY_PORT=18187."
fi
echo
echo "next:"
echo "  cd $TARGET"
echo "  bash scripts/verify.sh changed --base $BASE_SHA --dry-run"
