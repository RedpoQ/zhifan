"""The byte snapshot must never describe pre-checkpoint content (#421 review).

``checkpointed_bytes`` backs assertions of the form "this read wrote nothing".
A busy ``wal_checkpoint`` leaves committed frames in ``-wal``, so the main file
still describes the older content. Returning it silently would let a request that
*did* write pass the comparison, which is worse than a false negative.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.storage import database
from tests.support.database_bytes import checkpointed_bytes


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
# The same rule applied to every "this read wrote nothing" assertion
# ---------------------------------------------------------------------------

#: Test modules that still compare raw ``<db>.read_bytes()`` before and after a
#: read instead of going through ``checkpointed_bytes``. Raw bytes depend on when
#: *other* connections checkpoint the write-ahead log, so the assertion can fail
#: on a read that wrote nothing: #524's pptx case failed on one byte
#: (``\x02`` vs ``\x01``) under xdist while the same test passed 9/9 alone.
#:
#: This list only shrinks. Moving a module to ``checkpointed_bytes`` means
#: deleting its line here, which the second assertion below requires.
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
    "test_interactive_explainer.py": 6,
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


def _raw_database_byte_calls(path: Path) -> int:
    """Count ``<db expression>.read_bytes()`` calls in one test module.

    Parsed, not grepped: a comment or a string that mentions the expression is
    not a comparison, and counting it would make the list lie. The two
    expressions are the ones this suite uses (``db_path`` and
    ``database.get_default_database_path()``).

    Known blind spots, deliberate and listed rather than implied: a comparison
    written through another name (``p = db_path; p.read_bytes()``), through
    ``Path(...).read_bytes()``, or through ``os.stat``/``hashlib`` on the same
    file. The rule is a ratchet on the shape that actually spread, not a proof.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if not isinstance(function, ast.Attribute) or function.attr != "read_bytes":
            continue
        value = function.value
        if isinstance(value, ast.Name) and value.id in _DB_NAMES:
            count += 1
        elif (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name)
            and (value.func.value.id, value.func.attr) in _DB_CALLS
        ):
            count += 1
    return count


def _modules_comparing_raw_database_bytes() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(Path(__file__).with_name("__init__").parent.glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        count = _raw_database_byte_calls(path)
        if count:
            found[path.name] = count
    return found


def test_no_new_module_compares_raw_database_bytes() -> None:
    """A new "the read wrote nothing" assertion must use ``checkpointed_bytes``."""
    found = _modules_comparing_raw_database_bytes()
    unexpected = {
        name: count
        for name, count in found.items()
        if count > RAW_BYTE_COMPARISONS.get(name, 0)
    }

    assert unexpected == {}, (
        "these modules compare raw database bytes before/after a read; use "
        "tests.support.database_bytes.checkpointed_bytes instead, which folds "
        f"the write-ahead log in first (#421, #524): {sorted(unexpected)}"
    )


def test_the_raw_byte_comparison_list_only_shrinks() -> None:
    """A migrated module must drop its line here, so the debt cannot hide."""
    found = _modules_comparing_raw_database_bytes()
    stale = sorted(
        name
        for name, count in RAW_BYTE_COMPARISONS.items()
        if found.get(name, 0) < count
    )

    assert stale == [], (
        "these modules no longer compare raw database bytes; delete them from "
        f"RAW_BYTE_COMPARISONS: {sorted(stale)}"
    )
