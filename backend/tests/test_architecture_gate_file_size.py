"""Architecture Gate G11: file-size budgets (static, no application imports).

A registered file may not exceed its baseline line count, and the baseline must
match the current physical line count: shrinking or deleting a registered file
requires tightening or removing its baseline entry in the same change. An
unregistered file may not exceed 800 physical lines.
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
    "app/api/agent.py": 1361,
    "app/services/agent/action_dispatcher.py": 997,
    "app/services/agent/dsh_runtime.py": 496,
    "app/services/agent/learning_context.py": 1332,
    "app/services/agent/provider_service.py": 1491,
    "app/services/agent/run_service.py": 794,
    "app/services/agent_store_sqlite.py": 814,
    "app/services/answer_service.py": 1165,
    "app/services/backup_service.py": 1127,
    "app/services/desktop_config_service.py": 797,
    "app/services/goal_intent_service.py": 1468,
    "app/services/interactive_explainer_service.py": 1563,
    "app/services/learning_unit_service.py": 1060,
    "app/services/note_service.py": 1390,
    "app/services/question_service.py": 819,
    "app/services/review_session_service.py": 1616,
    "app/services/study_thread_service.py": 883,
    "app/storage/database.py": 854,
    "app/storage/note_repository.py": 842,
    "app/storage/repositories.py": 884,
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
    """Ratchet registered ceilings; stale headroom must be tightened."""
    violations = detect_file_size(root)
    by_path = {violation.path: violation for violation in violations}
    problems: list[str] = []
    for relative, registered in sorted(baseline.items()):
        path = root / relative
        if not path.is_file():
            problems.append(
                f"  {relative}: registered ceiling {registered} is stale because the "
                "file was deleted; remove the entry from architecture_baseline_g11.json "
                f"({TIGHTEN_COMMAND})"
            )
            continue
        current = len(path.read_text(encoding="utf-8").splitlines())
        if current > registered:
            problems.append(
                f"  {relative}:1 {relative} has {current} lines, registered ceiling "
                f"is {registered}; split responsibilities into focused modules before "
                "merging more code"
            )
        elif current < registered:
            problems.append(
                f"  {relative}: registered ceiling {registered} is above the current "
                f"{current} lines; tighten architecture_baseline_g11.json to {current} "
                f"({TIGHTEN_COMMAND})"
            )
    for relative, violation in sorted(by_path.items()):
        if relative not in baseline:
            problems.append(f"  {violation.render()}; registered ceiling: none")
    if problems:
        raise AssertionError("G11 failed:\n" + "\n".join(problems))


TIGHTEN_COMMAND = (
    'run from the repo root: bash scripts/backend-python.sh '
    '"$PWD/scripts/tighten_g11_baseline.py"'
)


def tighten_size_baseline(root: Path, path: Path = BASELINE_FILE) -> dict[str, int]:
    """Rewrite the shrink-only baseline from ``root``; refuse growth and new debt.

    Deleted files lose their entry and shrunken files drop to the current count.
    A file above its registered ceiling, or an unregistered file above the limit,
    fails the run without writing, because the ratchet may not admit that debt.
    """
    baseline = json.loads(path.read_text(encoding="utf-8"))
    tightened: dict[str, int] = {}
    refusals: list[str] = []
    for relative, registered in sorted(baseline.items()):
        module = root / relative
        if not module.is_file():
            continue
        current = len(module.read_text(encoding="utf-8").splitlines())
        if current > registered:
            refusals.append(
                f"  {relative}: {current} lines exceeds the registered ceiling "
                f"{registered}; split responsibilities instead of raising it"
            )
            continue
        tightened[relative] = current
    for violation in detect_file_size(root):
        if violation.path not in baseline:
            refusals.append(f"  {violation.render()}; a new file cannot be registered")
    if refusals:
        raise ValueError("G11 baseline cannot grow:\n" + "\n".join(refusals))
    if tightened != baseline:
        path.write_text(
            json.dumps(tightened, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return tightened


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


def test_g11_registered_file_at_ceiling_passes(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 100)

    assert_size_budget(root, {"app/registered.py": 100})


def test_g11_registered_file_below_ceiling_fails_until_baseline_is_tightened(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 50)

    with pytest.raises(AssertionError) as error:
        assert_size_budget(root, {"app/registered.py": 100})

    message = str(error.value)
    assert "registered ceiling 100 is above the current 50 lines" in message
    assert "tighten architecture_baseline_g11.json to 50" in message


def test_g11_deleted_file_still_listed_in_baseline_fails(tmp_path: Path) -> None:
    with pytest.raises(AssertionError) as error:
        assert_size_budget(_tree(tmp_path), {"app/deleted.py": 100})

    message = str(error.value)
    assert "registered ceiling 100 is stale because the file was deleted" in message
    assert "remove the entry from architecture_baseline_g11.json" in message


def test_g11_ignores_files_outside_app(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "scripts/generated.py", LINE_LIMIT + 1)

    assert_size_budget(root, {})


def test_g11_tighten_lowers_ceilings_and_drops_deleted_entries(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 50)
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps({"app/registered.py": 100, "app/deleted.py": 100}) + "\n",
        encoding="utf-8",
    )

    tightened = tighten_size_baseline(root, baseline_path)

    assert tightened == {"app/registered.py": 50}
    assert load_size_baseline(baseline_path) == {"app/registered.py": 50}
    assert_size_budget(root, tightened)


def test_g11_tighten_refuses_to_raise_a_ceiling_and_writes_nothing(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 101)
    baseline_path = tmp_path / "baseline.json"
    original = '{\n  "app/registered.py": 100\n}\n'
    baseline_path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError) as error:
        tighten_size_baseline(root, baseline_path)

    assert "cannot grow" in str(error.value)
    assert "app/registered.py" in str(error.value)
    assert baseline_path.read_text(encoding="utf-8") == original


def test_g11_tighten_refuses_to_register_a_new_oversized_file(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    _write(root, "app/registered.py", 50)
    _write(root, "app/new_debt.py", LINE_LIMIT + 1)
    baseline_path = tmp_path / "baseline.json"
    original = '{\n  "app/registered.py": 100\n}\n'
    baseline_path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError) as error:
        tighten_size_baseline(root, baseline_path)

    assert "app/new_debt.py" in str(error.value)
    assert baseline_path.read_text(encoding="utf-8") == original
