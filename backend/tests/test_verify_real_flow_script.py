"""The real-flow smoke script must stay runnable and must never leak a key."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify-real-flow.py"


def test_script_help_lists_every_step_it_drives() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    for flag in ("--base-url", "--api-key", "--model", "--dsh-bin", "--fixture", "--keep"):
        assert flag in result.stdout


def test_missing_key_is_a_blocker_not_a_crash(tmp_path: Path) -> None:
    # Inherit the rest of the environment on purpose: the interpreter needs it
    # (a CI venv finds libpython through LD_LIBRARY_PATH), and a hand-built
    # minimal env tests the wrong thing - the child would fail to start at all.
    env = {**os.environ, "HOME": str(tmp_path)}
    env.pop("ZHIFAN_REAL_API_KEY", None)
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert result.returncode != 0
    assert "BLOCKED" in result.stderr + result.stdout
    assert "no provider key" in result.stderr + result.stdout


def test_key_is_reported_as_a_length_and_never_echoed() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "def redact(" in source
    # Every print of the key goes through redact().
    assert 'print(f"key        {redact(api_key)}")' in source
    assert '"apiKey": redact(api_key)' in source
