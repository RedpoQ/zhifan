"""Exercise the PR health command against GitHub CLI snapshots.

The fake ``gh`` handles the two calls the script makes -- the mergeability
snapshot and the raw body -- and it refuses any ``--json`` field list or ``--jq``
program it does not expect, so a script that stops asking for ``body``, or asks
for it with a different program, fails the test instead of passing quietly.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pr-health.sh"

FAKE_GH = """#!/bin/bash
set -euo pipefail
[[ "$1 $2 $3" == "pr view 245" ]] || exit 2
shift 3
fields=""
program=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --json) fields="$2"; shift 2 ;;
    --jq) program="$2"; shift 2 ;;
    *) exit 2 ;;
  esac
done
if [[ "$fields" == "state,baseRefName,mergeable,statusCheckRollup" && "$program" == '[.state, .baseRefName, .mergeable, (.statusCheckRollup | length)] | @tsv' ]]; then
  printf '%s\\n' "$GH_SNAPSHOT"
  exit 0
fi
if [[ "$fields" == "body" && "$program" == '.body // ""' ]]; then
  printf '%s' "$GH_BODY"
  exit 0
fi
exit 2
"""


@pytest.mark.parametrize(
    ("snapshot", "body", "code", "message"),
    [
        ("OPEN\tmain\tCONFLICTING\t0", "why and how", 1, "CONFLICTING. Merge main into the PR branch"),
        ("OPEN\tmain\tCONFLICTING\t5", "why and how", 1, "CONFLICTING. Merge main into the PR branch"),
        ("OPEN\tmain\tMERGEABLE\t0", "why and how", 1, "has no checks reported"),
        ("OPEN\tmain\tUNKNOWN\t0", "why and how", 1, "health is unresolved"),
        ("MERGED\tmain\tUNKNOWN\t5", "why and how", 1, "is not open"),
        ("OPEN\tmain\tMERGEABLE\t5", "why and how", 0, "Run gh pr checks 245 to verify the conclusions"),
        # An empty body is a candidate with no statement of why or how it was
        # verified; #572 merged that way on 2026-12-06.
        ("OPEN\tmain\tMERGEABLE\t5", "", 1, "has an empty body"),
        # Whitespace is empty too. The script trims in the shell, so a body made
        # only of spaces, tabs and newlines must reach the same branch.
        ("OPEN\tmain\tMERGEABLE\t5", "  \t\n  ", 1, "has an empty body"),
    ],
)
def test_pr_health(tmp_path: Path, snapshot: str, body: str, code: int, message: str) -> None:
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    result = subprocess.run(
        ["bash", str(SCRIPT), "245"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GH_SNAPSHOT": snapshot,
            "GH_BODY": body,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == code, result.stderr
    assert message in (result.stderr if code else result.stdout)


def test_pr_health_blocks_when_the_health_snapshot_cannot_be_read(tmp_path: Path) -> None:
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    result = subprocess.run(
        ["bash", str(SCRIPT), "245"],
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "health is unavailable" in result.stderr


def test_pr_health_blocks_when_only_the_body_call_fails(tmp_path: Path) -> None:
    """The snapshot succeeds and the body call fails; the body branch must speak.

    Without this case the "body is unavailable" branch is never reached: a fake
    `gh` that fails outright stops at the snapshot, which is a different message.
    """
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/bash\n"
        # gh pr view <pr> --json body --jq ... : the body call is the one with
        # --json in $4. Failing here and nowhere else reaches the body branch.
        'if [[ "${4:-}" == "--json" && "${5:-}" == "body" ]]; then exit 1; fi\n'
        "printf 'OPEN\\tmain\\tMERGEABLE\\t5\\n'\n",
        encoding="utf-8",
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    result = subprocess.run(
        ["bash", str(SCRIPT), "245"],
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "body is unavailable" in result.stderr


def test_pr_health_accepts_a_body_with_leading_and_trailing_blank_lines(tmp_path: Path) -> None:
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    result = subprocess.run(
        ["bash", str(SCRIPT), "245"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GH_SNAPSHOT": "OPEN\tmain\tMERGEABLE\t5",
            "GH_BODY": "\n\n  why and how  \n\n",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
