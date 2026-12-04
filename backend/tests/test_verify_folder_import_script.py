"""The folder-import driver must stay runnable and must keep proving idempotency."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify-folder-import.py"


def test_help_lists_the_flags_the_acceptance_uses() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    for flag in ("--directory", "--no-organize-units", "--expect-materials", "--keep"):
        assert flag in result.stdout


def test_a_missing_directory_is_a_blocker_not_a_traceback(tmp_path: Path) -> None:
    missing = tmp_path / "not-a-directory"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--directory", str(missing)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "BLOCKED" in result.stderr + result.stdout
    assert "directory not found" in result.stderr + result.stdout


def test_the_driver_states_the_idempotency_checks_it_runs() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    # The acceptance for #424 needs a second identical request, not just one import.
    assert '"a repeated import creates nothing"' in source
    assert '"the material list did not grow"' in source
    # One note is one material: the driver compares the note count with the
    # material count instead of trusting the response alone.
    assert "every note produced exactly one result" in source
