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

import os
import subprocess
from pathlib import Path

import pytest

WRAPPER = Path(__file__).resolve().parents[2] / "desktop" / "scripts" / "verify-windows.sh"
WSL_POWER_SHELL = Path("/mnt/c/Program Files/PowerShell/7/pwsh.exe")


def plan(*arguments: str, home: Path | None = None) -> list[str]:
    result = subprocess.run(
        ["sh", str(WRAPPER), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": "/usr/bin:/bin",
            "VERIFY_WINDOWS_DRYRUN": "1",
            "HOME": str(home) if home is not None else str(Path.home()),
        },
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def _machine_power_shell() -> Path | None:
    """The candidate the wrapper still finds when a test points HOME elsewhere."""
    return WSL_POWER_SHELL if os.access(WSL_POWER_SHELL, os.X_OK) else None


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


def test_the_dry_run_needs_no_power_shell(tmp_path: Path) -> None:
    """The plan is available on hosts that carry no PowerShell at all.

    The argument-shape guard is the only check that reads this wrapper, and it
    runs on the Linux development and CI hosts. While the dry run demanded
    PowerShell first, that guard failed there for a reason unrelated to the
    argument shape it pins, so it could only be kept green by skipping it.
    ``home`` is an empty directory, which removes the wrapper's own candidate.
    """
    argv = plan("business", "acceptance", "-ReuseBuild", home=tmp_path)

    assert argv.count("-File") == 1
    assert argv[argv.index("-Journey") + 1] == "business,acceptance"
    assert "-ReuseBuild" in argv


@pytest.mark.skipif(
    _machine_power_shell() is not None,
    reason="this host provides PowerShell 7 at the machine-wide path, so the missing-environment refusal cannot be observed",
)
def test_a_run_that_executes_still_refuses_without_power_shell(tmp_path: Path) -> None:
    """Moving the dry run must not make a real run silently pretend to succeed.

    Nothing is printed and nothing is executed: the wrapper names the missing
    environment and exits non-zero, because only the plan is platform-free.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wslpath = bin_dir / "wslpath"
    wslpath.write_text("#!/bin/sh\nprintf '%s\\n' 'C:/repo/verify-windows.ps1'\n", encoding="utf-8")
    wslpath.chmod(0o755)
    result = subprocess.run(
        ["sh", str(WRAPPER), "acceptance"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )

    assert result.returncode == 1
    assert "PowerShell 7 not found" in result.stderr
    assert result.stdout == ""


def test_a_real_run_hands_power_shell_the_same_argv(tmp_path: Path) -> None:
    """Only the order changed: a run that executes still builds one driver call.

    A stand-in executable answers instead of PowerShell 7, so this holds on any
    host. It is the control for the dry run being moved: if reordering had also
    changed the real invocation, this would print a different argv.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wslpath = bin_dir / "wslpath"
    wslpath.write_text("#!/bin/sh\nprintf '%s\\n' 'C:/repo/verify-windows.ps1'\n", encoding="utf-8")
    wslpath.chmod(0o755)
    stand_in = tmp_path / ".local" / "bin" / "pwsh.exe"
    stand_in.parent.mkdir(parents=True)
    stand_in.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    stand_in.chmod(0o755)

    result = subprocess.run(
        ["sh", str(WRAPPER), "business", "acceptance", "-ReuseBuild"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )

    assert result.returncode == 0, result.stderr
    argv = result.stdout.splitlines()
    assert argv[:3] == ["-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert argv[argv.index("-File") + 1].endswith("verify-windows.ps1")
    assert argv[argv.index("-Journey") + 1] == "business,acceptance"
    assert argv[-1] == "-ReuseBuild"
    assert argv.count("-Journey") == 1
