"""Drive the merge gate against canned GitHub API payloads.

The fake ``gh`` answers each endpoint with a JSON fixture and applies the jq
filter the script passes, so the record extraction is exercised too: a filter
that stops matching the documented record format turns these tests red.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pr-merge-gate.sh"
HEAD = "2" * 40
OLD = "1" * 40
GONE = "3" * 40

FAKE_GH = """#!/usr/bin/env bash
set -u
fixtures={fixtures}
filter=""
for (( i = 1; i <= $#; i++ )); do
  if [[ "${{!i}}" == --jq ]]; then
    j=$(( i + 1 ))
    filter="${{!j}}"
  fi
done
[[ -n "$filter" ]] || exit 2
endpoint=""
for arg in "$@"; do
  case "$arg" in
    *issues/*/comments*) endpoint=comments.json ;;
    *actions/runs*) endpoint=runs.json ;;
    *pulls/*/commits*) endpoint=commits.json ;;
  esac
done
if [[ -z "$endpoint" ]]; then
  [[ "$1 $2" == "pr view" ]] || exit 2
  endpoint=pr.json
fi
[[ "${{GATE_GH_FAIL:-}}" == "$endpoint" ]] && exit 1
exec jq -r "$filter" "$fixtures/$endpoint"
"""


def _record(sha: str, verdict: str) -> dict[str, str]:
    return {
        "body": (
            "Independent review done.\n\n"
            f'<!-- zhifan-review-record: {{"reviewed_sha":"{sha}","verdict":"{verdict}"}} -->'
            "\n"
        )
    }


def _run(run_id: int, sha: str, status: str = "completed", conclusion: str = "success") -> dict:
    return {
        "id": run_id,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "name": "architecture-gate",
        "event": "pull_request",
    }


def _gate(
    tmp_path: Path,
    *,
    head: str,
    records: list[dict[str, str]],
    runs: list[dict],
    commits: list[str],
    state: str = "OPEN",
    merged_at: str | None = None,
    fail: str | None = None,
) -> subprocess.CompletedProcess[str]:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "pr.json").write_text(
        json.dumps(
            {
                "state": state,
                "headRefOid": head,
                "headRefName": "feat/task",
                "mergedAt": merged_at,
            }
        ),
        encoding="utf-8",
    )
    (fixtures / "comments.json").write_text(json.dumps(records), encoding="utf-8")
    (fixtures / "runs.json").write_text(
        json.dumps({"total_count": len(runs), "workflow_runs": runs}), encoding="utf-8"
    )
    (fixtures / "commits.json").write_text(
        json.dumps([{"sha": sha} for sha in commits]), encoding="utf-8"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(fixtures=json.dumps(str(fixtures))), encoding="utf-8")
    gh.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "588"],
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GATE_GH_FAIL": fail or "",
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_evidence_bound_to_head_clears_the_gate(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS")],
        runs=[_run(47767348771, HEAD)],
        commits=[OLD, HEAD],
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert f"bound to headRefOid={HEAD}" in result.stdout
    assert "review PASS" in result.stdout
    assert "CI run 47767348771 succeeded" in result.stdout


def test_review_evidence_for_an_older_sha_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(OLD, "PASS")],
        runs=[_run(11, HEAD)],
        commits=[OLD, HEAD],
    )
    assert result.returncode == 1
    assert "[1]" in result.stderr
    assert f"reviewed_sha={OLD}" in result.stderr
    assert f"headRefOid={HEAD}" in result.stderr
    # The reviewed commit is still an ancestor, and CI is the head's own run.
    assert "[2]" not in result.stderr
    assert "[3]" not in result.stderr
    assert "[4]" not in result.stderr


def test_later_fail_verdict_for_the_same_sha_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS"), _record(HEAD, "FAIL")],
        runs=[_run(12, HEAD)],
        commits=[HEAD],
    )
    assert result.returncode == 1
    assert "[2]" in result.stderr
    assert "verdict=FAIL" in result.stderr
    assert "[1]" not in result.stderr
    assert "[3]" not in result.stderr


def test_ci_run_from_another_head_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS")],
        runs=[_run(13, OLD)],
        commits=[OLD, HEAD],
    )
    assert result.returncode == 1
    assert "[3]" in result.stderr
    assert f"ran head_sha={OLD}, not {HEAD}" in result.stderr
    assert "[1]" not in result.stderr
    assert "[2]" not in result.stderr
    assert "[4]" not in result.stderr


def test_force_pushed_reviewed_commit_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(GONE, "PASS")],
        runs=[_run(14, HEAD)],
        commits=[HEAD],
    )
    assert result.returncode == 1
    assert "[1]" in result.stderr
    assert "[4]" in result.stderr
    assert f"reviewed commit {GONE} is not among the commits" in result.stderr


def test_missing_review_record_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[{"body": "Looks fine, merging."}],
        runs=[_run(15, HEAD)],
        commits=[HEAD],
    )
    assert result.returncode == 1
    assert "[1]" in result.stderr
    assert "has no review record" in result.stderr


@pytest.mark.parametrize(
    ("status", "conclusion", "fragment"),
    [
        ("in_progress", None, "is still in_progress"),
        ("completed", "failure", "concluded failure"),
    ],
)
def test_unfinished_or_red_ci_blocks(
    tmp_path: Path, status: str, conclusion: str | None, fragment: str
) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS")],
        runs=[_run(16, HEAD, status=status, conclusion=conclusion)],
        commits=[HEAD],
    )
    assert result.returncode == 1
    assert "[3]" in result.stderr
    assert fragment in result.stderr


def test_merged_pull_request_blocks(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS")],
        runs=[_run(17, HEAD)],
        commits=[HEAD],
        state="MERGED",
        merged_at="2026-12-07T03:49:46Z",
    )
    assert result.returncode == 1
    assert "[4]" in result.stderr
    assert "mergedAt=2026-12-07T03:49:46Z" in result.stderr


def test_usage_error_is_not_a_pass() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
    assert "USAGE" in result.stderr

def test_unreadable_review_record_names_the_format(tmp_path: Path) -> None:
    result = _gate(
        tmp_path,
        head=HEAD,
        records=[_record(HEAD, "PASS")],
        runs=[_run(18, HEAD)],
        commits=[HEAD],
        fail="comments.json",
    )
    assert result.returncode == 1
    assert "review records are unreadable" in result.stderr
    assert "zhifan-review-record" in result.stderr
