#!/usr/bin/env bash
# Check GitHub's mergeability and whether the PR has any check records.
set -euo pipefail

if [[ $# -ne 1 || ! ${1:-} =~ ^[1-9][0-9]*$ ]]; then
  echo "USAGE: bash scripts/pr-health.sh <pr-number>" >&2
  exit 2
fi

pr="$1"
if ! snapshot="$(gh pr view "$pr" --json state,baseRefName,mergeable,statusCheckRollup \
  --jq '[.state, .baseRefName, .mergeable, (.statusCheckRollup | length)] | @tsv')"; then
  echo "BLOCKED: PR #$pr health is unavailable. Check gh authentication and retry." >&2
  exit 1
fi
IFS=$'\t' read -r state base mergeable checks <<< "$snapshot"

if [[ "$state" != OPEN ]]; then
  echo "BLOCKED: PR #$pr is not open ($state)." >&2
  exit 1
fi
# A PR with an empty body has no statement of why the change exists or how it was
# verified. #572 merged with an empty body on 2026-12-06, which is why this is
# checked here: the body is part of the candidate, not decoration.
#
# A body made only of NBSP or zero-width characters is not caught: [[:space:]]
# follows the C.UTF-8 class, which has neither. That is a declared limit, not a
# silent pass: a body of nothing but invisible characters still says nothing, so
# treat any such hit as empty when you see one in review.
#
# The body is read raw and trimmed in the shell, not measured inside the jq
# program: a jq function cannot be exercised by the fake `gh` in
# tests/test_pr_health.py, so measuring it there would be asserted by nothing.
if ! body="$(gh pr view "$pr" --json body --jq '.body // ""')"; then
  echo "BLOCKED: PR #$pr body is unavailable. Check gh authentication and retry." >&2
  exit 1
fi
if [[ -z "${body//[[:space:]]/}" ]]; then
  echo "BLOCKED: PR #$pr has an empty body. Write why the change exists, what it delivers, and the real validation output before merging." >&2
  exit 1
fi
if [[ "$mergeable" == CONFLICTING ]]; then
  echo "BLOCKED: PR #$pr is CONFLICTING. Merge $base into the PR branch, resolve conflicts, push, then wait for CI." >&2
  exit 1
fi
if [[ "$mergeable" != MERGEABLE || ! "$checks" =~ ^[0-9]+$ ]]; then
  echo "BLOCKED: PR #$pr health is unresolved. Retry when GitHub has computed mergeability and check status." >&2
  exit 1
fi
if [[ "$checks" == 0 ]]; then
  echo "BLOCKED: PR #$pr has no checks reported. Check that the head contains $base, merge it if needed, then verify the workflow triggered for the current head." >&2
  exit 1
fi

echo "PR #$pr is MERGEABLE with $checks check record(s). Run gh pr checks $pr to verify the conclusions."
