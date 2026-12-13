"""A preview of a destructive command must not need the tool it describes.

`drive shot` and `drive record` write files with tools an agent machine may not
have: `mygo-automation` (built from `desktop/go.mod`) and a Windows FFmpeg with
gdigrab. The preview is the only way to see what those commands would do, so the
environment probe has to follow the `--dry-run` branch instead of preceding it —
otherwise a missing tool turns the preview into the same error the real run gives.

These tests import `scripts/drive.py` into the test process and make every
external call fail, so a preview that shells out, probes PATH for a real binary,
or writes a file is red instead of slow. The `state` messages are tested the same
way: an error has to name a journey that exists in the Feature Map and quote the
run id it was asked for.

`--help` is checked on the text the user sees: every argument line carries a
description in the help column.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

DRIVE = Path(__file__).resolve().parents[2] / "scripts" / "drive.py"
RUN_ID = "20260101-000000-0000"


def load_drive() -> ModuleType:
    spec = importlib.util.spec_from_file_location("drive_under_test", DRIVE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = load_drive()
    monkeypatch.setattr(module, "EVIDENCE", tmp_path / "verify-desktop")
    monkeypatch.setattr(sys, "argv", ["drive"])
    return module


def forbid_external_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*arguments: object, **keywords: object) -> None:
        raise AssertionError(f"a preview reached an external command: {arguments!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(shutil, "which", lambda *arguments, **keywords: None)


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DRIVE), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_shot_preview_needs_no_automation_binary(
    drive: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_external_calls(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["drive", "shot", "demo", "--dry-run", "--json"])

    assert drive.main() == 0

    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] is True
    assert preview["capture"][0] == drive.PLACEHOLDER_BINARY
    assert preview["capture"][2] == str(drive.EVIDENCE / "manual" / "demo.png")
    assert "mygo-automation binary" in preview["unresolved"]
    assert not (drive.EVIDENCE / "manual").exists()


def test_a_record_preview_needs_no_ffmpeg(
    drive: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_external_calls(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["drive", "record", "demo", "--dry-run", "--json"])

    assert drive.main() == 0

    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] is True
    assert preview["command"][0] == drive.PLACEHOLDER_FFMPEG
    assert preview["command"][-1] == str(drive.EVIDENCE / "manual" / "demo.mp4")
    assert "Windows ffmpeg.exe with gdigrab" in preview["unresolved"]
    assert not (drive.EVIDENCE / "manual").exists()


def test_a_state_error_names_a_journey_that_exists(
    drive: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["drive", "state"])

    assert drive.main() == 2

    message = capsys.readouterr().err
    journeys = {record["name"] for record in drive.load_features()}
    assert [name for name in journeys if name in message], message
    assert "launch FEATURE" not in message


def test_a_state_error_quotes_the_requested_run(
    drive: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["drive", "state", RUN_ID])

    assert drive.main() == 2

    message = capsys.readouterr().err
    assert RUN_ID in message
    journeys = {record["name"] for record in drive.load_features()}
    assert [name for name in journeys if name in message], message


HELP_ENTRY = re.compile(r"^  (\S+(?: \S+)?)(?: {2,}(.*))?$")


def help_entries(text: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in text.splitlines():
        match = HELP_ENTRY.match(line)
        if match is None:
            continue
        token = match.group(1)
        if token.startswith("{"):
            continue
        entries[token] = (match.group(2) or "").strip()
    return entries


@pytest.mark.parametrize("command", [(), ("launch",), ("shot",), ("state",), ("record",)])
def test_help_explains_every_argument(command: tuple[str, ...]) -> None:
    result = run_cli(*command, "--help")

    assert result.returncode == 0, result.stderr
    entries = help_entries(result.stdout)
    assert entries, result.stdout
    assert [token for token, text in entries.items() if not text] == []
