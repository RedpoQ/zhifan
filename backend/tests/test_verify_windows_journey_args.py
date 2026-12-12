"""Lock the wrapper's argument shape: journeys first, driver switches after.

`verify-windows.ps1` takes `-Journey` as a string array and splits it on commas
itself, because `-File` hands PowerShell a literal argv: a comma-separated list
arrives as one string, and repeating `-Journey` is "parameter specified more than
once". One call therefore carries every journey — which is also what keeps them
on one stage, one data root and one app.

The wrapper stops collecting journeys at the first `-Switch`: `-RuntimeFrom
'C:\...\runtime'` is a switch *and its value*, and guessing mid-list would eat
the path as a journey name. These tests read the wrapper's own dry-run output, so
a rewrite that loses either rule fails here instead of at the next Windows run.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[2] / "desktop" / "scripts" / "verify-windows.sh"


def plan(*arguments: str) -> list[str]:
    result = subprocess.run(
        ["sh", str(WRAPPER), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "VERIFY_WINDOWS_DRYRUN": "1", "HOME": str(Path.home())},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_one_journey_uses_the_file_shape() -> None:
    argv = plan("acceptance")

    assert "-File" in argv
    assert "-Command" not in argv
    assert argv[argv.index("-Journey") + 1] == "acceptance"


def test_many_journeys_share_one_call_and_one_stage() -> None:
    argv = plan("business", "acceptance")

    assert argv.count("-File") == 1
    assert argv[argv.index("-Journey") + 1] == "business,acceptance"


def test_no_journey_runs_the_driver_default() -> None:
    argv = plan()

    assert "-File" in argv
    assert "-Journey" not in argv


def test_driver_switches_follow_the_journeys() -> None:
    assert "-ReuseBuild" in plan("acceptance", "-ReuseBuild")
    assert "-ReuseBuild" in plan("business", "acceptance", "-ReuseBuild")


def test_a_switch_value_is_not_a_journey() -> None:
    runtime = "C:\\Users\\someone\\AppData\\Local\\Programs\\知返\\runtime"

    argv = plan("practice", "-RuntimeFrom", runtime)

    assert argv[argv.index("-Journey") + 1] == "practice"
    assert argv[argv.index("-RuntimeFrom") + 1] == runtime
    assert argv.count("-Journey") == 1
