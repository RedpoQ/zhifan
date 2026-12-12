"""Lock the wrapper's argument shape: one journey per `-File` call, many per `-Command`.

`verify-windows.ps1` declares `[ValidateSet(...)] [string[]]$Journey`. Under
`-File` PowerShell receives a literal argv, so a comma-separated list reaches
ValidateSet as one rejected string and a repeated `-Journey` is "parameter
specified more than once". A multi-journey call therefore has to go through
`-Command`, where the comma does become the string array the parameter takes —
and that is also what keeps every journey on one stage, one data root and one
app. These tests read the wrapper's own dry-run output, so a rewrite that loses
that distinction fails here instead of at the next Windows run.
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


def test_many_journeys_share_one_command_and_one_stage() -> None:
    argv = plan("business", "acceptance")

    assert "-Command" in argv
    assert "-File" not in argv
    command = argv[argv.index("-Command") + 1]
    assert "-Journey business,acceptance" in command


def test_no_journey_runs_the_driver_default() -> None:
    argv = plan()

    assert "-File" in argv
    assert "-Journey" not in argv


def test_driver_switches_survive_both_shapes() -> None:
    assert "-ReuseBuild" in plan("acceptance", "-ReuseBuild")

    command = plan("business", "acceptance", "-ReuseBuild")
    assert "-ReuseBuild" in command[command.index("-Command") + 1]


def test_all_cannot_be_listed_with_another_journey() -> None:
    result = subprocess.run(
        ["sh", str(WRAPPER), "all", "business"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "VERIFY_WINDOWS_DRYRUN": "1", "HOME": str(Path.home())},
    )

    assert result.returncode == 2
    assert "already means every journey" in result.stderr
