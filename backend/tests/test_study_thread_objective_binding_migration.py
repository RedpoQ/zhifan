"""0153: an existing database keeps its threads, unbound and readable.

The step only adds a nullable column. This test builds the state a real upgrade
starts from — a database whose ``study_threads`` rows were written before the
column existed — then runs the same startup entry point and checks:

* every thread is still there with its content and revision unchanged;
* ``objectiveVersionId`` reads as ``None``: nothing is guessed for a thread whose
  Objective cannot be proven to belong to it;
* a fresh database gets the column in one start;
* after the upgrade the thread can be bound, and the pointer survives a restart.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import study_thread_service
from app.storage import database
from app.storage import study_thread_repository as repo
from app.storage.migrations import m0153_study_thread_objective_binding as step

STEP = step.MIGRATION.version
TABLE = step.TABLE
COLUMN = step.COLUMN
T = "2026-01-01T00:00:00+00:00"


@pytest.fixture()
def upgraded_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    _demote(path)
    with closing(database.get_connection(path)) as conn:
        repo.insert_thread(
            conn,
            id="thread-legacy",
            title="旧线程",
            problem_statement="函数为什么需要定义域？",
            revision=2,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary="已确认定义域的必要性",
            next_action="复习对应法则",
            created_at=T,
            updated_at=T,
        )
        conn.commit()
    return path


def _columns(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})").fetchall()}


def _demote(path: Path) -> None:
    """Return a current database to the state before this step shipped."""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"ALTER TABLE {TABLE} DROP COLUMN {COLUMN}")
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (STEP,))
        conn.commit()
    assert COLUMN not in _columns(path)


def test_a_thread_written_before_the_step_upgrades_unbound(
    upgraded_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real restart: the same startup entry point applies the missing step.
    database.init_database(upgraded_path)

    assert COLUMN in _columns(upgraded_path)
    bundle = study_thread_service.get_thread_bundle(
        "thread-legacy", db_path=upgraded_path
    )
    thread = bundle["thread"]
    assert thread["id"] == "thread-legacy"
    assert thread["problemStatement"] == "函数为什么需要定义域？"
    assert thread["checkpointSummary"] == "已确认定义域的必要性"
    assert thread["nextAction"] == "复习对应法则"
    assert thread["revision"] == 2
    # No backfilled owner: an old Objective stays reachable only through its URL.
    assert thread["objectiveVersionId"] is None
    assert bundle["sourceState"]["status"] == "none"


def test_a_bound_pointer_survives_a_restart(upgraded_path: Path) -> None:
    from app.services import goal_objective_service as objectives

    database.init_database(upgraded_path)
    candidate = objectives.prepare_objective(
        action_text="回忆并写出",
        content_text="函数定义的三个必要条件",
        criterion={
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [
                {"id": "r1", "acceptedTexts": ["三个必要条件：定义域、对应法则、值域。"]}
            ],
        },
        sources=(),
    )
    sealed = objectives.create_objective_version(candidate, db_path=upgraded_path)
    with closing(database.get_connection(upgraded_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert repo.bind_objective_version(
            conn,
            thread_id="thread-legacy",
            objective_version_id=sealed["id"],
            updated_at=T,
        ) == 1
        conn.commit()

    # The pointer is checked by the schema, so a restart reads the same id.
    database.init_database(upgraded_path)
    thread = study_thread_service.get_thread_bundle(
        "thread-legacy", db_path=upgraded_path
    )["thread"]
    assert thread["objectiveVersionId"] == sealed["id"]
    # Binding is not an edit of the thread's own content.
    assert thread["revision"] == 2


def test_the_column_rejects_a_version_that_was_never_sealed(upgraded_path: Path) -> None:
    database.init_database(upgraded_path)
    with closing(database.get_connection(upgraded_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError):
            repo.bind_objective_version(
                conn,
                thread_id="thread-legacy",
                objective_version_id="objective_version_missing",
                updated_at=T,
            )
        conn.rollback()
