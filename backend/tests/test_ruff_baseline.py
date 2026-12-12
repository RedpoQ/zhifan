"""Negative controls for the per-file Ruff baseline comparison."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_ruff_baseline.py"
SPEC = importlib.util.spec_from_file_location("check_ruff_baseline", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


def test_current_counts_pins_the_fingerprinted_config(monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, object] = {}

    def fake_run(command, **kwargs):
        observed["command"] = command
        observed["cwd"] = kwargs["cwd"]
        return checker.subprocess.CompletedProcess(command, 0, "[]", "")

    monkeypatch.setattr(checker.subprocess, "run", fake_run)

    assert checker.current_counts() == {}
    command = observed["command"]
    assert isinstance(command, list)
    assert observed["cwd"] == checker.BACKEND
    config_index = command.index("--config")
    assert command[config_index + 1] == str(checker.ruff_config_path())


def test_same_or_lower_per_file_counts_pass() -> None:
    baseline = {"app/a.py": {"E501": 5, "ARG001": 2}}
    current = {"app/a.py": {"E501": 5, "ARG001": 1}}

    assert checker.increases(current, baseline) == []
    assert checker.shrink_count(current, baseline) == 1


def test_new_count_on_existing_file_is_a_failure() -> None:
    baseline = {"app/a.py": {"E501": 5}}
    current = {"app/a.py": {"E501": 6}}

    assert checker.increases(current, baseline) == [("app/a.py", "E501", 6, 5)]


def test_new_rule_on_new_file_is_a_failure() -> None:
    baseline = {}
    current = {"app/new.py": {"F401": 1}}

    assert checker.increases(current, baseline) == [("app/new.py", "F401", 1, 0)]


def test_config_fingerprint_tracks_per_file_ignores_and_exclusions() -> None:
    settings = {
        "target-version": "py312",
        "lint": {
            "select": ["E"],
            "ignore": [],
            "per-file-ignores": {"app/a.py": ["E501"]},
        },
        "extend-exclude": ["generated.py"],
    }
    changed_ignores = {
        **settings,
        "lint": {**settings["lint"], "per-file-ignores": {}},
    }
    changed_exclusions = {**settings, "extend-exclude": []}

    assert checker.config_fingerprint(settings) != checker.config_fingerprint(changed_ignores)
    assert checker.config_fingerprint(settings) != checker.config_fingerprint(changed_exclusions)


def test_read_baseline_rejects_config_drift_until_explicit_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = tmp_path
    pyproject = backend / "pyproject.toml"
    pyproject.write_text(
        """[tool.ruff]
target-version = "py312"
extend-exclude = ["generated.py"]

[tool.ruff.lint]
select = ["E"]
ignore = []

[tool.ruff.lint.per-file-ignores]
"app/a.py" = ["E501"]
""",
        encoding="utf-8",
    )
    settings = {
        "target-version": "py312",
        "extend-exclude": ["generated.py"],
        "lint": {
            "select": ["E"],
            "ignore": [],
            "per-file-ignores": {"app/a.py": ["E501"]},
        },
    }
    baseline_path = backend / "ruff_baseline.json"
    baseline = {
        "schema_version": checker.SCHEMA_VERSION,
        "select": ["E"],
        "ignore": [],
        "config_sha256": checker.config_fingerprint(settings),
        "files": {},
    }
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(checker, "BACKEND", backend)

    assert checker.read_baseline(baseline_path) == baseline
    pyproject.write_text(
        """[tool.ruff]
target-version = "py312"
extend-exclude = []

[tool.ruff.lint]
select = ["E"]
ignore = []

[tool.ruff.lint.per-file-ignores]
"app/a.py" = ["E501"]
""",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="configuration"):
        checker.read_baseline(baseline_path)
    assert checker.read_baseline(baseline_path, allow_config_change=True) == baseline
