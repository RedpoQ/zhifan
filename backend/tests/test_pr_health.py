"""Exercise the PR health command against GitHub CLI snapshots."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pr-health.sh"


@pytest.mark.parametrize(
    ("snapshot", "code", "message"),
    [
        ("OPEN\tmain\tCONFLICTING\t0", 1, "CONFLICTING. Merge main into the PR branch"),
        ("OPEN\tmain\tCONFLICTING\t5", 1, "CONFLICTING. Merge main into the PR branch"),
        ("OPEN\tmain\tMERGEABLE\t0", 1, "has no checks reported"),
        ("OPEN\tmain\tUNKNOWN\t0", 1, "health is unresolved"),
        ("MERGED\tmain\tUNKNOWN\t5", 1, "is not open"),
        ("OPEN\tmain\tMERGEABLE\t5", 0, "Run gh pr checks 245 to verify the conclusions"),
    ],
)
def test_pr_health(tmp_path: Path, snapshot: str, code: int, message: str) -> None:
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/bash\n'
        '[[ "$1 $2 $3 $4 $5 $6" == "pr view 245 --json state,baseRefName,mergeable,statusCheckRollup --jq" ]] || exit 2\n'
        'printf "%s\\n" "$GH_SNAPSHOT"\n',
        encoding="utf-8",
    )
    gh.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT), "245"],
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "GH_SNAPSHOT": snapshot},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == code
    assert message in (result.stderr if code else result.stdout)
