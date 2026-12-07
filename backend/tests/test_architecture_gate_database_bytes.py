"""Architecture Gate G17: an "this read wrote nothing" assertion folds the log in.

``checkpointed_bytes`` (#421) exists because ``<db>.read_bytes()`` does not
describe committed content while a write-ahead log holds frames: whether the main
file already carries a write depends on when *other* connections checkpoint, not
on the read under test. A busy ``wal_checkpoint`` leaves committed frames in
``-wal``, so the main file still describes the older content, and a comparison
built on it can pass on a request that *did* write. #524's pptx case failed on one
byte (``\\x02`` vs ``\\x01``) under xdist while the same test passed 9/9 alone.

The rule has been implemented since #421 as two pytest assertions in
``backend/tests/test_database_bytes_snapshot.py``, and it still lost. PR #615
(#606) added eleven ``db_path.read_bytes()`` comparisons to
``test_interactive_explainer.py``; every check was green, and ``main`` went red
after the merge (#617 fixed it). The cause was the file name, not the rule: the
targeted path collects gates by name (``ARCH_GATE_PATTERNS`` in
``scripts/verify.sh``), that module matched no pattern, so the ``changed`` run
never executed it — an assertion the targeted path does not run cannot fail.

So the rule is a gate now: the same AST detector and the same ratchet, shaped as
``detect_raw_database_byte_comparisons(root: Path) -> list[Violation]``, which is
the shape ``test_architecture_gate_collection.py`` recognises and therefore what
``scripts/verify.sh --list-arch-gates`` collects.

The ratchet is one table and one return value:

* ``RAW_BYTE_COMPARISONS`` maps a test module to the number of raw comparisons it
  may keep. A module that is not registered, or that adds one comparison beyond
  its registered count, is a violation.
* A registered count a module no longer reaches (migrated to
  ``checkpointed_bytes``, or the module is gone) is a violation too: deleting the
  line is the only way to discharge the debt, so the table can only shrink.

Both directions are violations returned by the detector rather than separate
assertions in this module, because a separate assertion is exactly what the
targeted path is free to skip.

What the gate does not cover: a comparison written through another name
(``p = db_path; p.read_bytes()``), through ``Path(...).read_bytes()``, or through
``os.stat``/``hashlib`` on the same file. The rule is a ratchet on the shape that
actually spread, not a proof; the blind spots have a test each so they are
machine-checked rather than claimed.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.storage import database
from tests.architecture_gate_support import Violation, backend_root, parse
from tests.support.database_bytes import checkpointed_bytes

RULE = "G17"
TESTS = Path("tests")

FIX = (
    "use tests.support.database_bytes.checkpointed_bytes for the comparison: it "
    "folds the write-ahead log into the file first, so the bytes describe the "
    "committed content at one instant (#421, #524)"
)

#: Test modules that still compare raw ``<db>.read_bytes()`` before and after a
#: read instead of going through ``checkpointed_bytes``, with how many comparisons
#: each may keep. This table only shrinks: moving a module to
#: ``checkpointed_bytes`` means deleting its line here, and a line the module no
#: longer reaches fails the gate.
RAW_BYTE_COMPARISONS: dict[str, int] = {
    "test_activities_api.py": 4,
    "test_activity_observation.py": 2,
    "test_agent_hint_condition.py": 2,
    "test_agent_learning_context.py": 2,
    "test_agent_runtime_assembly.py": 1,
    "test_agent_sqlite_store.py": 2,
    "test_agent_study_thread_context.py": 2,
    "test_artifact_service.py": 2,
    "test_artifacts_api.py": 2,
    "test_backup_restore_disabled.py": 1,
    "test_backup_service.py": 2,
    "test_document_query_service.py": 2,
    "test_goal_completion_confirmations.py": 6,
    "test_goal_progress_projection.py": 2,
    "test_goals_api.py": 6,
    "test_migration_ledger.py": 4,
    "test_migrations_versioned.py": 2,
    "test_no_key_recall.py": 6,
    "test_note_external_sources.py": 6,
    "test_note_service.py": 2,
    "test_questions_api.py": 2,
    "test_review_task_detail_readonly.py": 8,
    "test_review_tasks.py": 3,
    "test_workspace_snapshot_service.py": 2,
    "test_workspaces_api.py": 2,
}

_DB_NAMES = {"db_path"}
_DB_CALLS = {("database", "get_default_database_path")}


# ---------------------------------------------------------------------------
# The detector
# ---------------------------------------------------------------------------


def _raw_database_byte_call_lines(path: Path) -> list[int]:
    """Line numbers of the ``<db expression>.read_bytes()`` calls in one module.

    Parsed, not grepped: a comment or a string that mentions the expression is
    not a comparison, and counting it would make the table lie. The two
    expressions are the ones this suite uses (``db_path`` and
    ``database.get_default_database_path()``).
    """
    lines: list[int] = []
    for node in ast.walk(parse(path)):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if not isinstance(function, ast.Attribute) or function.attr != "read_bytes":
            continue
        value = function.value
        if isinstance(value, ast.Name) and value.id in _DB_NAMES:
            lines.append(node.lineno)
        elif (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name)
            and (value.func.value.id, value.func.attr) in _DB_CALLS
        ):
            lines.append(node.lineno)
    return sorted(lines)


def _scanned_modules(root: Path) -> list[Path]:
    """Every test module the rule reads, one directory deep (``tests/*.py``)."""
    base = root / TESTS
    if not base.is_dir():
        return []
    return sorted(base.glob("*.py"))


def detect_raw_database_byte_comparisons(
    root: Path, ratchet: dict[str, int] = RAW_BYTE_COMPARISONS
) -> list[Violation]:
    """Raw database byte comparisons beyond the ratchet, and ratchet lines gone stale."""
    base = root / TESTS
    if not base.is_dir():
        return [
            Violation(
                RULE,
                TESTS.as_posix(),
                TESTS.as_posix(),
                1,
                f"{TESTS.as_posix()} does not exist, so nothing is being scanned; "
                "update TESTS in this gate rather than letting it pass empty",
            )
        ]
    found: dict[str, list[int]] = {}
    for path in _scanned_modules(root):
        lines = _raw_database_byte_call_lines(path)
        if lines:
            found[path.name] = lines
    violations: list[Violation] = []
    for name in sorted(found):
        lines = found[name]
        allowed = ratchet.get(name, 0)
        if len(lines) <= allowed:
            continue
        relative = (TESTS / name).as_posix()
        violations.append(
            Violation(
                RULE,
                name,
                relative,
                lines[allowed],
                f"{relative} compares raw database bytes {len(lines)} time(s) and "
                f"RAW_BYTE_COMPARISONS allows {allowed}; {FIX}",
            )
        )
    for name in sorted(ratchet):
        allowed = ratchet[name]
        lines = found.get(name, [])
        if len(lines) >= allowed:
            continue
        relative = (TESTS / name).as_posix()
        violations.append(
            Violation(
                RULE,
                name,
                relative,
                1,
                f"RAW_BYTE_COMPARISONS registers {allowed} raw comparison(s) in "
                f"{relative} but {len(lines)} remain; delete the line, the table "
                "only shrinks",
            )
        )
    return violations


# ---------------------------------------------------------------------------
# The helper the rule points at (#421)
# ---------------------------------------------------------------------------


def _wal_database(path: Path) -> None:
    connection = database.get_connection(path)
    try:
        connection.execute("CREATE TABLE t (x INTEGER);")
        connection.execute("INSERT INTO t VALUES (1);")
        connection.commit()
        assert connection.execute("PRAGMA journal_mode;").fetchone()[0] == "wal"
    finally:
        connection.close()


def test_snapshot_folds_the_log_when_nothing_competes(tmp_path: Path) -> None:
    db_path = tmp_path / "t.sqlite3"
    _wal_database(db_path)

    first = checkpointed_bytes(db_path)
    second = checkpointed_bytes(db_path)

    assert first == second


def test_snapshot_refuses_a_busy_checkpoint(tmp_path: Path) -> None:
    db_path = tmp_path / "t.sqlite3"
    _wal_database(db_path)

    holder = database.get_connection(db_path)
    try:
        holder.execute("BEGIN IMMEDIATE;")
        holder.execute("INSERT INTO t VALUES (2);")

        with pytest.raises(RuntimeError, match="wal_checkpoint was busy"):
            checkpointed_bytes(db_path)
    finally:
        holder.rollback()
        holder.close()

    # With the holder gone the snapshot works again, so the refusal is about the
    # contention, not about the file being unusable.
    assert checkpointed_bytes(db_path)


# ---------------------------------------------------------------------------
# The rule, applied to every "this read wrote nothing" assertion
# ---------------------------------------------------------------------------


def test_the_real_tree_keeps_no_unregistered_comparison() -> None:
    """Neither a comparison beyond the ratchet nor a ratchet line gone stale."""
    violations = detect_raw_database_byte_comparisons(backend_root())
    assert not violations, "\n".join(violation.render() for violation in violations)


def test_the_scan_reaches_the_test_modules() -> None:
    """An empty scan would make the assertion above trivially true."""
    base = backend_root() / TESTS
    assert base.is_dir(), f"{TESTS} moved; update the gate instead of letting it pass empty"
    assert _scanned_modules(backend_root()), f"{TESTS} holds no module to scan"


# A module in the shape this suite writes: one raw comparison, and the helper the
# rule asks for. The second call must not be counted as a comparison.
_COMPARE = (
    "from pathlib import Path\n"
    "\n"
    "from tests.support.database_bytes import checkpointed_bytes\n"
    "\n"
    "\n"
    "def test_a_read_writes_nothing(db_path: Path) -> None:\n"
    "    before = db_path.read_bytes()\n"
    "    assert before == checkpointed_bytes(db_path)\n"
)


def _test_tree(tmp_path: Path, modules: dict[str, str]) -> Path:
    """A ``backend`` directory holding the given ``tests/*.py`` modules."""
    root = tmp_path / "backend"
    (root / TESTS).mkdir(parents=True)
    (root / "app").mkdir()
    for name, source in modules.items():
        (root / TESTS / name).write_text(source, encoding="utf-8")
    return root


def _render(root: Path, ratchet: dict[str, int] | None = None) -> str:
    violations = detect_raw_database_byte_comparisons(
        root, {} if ratchet is None else ratchet
    )
    return "\n".join(violation.render() for violation in violations)


def _line(source: str, needle: str) -> int:
    """The 1-based line of ``needle``, so a test cannot drift out of step."""
    for index, line in enumerate(source.splitlines(), start=1):
        if needle in line:
            return index
    raise AssertionError(f"{needle!r} is not in the synthetic source")


def test_a_comparison_the_ratchet_does_not_cover_is_named(tmp_path: Path) -> None:
    root = _test_tree(tmp_path, {"test_demo.py": _COMPARE})

    rendered = _render(root)

    assert f"tests/test_demo.py:{_line(_COMPARE, 'db_path.read_bytes()')}" in rendered, rendered
    assert "checkpointed_bytes" in rendered, rendered
    assert "#421" in rendered, rendered


def test_a_comparison_through_the_default_database_path_is_named(tmp_path: Path) -> None:
    source = (
        "from app.storage import database\n"
        "\n"
        "\n"
        "def test_a_read_writes_nothing() -> None:\n"
        "    before = database.get_default_database_path().read_bytes()\n"
        "    assert before\n"
    )

    rendered = _render(_test_tree(tmp_path, {"test_demo.py": source}))

    assert "get_default_database_path().read_bytes()" not in rendered, rendered
    assert f"tests/test_demo.py:{_line(source, 'read_bytes()')}" in rendered, rendered


def test_a_registered_module_within_its_count_passes(tmp_path: Path) -> None:
    root = _test_tree(tmp_path, {"test_demo.py": _COMPARE})

    assert _render(root, {"test_demo.py": 1}) == ""


def test_a_comparison_beyond_the_registered_count_is_named(tmp_path: Path) -> None:
    source = _COMPARE + "    after = db_path.read_bytes()\n"

    rendered = _render(_test_tree(tmp_path, {"test_demo.py": source}), {"test_demo.py": 1})

    assert f"tests/test_demo.py:{_line(source, 'after = db_path.read_bytes()')}" in rendered, (
        rendered
    )
    assert "compares raw database bytes 2 time(s)" in rendered, rendered


def test_a_registered_count_the_module_no_longer_reaches_is_named(tmp_path: Path) -> None:
    """The migrated module must drop its line, so the debt cannot hide."""
    root = _test_tree(tmp_path, {"test_demo.py": _COMPARE})

    rendered = _render(root, {"test_demo.py": 2})

    assert "tests/test_demo.py" in rendered, rendered
    assert "but 1 remain" in rendered, rendered
    assert "delete the line" in rendered, rendered


def test_a_migrated_module_reported_as_stale_is_named(tmp_path: Path) -> None:
    root = _test_tree(tmp_path, {"test_demo.py": _COMPARE})

    rendered = _render(root, {"test_demo.py": 1, "test_gone.py": 3})

    assert "tests/test_gone.py" in rendered, rendered
    assert "but 0 remain" in rendered, rendered


def test_a_comment_or_string_mentioning_the_comparison_is_not_a_comparison(
    tmp_path: Path,
) -> None:
    """The rule parses; counting a mention would make the ratchet lie."""
    source = (
        "# before = db_path.read_bytes() was the old assertion\n"
        "NOTE = 'db_path.read_bytes()'\n"
        "\n"
        "\n"
        "def test_a_read_writes_nothing() -> None:\n"
        "    assert NOTE\n"
    )

    assert _render(_test_tree(tmp_path, {"test_demo.py": source})) == ""


def test_a_comparison_through_another_name_is_out_of_scope(tmp_path: Path) -> None:
    """A documented blind spot, held still so the boundary cannot drift silently."""
    source = (
        "def test_a_read_writes_nothing(db_path) -> None:\n"
        "    path = db_path\n"
        "    before = path.read_bytes()\n"
        "    assert before\n"
    )

    assert _render(_test_tree(tmp_path, {"test_demo.py": source})) == ""


def test_a_missing_tests_directory_is_a_failure_not_a_pass(tmp_path: Path) -> None:
    root = tmp_path / "backend"
    root.mkdir()

    rendered = _render(root)

    assert "tests does not exist" in rendered, rendered
