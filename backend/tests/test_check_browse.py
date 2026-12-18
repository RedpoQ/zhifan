"""Readiness checks for OpenCode Browse exploratory verification.

Browse is only useful when its official CLI, Chromium extension and Magpie MCP
entry all exist; without them an exploratory run is BLOCKED rather than a fake
Playwright substitute. The doctor is read-only and must not mutate agent or
browser configuration.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_browse.py"
EXTENSION_ID = "mfnicocicmmlkpjnaffgihfjhdgjkdjg"


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_browse_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_missing_everything_is_blocked_with_actionable_checks(tmp_path):
    module = load_module()
    home = tmp_path / "home"
    home.mkdir()
    payload = module.doctor(env={"HOME": str(home), "PATH": ""}, home=home)
    assert payload["status"] == "BLOCKED"
    by_name = {item["name"]: item for item in payload["checks"]}
    assert by_name["browse-binary"]["status"] == "BLOCKED"
    assert "opencode.ai/browse/install" in by_name["browse-binary"]["detail"]
    assert by_name["browse-extension"]["status"] == "BLOCKED"
    assert EXTENSION_ID in by_name["browse-extension"]["detail"]
    assert by_name["magpie-mcp"]["status"] == "BLOCKED"
    assert "magpie library mcp add" in by_name["magpie-mcp"]["detail"]
    assert payload["manualSteps"]
    assert list(home.iterdir()) == []


def test_isolated_profile_extension_is_discovered(tmp_path):
    module = load_module()
    home = tmp_path / "home"
    extension = home / ".config" / "google-chrome" / "Profile 3" / "Extensions" / EXTENSION_ID / "0.1.2_0"
    extension.mkdir(parents=True)
    hits = module.extension_installs(home)
    assert hits == [{"profile": str(home / ".config/google-chrome/Profile 3"), "versions": ["0.1.2_0"]}]


def test_ready_fixture_passes_without_modifying_state(tmp_path, monkeypatch):
    module = load_module()
    home = tmp_path / "home"
    extension = home / ".config" / "chromium" / "Default" / "Extensions" / EXTENSION_ID / "0.2.0_0"
    extension.mkdir(parents=True)
    binary = tmp_path / "bin" / "browse"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\necho 'browse 9.9.9'\n", encoding="utf-8")
    binary.chmod(0o755)
    monkeypatch.setattr(
        module,
        "run",
        lambda args, timeout=15, env=None: module.subprocess.CompletedProcess(
            args,
            0,
            "1.0.0\n" if args[0] == "magpie" else "2.5.1\n",
            "",
        ),
    )
    payload = module.doctor(env={"HOME": str(home), "BROWSE_BIN": str(binary)}, home=home)
    assert payload["status"] == "PASS"
    assert all(item["status"] == "PASS" for item in payload["checks"])
    names = [item["name"] for item in payload["checks"]]
    assert names == ["browse-binary", "browse-extension", "magpie-mcp", "opencode"]


def test_cli_json_output_and_exit_codes(tmp_path, capsys, monkeypatch):
    module = load_module()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(module, "doctor", lambda env=None, home=None: {"status": "BLOCKED", "checks": [], "manualSteps": []})
    assert module.main(["--json", "--home", str(home)]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "BLOCKED"
