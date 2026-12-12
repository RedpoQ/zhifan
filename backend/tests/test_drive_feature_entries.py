"""A trip that needs the packaged runtime says so, and expands it when it is set.

`practice-journey` cannot run without `-RuntimeFrom <installed app>\\runtime`: the
assembly probe would report a fresh install missing its runtime, and the model
request would fail during assembly instead of showing "no provider" — the shape of
the #704 bug that stayed green while the real path was broken. The path is
machine-specific, so the map names a variable instead of a hard-coded directory.

These tests drive `scripts/drive.py` as the caller does: an unset variable is
reported by name, a set one is expanded into the command that would run.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

DRIVE = Path(__file__).resolve().parents[2] / "scripts" / "drive.py"
RUNTIME = r"C:\Users\someone\AppData\Local\Programs\知返\runtime"


def run_drive(*arguments: str, runtime: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = {key: value for key, value in os.environ.items() if key != "ZHIFAN_RUNTIME_FROM"}
    if runtime is not None:
        environment["ZHIFAN_RUNTIME_FROM"] = runtime
    return subprocess.run(
        [sys.executable, str(DRIVE), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def test_every_feature_map_passes_the_index_check() -> None:
    result = run_drive("features", "--check", "--json")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["ok"] is True


def test_an_unset_variable_is_reported_by_name() -> None:
    result = run_drive("launch", "practice-journey", "--dry-run")

    assert result.returncode == 2
    assert "ZHIFAN_RUNTIME_FROM" in result.stderr


def test_a_set_variable_reaches_the_command() -> None:
    result = run_drive("launch", "practice-journey", "--dry-run", "--json", runtime=RUNTIME)

    assert result.returncode == 0, result.stderr
    command = json.loads(result.stdout)["command"]
    assert command[command.index("-RuntimeFrom") + 1] == RUNTIME


def test_the_variable_does_not_block_reading_evidence() -> None:
    result = run_drive("features", "--json")

    assert result.returncode == 0, result.stderr
    names = {item["name"] for item in json.loads(result.stdout)}
    assert "practice-journey" in names
