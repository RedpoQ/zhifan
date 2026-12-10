"""Negative controls for the per-file Ruff baseline comparison."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_ruff_baseline.py"
SPEC = importlib.util.spec_from_file_location("check_ruff_baseline", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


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
