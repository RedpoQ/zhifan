#!/usr/bin/env bash
# Open a main-targeted PR only after checking local worktree ownership.
set -euo pipefail

usage() {
  echo 'USAGE: bash scripts/worktree-open-pr.sh [--check-only] <title> <body-file>' >&2
  exit 2
}

check_only=0
if [[ ${1:-} == --check-only ]]; then
  check_only=1
  shift
fi
[[ $# -eq 2 && -n "$1" && -f "$2" && -r "$2" ]] || usage

root="$(git rev-parse --show-toplevel)"
branch="$(git symbolic-ref --quiet --short HEAD)"
[[ "$branch" != main ]] || usage

mkdir -p "$root/.logs"
body="$(mktemp "$root/.logs/pr-body.XXXXXX")"
trap 'rm -f -- "$body"' EXIT
cp -- "$2" "$body"

audit_status=0
bash "$(dirname -- "${BASH_SOURCE[0]}")/worktree-audit.sh" --check-overlap || audit_status=$?
case "$audit_status" in
  0) ;;
  3)
    if ! grep -Eq '^Worktree overlap waiver:[[:blank:]]+[^[:space:]]' "$body"; then
      echo 'BLOCKED: resolve the overlap or record "Worktree overlap waiver: <reason>" in the PR body.' >&2
      exit 3
    fi
    echo 'PASS: overlap waiver recorded in the PR body'
    ;;
  *) exit "$audit_status" ;;
esac

if [[ "$check_only" -eq 0 ]]; then
  gh pr create --base main --head "$branch" --title "$1" --body-file "$body"
fi
