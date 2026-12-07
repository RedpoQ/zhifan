#!/usr/bin/env bash
# Decide whether a pull request's merge evidence is bound to its current head.
#
# The four conditions are the ones docs/GIT_WORKFLOW.md states in prose. This
# script is their only mechanical reader; it names every condition that fails
# instead of stopping at the first, so one rerun tells the whole story.
#
# The review record is a PR comment, never a file committed in the branch: a
# record inside the branch is a commit, and writing it would change the head it
# claims to describe. docs/GIT_WORKFLOW.md owns the record format.
set -euo pipefail

if [[ $# -ne 1 || ! ${1:-} =~ ^[1-9][0-9]*$ ]]; then
  echo "USAGE: bash scripts/pr-merge-gate.sh <pr-number>" >&2
  exit 2
fi

pr="$1"

# gh's jq extracts the record, so this script never parses JSON by hand.
# Comments come back in posting order, so the last line is the newest record.
record_filter='.[] | select(.body | contains("<!-- zhifan-review-record:")) | .body | capture("zhifan-review-record:[[:space:]]*(?<record>\\{[^}]*\\})") | .record | fromjson | [.reviewed_sha, .verdict] | @tsv'

unavailable() {
  echo "BLOCKED: PR #$pr $1. Check gh authentication and retry." >&2
  exit 1
}

if ! facts="$(gh pr view "$pr" --json state,headRefOid,headRefName,mergedAt \
  --jq '[.state, .headRefOid, .headRefName, (.mergedAt // "-")] | @tsv')"; then
  unavailable "facts are unavailable"
fi
IFS=$'\t' read -r state head branch merged <<< "$facts"
[[ -n "${head:-}" && -n "${branch:-}" ]] || unavailable "facts are incomplete"

if ! records="$(gh api --paginate "repos/:owner/:repo/issues/$pr/comments" --jq "$record_filter")"; then
  echo "BLOCKED: PR #$pr review records are unreadable. Every record comment must carry one line of flat JSON: <!-- zhifan-review-record: {\"reviewed_sha\":\"<40-hex>\",\"verdict\":\"PASS\"} -->. Fix or delete the broken comment, then rerun." >&2
  exit 1
fi
if ! runs="$(gh api "repos/:owner/:repo/actions/runs?branch=$branch&event=pull_request&per_page=10" \
  --jq '.workflow_runs[] | [.id, .head_sha, .status, (.conclusion // "-")] | @tsv')"; then
  unavailable "CI runs are unavailable"
fi
if ! commits="$(gh api --paginate "repos/:owner/:repo/pulls/$pr/commits" --jq '.[].sha')"; then
  unavailable "the candidate commits are unavailable"
fi

unmet=()
record=""
verdict=""
while IFS=$'\t' read -r sha value; do
  [[ -n "$sha" ]] || continue
  record="$sha"
  verdict="$value"
done <<< "$records"

if [[ -z "$record" ]]; then
  unmet+=("[1] review evidence bound to the candidate head: PR #$pr has no review record. Review $head, then post one comment containing <!-- zhifan-review-record: {\"reviewed_sha\":\"$head\",\"verdict\":\"PASS\"} -->.")
elif [[ "$record" != "$head" ]]; then
  unmet+=("[1] review evidence bound to the candidate head: the newest review record covers reviewed_sha=$record, but headRefOid=$head. Review $head and post a new record; an older sha never clears a newer head.")
elif [[ "$verdict" != PASS ]]; then
  unmet+=("[2] review verdict PASS: the record for $head carries verdict=${verdict:-<none>}. Fix what the review rejected, then post a PASS record for the head that contains the fix.")
fi

newest_run="${runs%%$'\n'*}"
if [[ -z "$newest_run" ]]; then
  unmet+=("[3] CI belongs to the candidate head: no pull_request workflow run exists for branch $branch. Push $head or start the workflow, then rerun.")
else
  IFS=$'\t' read -r run_id run_sha run_status run_conclusion <<< "$newest_run"
  if [[ "$run_sha" != "$head" ]]; then
    unmet+=("[3] CI belongs to the candidate head: the newest pull_request run $run_id ran head_sha=$run_sha, not $head. Wait for the run triggered by $head; do not read another head's green.")
  elif [[ "$run_status" != completed ]]; then
    unmet+=("[3] CI belongs to the candidate head: run $run_id for $head is still $run_status. Rerun when it completes.")
  elif [[ "$run_conclusion" != success ]]; then
    unmet+=("[3] CI belongs to the candidate head: run $run_id for $head concluded $run_conclusion. Fix the failure and push; a red run at the same sha is not evidence.")
  fi
fi

if [[ "$state" != OPEN || "$merged" != "-" ]]; then
  unmet+=("[4] order: PR #$pr is $state with mergedAt=$merged. The gate only clears an open pull request; do not merge or re-merge under this evidence.")
fi
if [[ -n "$record" ]] && ! grep -qxF -- "$record" <<< "$commits"; then
  unmet+=("[4] order: the reviewed commit $record is not among the commits of PR #$pr, so it was force-pushed away and its review covers no candidate commit. Review $head again.")
fi

if (( ${#unmet[@]} )); then
  {
    echo "BLOCKED: PR #$pr merge evidence is not bound to headRefOid=$head."
    echo "Unmet conditions:"
    printf '  %s\n' "${unmet[@]}"
  } >&2
  exit 1
fi

echo "PR #$pr merge evidence is bound to headRefOid=$head: review PASS, the reviewed commit is still in the candidate, and CI run $run_id succeeded. Merge only with explicit authorization."
