"""Architecture Gate G11: file-size budgets (static, no application imports).

A registered file may shrink without a baseline edit, but may not exceed its
registered line count. An unregistered file may not exceed 800 physical lines.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.architecture_gate_support import BASELINE_PATH, Violation, backend_root, iter_modules

G11 = "G11"
LINE_LIMIT = 800
BASELINE_FILE = BASELINE_PATH.with_name("architecture_baseline_g11.json")
# Frozen intake ceilings: the baseline may shrink, never grow or admit new debt.
INITIAL_CEILINGS = {
    "app/api/agent.py": 1367,
    "app/services/agent/action_dispatcher.py": 1189,
    "app/services/agent/dsh_runtime.py": 1667,
    "app/services/agent/learning_context.py": 1358,
    "app/services/agent/provider_service.py": 1548,
    "app/services/agent/run_service.py": 811,
    "app/services/agent_store_sqlite.py": 856,
    "app/services/answer_service.py": 1165,
    "app/services/backup_service.py": 1127,
    "app/services/desktop_config_service.py": 830,
    "app/services/goal_intent_service.py": 1468,
    "app/services/interactive_explainer_service.py": 1571,
    "app/services/learning_unit_service.py": 1156,
    "app/services/note_service.py": 1410,
    "app/services/question_service.py": 835,
    "app/services/review_session_service.py": 1618,
    "app/services/study_thread_service.py": 3423,
    "app/storage/database.py": 855,
    "app/storage/note_repository.py": 842,
    "app/storage/repositories.py": 951,
}


def load_size_baseline(path: Path = BASELINE_FILE) -> dict[str, int]:
    return json.loads(path.read_text(encoding="utf-8"))


def detect_file_size(root: Path) -> list[Violation]:
    """Return every app Python file above the unregistered-file limit."""
    violations: list[Violation] = []
    for _, path in iter_modules(root):
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines <= LINE_LIMIT:
            continue
        relative = path.relative_to(root).as_posix()
        violations.append(
            Violation(
                rule=G11,
                key=relative,
                path=relative,
                line=1,
                detail=(
                    f"{relative} has {lines} lines (unregistered limit {LINE_LIMIT}); "
                    "split responsibilities into focused modules before merging more code"
                ),
            )
        )
    return violations


def assert_size_budget(root: Path, baseline: dict[str, int]) -> None:
    """Ratchet registered ceilings; shrinking needs no baseline maintenance."""
    violations = detect_file_size(root)
    by_path = {violation.path: violation for violation in violations}
    problems: list[str] = []
    for relative, registered in sorted(baseline.items()):
        path = root / relative
        if not path.is_file():
            continue  # Splitting may delete the old file entirely.
        current = len(path.read_text(encoding="utf-8").splitlines())
        if current > registered:
            problems.append(
                f"  {relative}:1 {relative} has {current} lines, registered ceiling "
                f"is {registered}; split responsibilities into focused modules before "
                "merging more code"
            )
    for relative, violation in sorted(by_path.items()):
        if relative not in baseline:
            problems.append(f"  {violation.render()}; registered ceiling: none")
    if problems:
        raise AssertionError("G11 failed:\n" + "\n".join(problems))


def _write(root: Path, relative: str, lines: int) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"value_{index} = 1\n" for index in range(lines)), encoding="utf-8")
    return path


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    return root


def test_g11_real_repository_respects_registered_ceilings() -> None:
    baseline = load_size_baseline()
    assert baseline
    assert_size_budget(backend_root(), baseline)


def test_g11_baseline_cannot_grow_or_admit_new_files() -> None:
    baseline = load_size_baseline()

    assert set(baseline) <= set(INITIAL_CEILINGS)
    assert all(value <= INITIAL_CEILINGS[path] for path, value in baseline.items())


def test_g11_unregistered_file_above_limit_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/too_large.py", LINE_LIMIT + 1)

    with pytest.raises(AssertionError) as error:
        assert_size_budget(root, {})

    message = str(error.value)
    assert "app/too_large.py has 801 lines" in message
    assert "registered ceiling: none" in message
    assert "split responsibilities" in message


def test_g11_registered_file_one_line_over_ceiling_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 101)
    baseline = {"app/registered.py": 100}

    with pytest.raises(AssertionError) as error:
        assert_size_budget(root, baseline)

    message = str(error.value)
    assert "app/registered.py has 101 lines" in message
    assert "registered ceiling is 100" in message
    assert "split responsibilities" in message


def test_g11_unregistered_file_at_limit_passes(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/at_limit.py", LINE_LIMIT)

    assert_size_budget(root, {})


def test_g11_registered_file_may_shrink_without_baseline_edit(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 50)

    assert_size_budget(root, {"app/registered.py": 100})


def test_g11_registered_file_deleted_after_split_passes(tmp_path: Path) -> None:
    assert_size_budget(_tree(tmp_path), {"app/deleted.py": 100})


def test_g11_ignores_files_outside_app(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "scripts/generated.py", LINE_LIMIT + 1)

    assert_size_budget(root, {})
