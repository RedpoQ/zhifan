"""Feature Map entries launch on the host and keep desktop entries separate.

The browser Feature Map used to point every feature at the Windows desktop
`verify-windows.ps1` journey, so `drive launch` on a pure Linux host handed back
a PowerShell command instead of the browser or IPC driver that exists here.
These tests pin the entry contract: Linux entries are runnable on Linux, a
desktop-only feature is explicitly `entry_linux: none` with its reason, and the
Windows/WSL selection still expands the runtime variable for desktop journeys.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

DRIVE = Path(__file__).resolve().parents[2] / "scripts" / "drive.py"
RUNTIME = r"C:\Users\someone\AppData\Local\Programs\知返\runtime"


def load_drive() -> ModuleType:
    spec = importlib.util.spec_from_file_location("drive_under_test", DRIVE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_drive(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"ZHIFAN_RUNTIME_FROM", "WSL_DISTRO_NAME", "WSL_INTEROP"}
    }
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


def test_linux_launch_selects_the_browser_journey() -> None:
    result = run_drive("launch", "material-import", "--dry-run", "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["platform"] == "linux"
    assert payload["command"][:3] == ["VERIFY_BROWSER=1", "bash", "scripts/verify-backend-flow.sh"]
    assert payload["verify_case"].endswith("#import-lands-on-material-map")


def test_recall_and_history_keep_platform_specific_evidence(monkeypatch, capsys) -> None:
    drive = load_drive()
    for name in ("learning-loop", "practice-recall", "learning-evidence"):
        platforms = ("linux",) if name == "learning-evidence" else ("linux", "wsl", "windows")
        for platform in platforms:
            monkeypatch.setattr(drive, "platform_kind", lambda: platform)
            monkeypatch.setattr(sys, "argv", ["drive", "launch", name, "--dry-run", "--json"])
            assert drive.main() == 0
            payload = json.loads(capsys.readouterr().out)
            if platform == "linux":
                assert "scripts/verify-backend-flow.sh" in payload["command"]
                assert "journey.mjs#10" in payload["verify_case"]
            else:
                assert "verify-windows" in payload["entry"]
                assert payload["verify_case"].endswith("verify-windows.ps1#acceptance-practice-manual-verdict")


def test_wrapped_frontend_entry_stays_in_the_frontend_directory() -> None:
    result = run_drive("launch", "ui-sweep", "--dry-run", "--json")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["command"] == ["bash", "scripts/frontend-node.sh", "node", "scripts/sweep-controls.mjs"]
    assert payload["verify_case"] == "frontend/scripts/sweep-controls.mjs#ROUTE_MANIFEST"


def test_desktop_only_feature_is_blocked_on_linux_by_name() -> None:
    result = run_drive("launch", "practice-journey", "--dry-run")

    assert result.returncode == 2
    assert "BLOCKED" in result.stderr
    assert "practice-journey" in result.stderr
    assert "Windows MyGo" in result.stderr
    assert "desktop entry" in result.stderr


def test_every_runnable_linux_entry_avoids_the_desktop_suite() -> None:
    records = load_drive().load_features()

    for record in records:
        entry = record["entry_linux"]
        if entry != "none":
            assert "desktop/" not in entry, record["name"]


def test_wsl_selects_the_desktop_wrapper_and_reports_the_missing_runtime(
    monkeypatch,
) -> None:
    drive = load_drive()
    record = next(item for item in drive.load_features() if item["name"] == "practice-journey")

    entry = drive.select_entry(record, "wsl")
    assert "desktop/scripts/verify-windows.sh" in entry

    monkeypatch.delenv("ZHIFAN_RUNTIME_FROM", raising=False)
    _parts, missing = drive.expand_command(entry)
    assert missing == ["ZHIFAN_RUNTIME_FROM"]

    monkeypatch.setenv("ZHIFAN_RUNTIME_FROM", RUNTIME)
    parts, missing = drive.expand_command(entry)
    assert missing == []
    assert RUNTIME in parts


def test_windows_selects_powershell_and_expands_powershell_env(monkeypatch) -> None:
    drive = load_drive()
    record = next(item for item in drive.load_features() if item["name"] == "practice-journey")

    entry = drive.select_entry(record, "windows")
    assert "desktop/scripts/verify-windows.ps1" in entry

    monkeypatch.setenv("ZHIFAN_RUNTIME_FROM", RUNTIME)
    parts, missing = drive.expand_command(entry)
    assert missing == []
    assert RUNTIME in parts


def test_env_prefix_is_split_into_the_child_environment() -> None:
    env, executable = load_drive().split_env_prefix(
        ["VERIFY_BROWSER=1", "bash", "scripts/verify-backend-flow.sh"]
    )

    assert env["VERIFY_BROWSER"] == "1"
    assert executable == ["bash", "scripts/verify-backend-flow.sh"]


def test_the_variable_does_not_block_reading_evidence() -> None:
    result = run_drive("features", "--json")

    assert result.returncode == 0, result.stderr
    names = {item["name"] for item in json.loads(result.stdout)}
    assert {"practice-journey", "material-import", "learning-evidence"} <= names
