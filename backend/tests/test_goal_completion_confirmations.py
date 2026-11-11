"""0013_goal_completion_confirmations: which intent version a completion names.

The slice answers one question that the existing schema cannot: when a goal was
marked ``completed``, which ``goal_intent_versions`` row was current at that
moment? `docs/architecture/GOAL_COMPLETION_CONFIRMATION_PROOF.md` shows the answer
is not recoverable from timestamps, ``note`` text or the newest version number, so
the assertion gets its own append-only table.

What these tests hold down:

* the confirmation is bound to a goal *and* to a version of that same goal
  (composite foreign key), and history is never rewritten;
* the newest confirmation is ``MAX(confirmation_no)``, never a timestamp order;
* a legacy ``completed`` goal is reported as ``unknown`` and is **not** backfilled;
* two write points share one decision rule: ``change_lifecycle(target='completed')``
  writes the first confirmation for the version that is current at that moment,
  and ``confirm_completion`` appends an explicit later confirmation (ADR
  2026-11-08); neither rewrites history;
* reading a goal neither writes nor changes ``lifecycleStatus``, and the
  lifecycle vocabulary (``ALLOWED_LIFECYCLE_TRANSITIONS``, the ``event_kind``
  CHECK list) is untouched.

Every database here lives under ``tmp_path``; nothing touches ``data/``.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router as goals_router
from app.services import goal_intent_service as goals
from app.storage import database, migrations
from app.storage.goal_intent_repository import (
    insert_completion_confirmation,
    insert_goal,
)
from app.storage.migrations.m0013_goal_completion_confirmations import (
    TABLES as CONFIRMATION_TABLES,
)

STEP = "0013_goal_completion_confirmations"
TABLE = "goal_completion_confirmations"
TS = "2026-11-07T00:00:00+00:00"

HISTORY_TABLES = ("goals", "goal_intent_versions", "goal_lifecycle_events")

CONTRACTED_COLUMNS = {
    "id",
    "goal_id",
    "confirmation_no",
    "intent_version_id",
    "confirmed_at",
    "created_at",
}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ledger(path: Path) -> list[tuple[str, str]]:
    with closing(database.get_connection(path)) as conn:
        return [
            (row["version"], row["applied_at"])
            for row in conn.execute(
                "SELECT version, applied_at FROM schema_migrations ORDER BY version"
            )
        ]


def _tables(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def _history_snapshot(path: Path) -> dict[str, list[tuple]]:
    """Full contents of the tables a confirmation must never rewrite."""
    with closing(database.get_connection(path)) as conn:
        return {
            table: sorted(tuple(row) for row in conn.execute(f"SELECT * FROM {table}"))
            for table in HISTORY_TABLES
        }


def _create(db_path: Path, **overrides) -> dict:
    payload = {"name": "两套听力", "goal_kind": "exam"}
    payload.update(overrides)
    return goals.create_goal(db_path=db_path, **payload)


def _detail(db_path: Path, goal_id: str) -> dict:
    return goals.get_goal(goal_id, db_path=db_path)


def _confirmation_rows(path: Path, goal_id: str) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return list(
            conn.execute(
                f"SELECT * FROM {TABLE} WHERE goal_id = ? ORDER BY confirmation_no",
                (goal_id,),
            )
        )


def _seed_completed_goal(
    conn: sqlite3.Connection,
    goal_id: str,
    *,
    criteria: tuple[str, ...] = ("真题平均 80 分", "能独立讲清 20 个章节"),
) -> None:
    """Write the rows a pre-0013 build wrote for a completed goal.

    The versions and the ``completed`` event deliberately share one timestamp:
    that is the same-second case where any "which version was current?" guess
    based on ``created_at <= occurred_at`` silently picks the wrong row.
    """
    conn.execute("INSERT INTO goals (id, created_at) VALUES (?, ?);", (goal_id, TS))
    for index, text in enumerate(criteria, start=1):
        conn.execute(
            """
            INSERT INTO goal_intent_versions (
              id, goal_id, version_no, name, short_name, description, goal_kind,
              deadline, weekly_budget_minutes, completion_criteria, source,
              migration_version, created_at
            ) VALUES (?, ?, ?, ?, NULL, '', 'exam', NULL, NULL, ?, 'user', NULL, ?);
            """,
            (
                f"goal_intent_{goal_id}_v{index}",
                goal_id,
                index,
                f"历史目标 {index}",
                text,
                TS,
            ),
        )
    conn.execute(
        """
        INSERT INTO goal_lifecycle_events (
          id, goal_id, event_kind, from_status, to_status, note, occurred_at, created_at
        ) VALUES (?, ?, 'created', NULL, 'active', NULL, ?, ?);
        """,
        (f"goal_lifecycle_{goal_id}_created", goal_id, TS, TS),
    )
    conn.execute(
        """
        INSERT INTO goal_lifecycle_events (
          id, goal_id, event_kind, from_status, to_status, note, occurred_at, created_at
        ) VALUES (?, ?, 'completed', 'active', 'completed', NULL, ?, ?);
        """,
        (f"goal_lifecycle_{goal_id}_completed", goal_id, TS, TS),
    )


# ---------------------------------------------------------------------------
# Migration and table shape
# ---------------------------------------------------------------------------


def test_fresh_database_creates_the_table_the_guards_and_records_the_step(
    db_path: Path,
) -> None:
    assert set(CONFIRMATION_TABLES) == {TABLE}
    assert set(CONFIRMATION_TABLES) <= migrations.created_tables()
    assert TABLE in _tables(db_path)
    assert [version for version, _ in _ledger(db_path)].count(STEP) == 1

    with closing(database.get_connection(db_path)) as conn:
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({TABLE})")}
        triggers = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?",
                (TABLE,),
            )
        }
        rows = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    assert columns == CONTRACTED_COLUMNS, "no lifecycle/status column is added here"
    assert triggers == {
        "goal_completion_confirmations_no_update",
        "goal_completion_confirmations_no_delete",
        "goal_completion_confirmations_insert_guard",
    }
    assert rows == 0, "a fresh install invents no confirmation"


def test_the_step_is_registered_right_after_the_artifact_step() -> None:
    versions = [migration.version for migration in migrations.registered()]
    assert versions.index(STEP) == versions.index("0012_artifacts") + 1


def test_the_composite_foreign_key_targets_the_existing_version_unique_key(
    db_path: Path,
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        keys = [
            (row["table"], row["from"], row["to"])
            for row in conn.execute(f"PRAGMA foreign_key_list({TABLE})")
        ]
    assert ("goal_intent_versions", "intent_version_id", "id") in keys
    assert ("goal_intent_versions", "goal_id", "goal_id") in keys, (
        "the version reference is composite, so the version must belong to the goal"
    )
    assert ("goals", "goal_id", "id") in keys


def test_upgrading_an_0012_installation_adds_the_table_and_keeps_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Deliberately not the ``db_path`` fixture: this install has to stop at 0012
    # first, like a shipped build that predates the confirmation table.
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    through_0012 = tuple(
        migration for migration in real_registered() if migration.version <= "0012_artifacts"
    )
    assert through_0012, "the fixture install must have the earlier steps"

    monkeypatch.setattr(migrations, "registered", lambda: through_0012)
    database.init_database(db_path)
    assert STEP not in [version for version, _ in _ledger(db_path)]
    assert TABLE not in _tables(db_path)

    # The 0012 build wrote exactly these rows for a goal it completed.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_completed_goal(conn, "goal_from_0012")
        conn.commit()
    history_before = _history_snapshot(db_path)

    # The next start applies every step this build registers after 0012, in
    # registry order: 0013 (and whatever later steps exist today, e.g. 0014).
    # The expected tail comes from the registry, never from a literal version, so
    # allocating the next migration number does not falsify this test.
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    assert [version for version, _ in _ledger(db_path)].count(STEP) == 1
    applied_after_0012 = [
        version for version, _ in _ledger(db_path) if version > "0012_artifacts"
    ]
    registered_after_0012 = [
        migration.version for migration in real_registered() if migration.version > "0012_artifacts"
    ]
    assert applied_after_0012 == registered_after_0012
    assert TABLE in _tables(db_path)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0] == 0, (
            "the upgrade must not backfill a completion nobody confirmed"
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _history_snapshot(db_path) == history_before, (
        "no existing goals/intent/event row may be updated or deleted"
    )


def test_repeated_init_neither_duplicates_the_table_nor_redates_the_ledger(
    db_path: Path,
) -> None:
    created = _create(db_path)
    goals.change_lifecycle(created["id"], db_path=db_path, target_status="completed")
    before_ledger = _ledger(db_path)
    before_rows = [tuple(row) for row in _confirmation_rows(db_path, created["id"])]

    database.init_database(db_path)
    database.init_database(db_path)

    assert _ledger(db_path) == before_ledger
    assert TABLE in _tables(db_path)
    assert [tuple(row) for row in _confirmation_rows(db_path, created["id"])] == before_rows
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


# ---------------------------------------------------------------------------
# Database-level constraints
# ---------------------------------------------------------------------------


def test_a_confirmation_must_name_a_version_of_the_same_goal(db_path: Path) -> None:
    first = _create(db_path, name="目标 A")
    second = _create(db_path, name="目标 B")

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            insert_completion_confirmation(
                conn,
                id="goal_confirmation_cross_goal",
                goal_id=first["id"],
                confirmation_no=1,
                intent_version_id=second["intent"]["id"],
                confirmed_at=TS,
                created_at=TS,
            )
        conn.rollback()

    assert _confirmation_rows(db_path, first["id"]) == []


def test_a_confirmation_must_name_an_existing_version(db_path: Path) -> None:
    created = _create(db_path)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            insert_completion_confirmation(
                conn,
                id="goal_confirmation_dangling",
                goal_id=created["id"],
                confirmation_no=1,
                intent_version_id="goal_intent_does_not_exist",
                confirmed_at=TS,
                created_at=TS,
            )
        conn.rollback()

    assert _confirmation_rows(db_path, created["id"]) == []


def test_confirmation_numbers_are_sequential_per_goal(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    version_one = created["intent"]["id"]
    version_two = goals.update_goal(
        goal_id, db_path=db_path, completion_criteria="能独立讲清 20 个章节"
    )["goal"]["intent"]["id"]

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")

        def insert(number: int, version_id: str, identifier: str) -> None:
            insert_completion_confirmation(
                conn,
                id=identifier,
                goal_id=goal_id,
                confirmation_no=number,
                intent_version_id=version_id,
                confirmed_at=TS,
                created_at=TS,
            )

        with pytest.raises(sqlite3.IntegrityError, match="must be the next one"):
            insert(2, version_one, "goal_confirmation_gap")
        insert(1, version_one, "goal_confirmation_one")
        with pytest.raises(sqlite3.IntegrityError, match="must be the next one"):
            insert(1, version_two, "goal_confirmation_repeat_number")
        insert(2, version_two, "goal_confirmation_two")
        conn.commit()

    assert [row["confirmation_no"] for row in _confirmation_rows(db_path, goal_id)] == [1, 2]


def test_the_same_version_cannot_be_confirmed_twice(db_path: Path) -> None:
    created = _create(db_path)
    goals.change_lifecycle(created["id"], db_path=db_path, target_status="completed")

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
            insert_completion_confirmation(
                conn,
                id="goal_confirmation_duplicate",
                goal_id=created["id"],
                confirmation_no=2,
                intent_version_id=created["intent"]["id"],
                confirmed_at=TS,
                created_at=TS,
            )
        conn.rollback()

    assert len(_confirmation_rows(db_path, created["id"])) == 1


def test_confirmations_cannot_be_updated_or_deleted(db_path: Path) -> None:
    created = _create(db_path)
    goals.change_lifecycle(created["id"], db_path=db_path, target_status="completed")
    row = _confirmation_rows(db_path, created["id"])[0]

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(f"UPDATE {TABLE} SET confirmed_at = 'x' WHERE id = ?", (row["id"],))
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(f"DELETE FROM {TABLE} WHERE id = ?", (row["id"],))
        conn.rollback()

    assert tuple(_confirmation_rows(db_path, created["id"])[0]) == tuple(row)


# ---------------------------------------------------------------------------
# The single write point
# ---------------------------------------------------------------------------


def test_completing_a_goal_records_the_version_that_was_current_then(
    db_path: Path,
) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    # A second version exists before completion, so "the version that was current"
    # is observable instead of accidentally equal to version 1.
    edited = goals.update_goal(goal_id, db_path=db_path, deadline="2026-03-01")

    completed = goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")

    detail = completed["goal"]
    rows = _confirmation_rows(db_path, goal_id)
    assert len(rows) == 1
    confirmation = rows[0]
    assert confirmation["intent_version_id"] == edited["goal"]["intent"]["id"]
    assert confirmation["intent_version_id"] != created["intent"]["id"]
    assert confirmation["confirmation_no"] == 1
    assert confirmation["id"].startswith("goal_confirmation_")
    assert confirmation["confirmed_at"] == detail["completionConfirmation"]["confirmedAt"]
    assert confirmation["confirmed_at"] == detail["lifecycleEvents"][-1]["occurredAt"]
    assert detail["completionConfirmation"] == {
        "intentVersionId": edited["goal"]["intent"]["id"],
        "confirmedAt": confirmation["confirmed_at"],
        "status": "confirmed",
    }
    assert detail["lifecycleStatus"] == "completed"


def test_a_goal_completed_without_any_intent_version_stays_unknown(db_path: Path) -> None:
    # A goal only the strict Slice-1A model knows: identity row, no intent version.
    with closing(database.get_connection(db_path)) as conn:
        insert_goal(conn, id="goal_strict_only", created_at=TS)
        conn.commit()

    completed = goals.change_lifecycle(
        "goal_strict_only", db_path=db_path, target_status="completed"
    )

    assert completed["status"] == goals.APPLIED
    assert completed["goal"]["lifecycleStatus"] == "completed"
    assert completed["goal"]["intent"] is None
    assert completed["goal"]["completionConfirmation"] == {
        "intentVersionId": None,
        "confirmedAt": None,
        "status": "unknown",
    }
    assert _confirmation_rows(db_path, "goal_strict_only") == [], (
        "there is no version to bind, and none is invented"
    )


def test_a_historical_completion_without_a_confirmation_row_reads_as_unknown(
    db_path: Path,
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_completed_goal(conn, "goal_legacy_unknown")
        conn.commit()

    detail = _detail(db_path, "goal_legacy_unknown")

    assert detail["lifecycleStatus"] == "completed"
    assert detail["intent"]["versionNo"] == 2
    assert detail["completionConfirmation"] == {
        "intentVersionId": None,
        "confirmedAt": None,
        "status": "unknown",
    }
    assert _confirmation_rows(db_path, "goal_legacy_unknown") == []
    # Both versions share the completion timestamp, so a timestamp heuristic would
    # have to claim one of them. The read claims neither.
    assert detail["lifecycleEvents"][-1]["occurredAt"] == detail["intentVersions"][0]["createdAt"]


def test_editing_the_criteria_after_completion_requires_reconfirmation(
    db_path: Path,
) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    confirmed_version = created["intent"]["id"]
    completed = goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    confirmed_at = completed["goal"]["completionConfirmation"]["confirmedAt"]

    updated = goals.update_goal(
        goal_id, db_path=db_path, completion_criteria="能独立讲清 20 个章节"
    )

    assert updated["goal"]["lifecycleStatus"] == "completed", (
        "a later edit does not rewrite the completion"
    )
    assert updated["goal"]["intent"]["id"] != confirmed_version
    assert updated["goal"]["completionConfirmation"] == {
        "intentVersionId": confirmed_version,
        "confirmedAt": confirmed_at,
        "status": "reconfirm_required",
    }
    rows = _confirmation_rows(db_path, goal_id)
    assert len(rows) == 1, "appending a version must not add or rewrite a confirmation"
    assert rows[0]["intent_version_id"] == confirmed_version
    assert rows[0]["confirmation_no"] == 1


def test_completing_twice_writes_one_confirmation(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")

    repeated = goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")

    assert repeated["status"] == goals.UNCHANGED
    assert len(_confirmation_rows(db_path, goal_id)) == 1
    assert _confirmation_rows(db_path, goal_id)[0]["confirmation_no"] == 1


def test_archiving_keeps_the_confirmation_and_the_completion_semantics(
    db_path: Path,
) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")

    archived = goals.change_lifecycle(goal_id, db_path=db_path, target_status="archived")

    assert archived["status"] == goals.APPLIED
    assert archived["goal"]["lifecycleStatus"] == "archived"
    assert archived["goal"]["completionConfirmation"]["status"] == "confirmed"
    assert [
        event["eventKind"] for event in archived["goal"]["lifecycleEvents"]
    ] == ["created", "completed", "archived"]
    assert len(_confirmation_rows(db_path, goal_id)) == 1


def test_the_newest_confirmation_is_decided_by_number_not_by_timestamp(
    db_path: Path,
) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    second_version = goals.update_goal(
        goal_id, db_path=db_path, completion_criteria="能独立讲清 20 个章节"
    )["goal"]["intent"]["id"]
    assert _detail(db_path, goal_id)["completionConfirmation"]["status"] == (
        "reconfirm_required"
    )

    # A second confirmation whose wall clock is *older* than the first one: if the
    # read ordered by ``confirmed_at`` it would still answer "reconfirm_required".
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        insert_completion_confirmation(
            conn,
            id="goal_confirmation_second",
            goal_id=goal_id,
            confirmation_no=2,
            intent_version_id=second_version,
            confirmed_at="1999-01-01T00:00:00+00:00",
            created_at="1999-01-01T00:00:00+00:00",
        )
        conn.commit()

    assert _detail(db_path, goal_id)["completionConfirmation"] == {
        "intentVersionId": second_version,
        "confirmedAt": "1999-01-01T00:00:00+00:00",
        "status": "confirmed",
    }
    assert [row["confirmation_no"] for row in _confirmation_rows(db_path, goal_id)] == [1, 2]


# ---------------------------------------------------------------------------
# Read paths and unchanged vocabulary
# ---------------------------------------------------------------------------


def _row_counts(path: Path) -> dict[str, int]:
    with closing(database.get_readonly_connection(path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (*HISTORY_TABLES, TABLE)
        }


def test_reading_goals_never_writes_the_confirmation_table(db_path: Path) -> None:
    created = _create(db_path)
    goals.change_lifecycle(created["id"], db_path=db_path, target_status="completed")
    goals.update_goal(created["id"], db_path=db_path, completion_criteria="新条件")
    before_counts = _row_counts(db_path)
    before_bytes = db_path.read_bytes()
    before_ledger = _ledger(db_path)

    for _ in range(3):
        detail = _detail(db_path, created["id"])
        listing = goals.list_goals(db_path=db_path)

    assert detail["completionConfirmation"]["status"] == "reconfirm_required"
    assert listing["total"] == 1
    assert _row_counts(db_path) == before_counts
    assert db_path.read_bytes() == before_bytes, "a GET must not rewrite the database"
    assert _ledger(db_path) == before_ledger

    with closing(database.get_readonly_connection(db_path)) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"INSERT INTO {TABLE} (id) VALUES ('nope')")


def test_the_api_detail_exposes_the_derived_field_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    api_app = FastAPI()
    api_app.include_router(goals_router, prefix="/api")
    client = TestClient(api_app)

    created = client.post("/api/goals", json={"name": "两套听力", "goalKind": "exam"}).json()
    goal_id = created["id"]
    completed = client.post(f"/api/goals/{goal_id}/lifecycle", json={"status": "completed"})
    assert completed.status_code == 200, completed.text

    before_bytes = db_path.read_bytes()
    detail = client.get(f"/api/goals/{goal_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert db_path.read_bytes() == before_bytes

    assert body["lifecycleStatus"] == "completed"
    assert body["completionConfirmation"] == completed.json()["goal"]["completionConfirmation"]
    assert body["completionConfirmation"]["status"] == "confirmed"
    assert body["completionConfirmation"]["intentVersionId"] == body["intent"]["id"]
    # Additive: every key the contract already promised is still there.
    assert set(body) >= {
        "id",
        "createdAt",
        "intentStatus",
        "intent",
        "intentVersions",
        "lifecycleStatus",
        "lifecycleEvents",
        "capabilities",
        "phases",
        "planRevisions",
        "plan",
        "strictModel",
    }
    assert set(client.get("/api/goals").json()["goals"][0]) >= {
        "completionConfirmation",
        "lifecycleStatus",
    }


def test_list_goals_reports_the_same_derived_state(db_path: Path) -> None:
    confirmed = _create(db_path, name="已确认")
    stale = _create(db_path, name="需重新确认")
    untouched = _create(db_path, name="进行中")
    for goal_id in (confirmed["id"], stale["id"]):
        goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    goals.update_goal(stale["id"], db_path=db_path, completion_criteria="改过的条件")

    summaries = {goal["id"]: goal for goal in goals.list_goals(db_path=db_path)["goals"]}

    assert summaries[confirmed["id"]]["completionConfirmation"]["status"] == "confirmed"
    assert summaries[stale["id"]]["completionConfirmation"]["status"] == "reconfirm_required"
    assert summaries[untouched["id"]]["completionConfirmation"] == {
        "intentVersionId": None,
        "confirmedAt": None,
        "status": "unknown",
    }
    for goal_id, summary in summaries.items():
        assert summary["completionConfirmation"] == _detail(db_path, goal_id)[
            "completionConfirmation"
        ]


def test_the_lifecycle_vocabulary_is_unchanged(db_path: Path) -> None:
    assert goals.LIFECYCLE_STATUSES == frozenset(
        {"active", "paused", "completed", "archived"}
    )
    assert dict(goals.ALLOWED_LIFECYCLE_TRANSITIONS) == {
        "active": frozenset({"paused", "completed", "archived"}),
        "paused": frozenset({"active", "completed", "archived"}),
        "completed": frozenset({"archived"}),
        "archived": frozenset(),
    }
    assert goals._EVENT_FOR_STATUS == {
        "active": "resumed",
        "paused": "paused",
        "completed": "completed",
        "archived": "archived",
    }

    with closing(database.get_connection(db_path)) as conn:
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("goal_lifecycle_events",),
        ).fetchone()[0]
    assert (
        "event_kind IN ('created', 'resumed', 'paused', 'completed', 'archived')" in ddl
    ), "the event_kind enum still has exactly the five historical values"
    assert "archived" in ddl


# ---------------------------------------------------------------------------
# The explicit confirmation write point (ADR 2026-11-08, plan A)
#
# ``confirm_completion`` is the second writer: ``change_lifecycle`` records the
# version at the moment of completion, this one appends the assertion the user
# makes later, so ``reconfirm_required`` is resolvable. The decision order is
# existence -> completed -> "this version already confirmed?" -> current version
# -> confirmation number -> append, all inside one ``BEGIN IMMEDIATE``.
# ---------------------------------------------------------------------------


def _confirm(db_path: Path, goal_id: str, **kwargs) -> dict:
    return goals.confirm_completion(goal_id, db_path=db_path, **kwargs)


def _state(db_path: Path, goal_id: str) -> dict:
    return goals.get_goal(goal_id, db_path=db_path)["completionConfirmation"]


def test_an_unknown_goal_is_a_404_even_when_the_version_is_missing(
    db_path: Path,
) -> None:
    """ADR §4 step 1 wins: a missing goal is 404, not a parameter 422.

    Ordering that answers 422 first would let a caller tell "this goal id exists
    but my body is wrong" from "this goal id does not exist" without ever
    touching a real goal.
    """
    # ``None`` is what the HTTP layer sends for an omitted field; the service
    # argument itself is required, so only the API can produce it.
    for body in ({"expected_intent_version_no": None}, {"expected_intent_version_no": 0}):
        with pytest.raises(goals.GoalError) as caught:
            _confirm(db_path, "goal_absent", **body)
        assert caught.value.code == "RESOURCE_NOT_FOUND", body
        assert caught.value.status == 404, body
    assert _confirmation_rows(db_path, "goal_absent") == []


def test_confirming_the_current_version_after_an_edit_is_applied(db_path: Path) -> None:
    """① applied appends MAX+1 and the derived state becomes ``confirmed``."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    edited = goals.update_goal(
        goal_id, db_path=db_path, completion_criteria="能独立讲清 20 个章节"
    )
    current = edited["goal"]["intent"]
    assert _state(db_path, goal_id)["status"] == "reconfirm_required"

    result = _confirm(
        db_path,
        goal_id,
        expected_intent_version_no=current["versionNo"],
        expected_confirmation_no=1,
    )

    assert result["status"] == goals.APPLIED
    assert result["confirmation"]["confirmationNo"] == 2
    assert result["confirmation"]["intentVersionId"] == current["id"]
    assert result["confirmation"]["id"].startswith("goal_confirmation_")
    rows = _confirmation_rows(db_path, goal_id)
    assert [row["confirmation_no"] for row in rows] == [1, 2]
    assert rows[1]["intent_version_id"] == current["id"]
    assert rows[1]["confirmed_at"] == result["confirmation"]["confirmedAt"]
    assert result["goal"]["completionConfirmation"] == {
        "intentVersionId": current["id"],
        "confirmedAt": result["confirmation"]["confirmedAt"],
        "status": "confirmed",
    }
    # The confirmation moves no lifecycle state and appends no event.
    assert result["goal"]["lifecycleStatus"] == "completed"
    assert [
        event["eventKind"] for event in result["goal"]["lifecycleEvents"]
    ] == ["created", "completed"]
    assert _state(db_path, goal_id)["status"] == "confirmed"


def test_the_same_version_cannot_be_confirmed_twice_through_the_endpoint(
    db_path: Path,
) -> None:
    """② an identical confirmation is ``already_confirmed``, never a second row."""
    created = _create(db_path)
    goal_id = created["id"]
    completed = goals.change_lifecycle(
        goal_id, db_path=db_path, target_status="completed"
    )
    version_no = created["intent"]["versionNo"]
    first = {
        **completed["goal"]["completionConfirmation"],
        "confirmationNo": 1,
    }
    before = [tuple(row) for row in _confirmation_rows(db_path, goal_id)]

    second = _confirm(db_path, goal_id, expected_intent_version_no=version_no)

    assert second["status"] == goals.COMPLETION_CONFIRMATION_ALREADY_CONFIRMED
    assert second["confirmation"]["confirmationNo"] == first["confirmationNo"]
    assert second["confirmation"]["intentVersionId"] == first["intentVersionId"]
    assert second["confirmation"]["confirmedAt"] == first["confirmedAt"]
    assert [tuple(row) for row in _confirmation_rows(db_path, goal_id)] == before
    assert second["goal"]["completionConfirmation"]["status"] == "confirmed"


def test_an_identical_replay_returns_the_same_confirmation_row(db_path: Path) -> None:
    """⑩ a byte-identical retry is idempotent even after the number advanced."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    goals.update_goal(goal_id, db_path=db_path, completion_criteria="改过的条件")
    version_no = _detail(db_path, goal_id)["intent"]["versionNo"]
    body = {"expected_intent_version_no": version_no, "expected_confirmation_no": 1}
    first = _confirm(db_path, goal_id, **body)
    snapshot = [tuple(row) for row in _confirmation_rows(db_path, goal_id)]

    replay = _confirm(db_path, goal_id, **body)

    assert first["status"] == goals.APPLIED
    assert replay["status"] == goals.COMPLETION_CONFIRMATION_ALREADY_CONFIRMED
    assert replay["confirmation"] == first["confirmation"]
    assert [tuple(row) for row in _confirmation_rows(db_path, goal_id)] == snapshot


def test_a_superseded_intent_version_is_a_409_and_writes_nothing(db_path: Path) -> None:
    """⑤ the version the client read is no longer current."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    stale = goals.update_goal(
        goal_id, db_path=db_path, completion_criteria="第一版条件"
    )["goal"]["intent"]
    assert _state(db_path, goal_id)["status"] == "reconfirm_required"
    # Another caller moves on to version 3 after we read version 2.
    goals.update_goal(goal_id, db_path=db_path, completion_criteria="第二版条件")
    before = [tuple(row) for row in _confirmation_rows(db_path, goal_id)]

    with pytest.raises(goals.GoalError) as raised:
        _confirm(db_path, goal_id, expected_intent_version_no=stale["versionNo"])

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.status == 409
    assert [tuple(row) for row in _confirmation_rows(db_path, goal_id)] == before
    assert _state(db_path, goal_id)["status"] == "reconfirm_required"


def test_a_stale_confirmation_number_is_a_409(db_path: Path) -> None:
    """Step 5: a number that is not ``MAX(confirmation_no)`` blocks the append."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    goals.update_goal(goal_id, db_path=db_path, completion_criteria="改过的条件")
    version_no = _detail(db_path, goal_id)["intent"]["versionNo"]

    with pytest.raises(goals.GoalError) as raised:
        _confirm(
            db_path,
            goal_id,
            expected_intent_version_no=version_no,
            expected_confirmation_no=7,
        )

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.status == 409
    assert len(_confirmation_rows(db_path, goal_id)) == 1


def test_confirming_a_goal_that_is_not_completed_is_refused(db_path: Path) -> None:
    """④ confirmation only means something for a finished goal."""
    created = _create(db_path)
    goal_id = created["id"]
    version_no = created["intent"]["versionNo"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="paused")

    for status in ("paused", "archived"):
        if status == "archived":
            goals.change_lifecycle(goal_id, db_path=db_path, target_status=status)
        with pytest.raises(goals.GoalError) as raised:
            _confirm(db_path, goal_id, expected_intent_version_no=version_no)
        assert raised.value.code == "INVALID_LIFECYCLE_TRANSITION"
        assert raised.value.status == 422
        assert _confirmation_rows(db_path, goal_id) == []

    assert _state(db_path, goal_id)["status"] == "unknown"
    assert _detail(db_path, goal_id)["lifecycleStatus"] == "archived"


def test_a_goal_without_any_intent_version_cannot_be_confirmed(db_path: Path) -> None:
    """⑪ a strict-model-only goal has nothing to confirm and nothing is invented."""
    with closing(database.get_connection(db_path)) as conn:
        insert_goal(conn, id="goal_strict_only", created_at=TS)
        conn.commit()
    goals.change_lifecycle("goal_strict_only", db_path=db_path, target_status="completed")

    with pytest.raises(goals.GoalError) as raised:
        _confirm(db_path, "goal_strict_only", expected_intent_version_no=1)

    assert raised.value.code == "INVALID_LIFECYCLE_TRANSITION"
    assert raised.value.status == 422
    assert _confirmation_rows(db_path, "goal_strict_only") == []
    with closing(database.get_connection(db_path)) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM goal_intent_versions WHERE goal_id = ?;",
                ("goal_strict_only",),
            ).fetchone()[0]
            == 0
        ), "no intent version is created to make the request succeed"
    assert _state(db_path, "goal_strict_only")["status"] == "unknown"


def test_a_historical_completed_goal_is_not_backfilled_and_is_confirmed_once(
    db_path: Path,
) -> None:
    """⑦ reads never backfill; the user's own first confirmation is a new fact."""
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_completed_goal(conn, "goal_legacy_unknown")
        conn.commit()
    history_before = _history_snapshot(db_path)
    before_bytes = db_path.read_bytes()

    for _ in range(2):
        legacy = _detail(db_path, "goal_legacy_unknown")
    assert legacy["completionConfirmation"]["status"] == "unknown"
    assert _confirmation_rows(db_path, "goal_legacy_unknown") == []
    assert db_path.read_bytes() == before_bytes, "a GET must not backfill the table"

    version_no = legacy["intent"]["versionNo"]
    result = _confirm(
        db_path, "goal_legacy_unknown", expected_intent_version_no=version_no
    )

    assert result["status"] == goals.APPLIED
    rows = _confirmation_rows(db_path, "goal_legacy_unknown")
    assert len(rows) == 1
    assert rows[0]["confirmation_no"] == 1
    assert rows[0]["intent_version_id"] == legacy["intent"]["id"]
    confirmed_at = rows[0]["confirmed_at"]
    assert confirmed_at != TS, "the old completion time is never reused as an assertion"
    age = abs((datetime.now(UTC) - datetime.fromisoformat(confirmed_at)).total_seconds())
    assert age < 60, f"confirmed_at records this confirmation, not the old completion: {age}"
    assert result["goal"]["lifecycleEvents"][-1]["occurredAt"] == TS, (
        "the historical completion event keeps its own timestamp"
    )
    assert result["goal"]["completionConfirmation"] == {
        "intentVersionId": legacy["intent"]["id"],
        "confirmedAt": confirmed_at,
        "status": "confirmed",
    }
    assert _history_snapshot(db_path) == history_before, (
        "the explicit confirmation only appends a confirmation row"
    )


def test_two_concurrent_confirmations_of_one_version_write_exactly_one_row(
    db_path: Path,
) -> None:
    """⑥ two racing requests: one ``applied``, one ``already_confirmed``."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    goals.update_goal(goal_id, db_path=db_path, completion_criteria="改过的条件")
    version_no = _detail(db_path, goal_id)["intent"]["versionNo"]

    start = threading.Barrier(2)
    results: dict[str, dict] = {}
    failures: list[BaseException] = []

    def worker(name: str) -> None:
        try:
            start.wait(timeout=10)
            results[name] = _confirm(
                db_path, goal_id, expected_intent_version_no=version_no
            )
        except BaseException as exc:  # noqa: BLE001 - reported as a test failure
            failures.append(exc)

    threads = [
        threading.Thread(target=worker, args=(name,), name=name)
        for name in ("first", "second")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert failures == [], f"neither request may fail: {failures}"
    assert sorted(result["status"] for result in results.values()) == sorted(
        [goals.APPLIED, goals.COMPLETION_CONFIRMATION_ALREADY_CONFIRMED]
    ), "a 409 could also leave exactly one row, so the statuses are asserted"
    rows = _confirmation_rows(db_path, goal_id)
    assert [row["confirmation_no"] for row in rows] == [1, 2]
    applied = next(r for r in results.values() if r["status"] == goals.APPLIED)
    replayed = next(
        r
        for r in results.values()
        if r["status"] == goals.COMPLETION_CONFIRMATION_ALREADY_CONFIRMED
    )
    assert replayed["confirmation"] == applied["confirmation"]
    assert rows[1]["id"] == applied["confirmation"]["id"]


def test_only_a_duplicate_version_conflict_may_answer_already_confirmed(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``IntegrityError`` whitelist (ADR §4.6), with a goal that qualifies."""
    created = _create(db_path)
    goal_id = created["id"]
    goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    goals.update_goal(goal_id, db_path=db_path, completion_criteria="改过的条件")
    version_no = _detail(db_path, goal_id)["intent"]["versionNo"]
    before = len(_confirmation_rows(db_path, goal_id))

    def fail(message: str):
        def raiser(*_args, **_kwargs) -> None:
            raise sqlite3.IntegrityError(message)

        return raiser

    # A conflicting number is a concurrent writer / parameter defect, not a replay.
    monkeypatch.setattr(
        goals,
        "insert_completion_confirmation",
        fail(
            "UNIQUE constraint failed: goal_completion_confirmations.goal_id, "
            "goal_completion_confirmations.confirmation_no"
        ),
    )
    with pytest.raises(sqlite3.IntegrityError):
        _confirm(db_path, goal_id, expected_intent_version_no=version_no)
    assert len(_confirmation_rows(db_path, goal_id)) == before

    # A duplicate-version conflict with no row to read back is still a failure.
    monkeypatch.setattr(
        goals,
        "insert_completion_confirmation",
        fail(
            "UNIQUE constraint failed: goal_completion_confirmations.goal_id, "
            "goal_completion_confirmations.intent_version_id"
        ),
    )
    with pytest.raises(sqlite3.IntegrityError):
        _confirm(db_path, goal_id, expected_intent_version_no=version_no)
    assert len(_confirmation_rows(db_path, goal_id)) == before

    # Only "the row is really there" turns the same conflict into a replay.
    def insert_then_conflict(*args, **kwargs) -> None:
        insert_completion_confirmation(*args, **kwargs)
        raise sqlite3.IntegrityError(
            "UNIQUE constraint failed: goal_completion_confirmations.goal_id, "
            "goal_completion_confirmations.intent_version_id"
        )

    monkeypatch.setattr(goals, "insert_completion_confirmation", insert_then_conflict)
    result = _confirm(db_path, goal_id, expected_intent_version_no=version_no)

    assert result["status"] == goals.COMPLETION_CONFIRMATION_ALREADY_CONFIRMED
    assert result["confirmation"]["confirmationNo"] == before + 1
    assert len(_confirmation_rows(db_path, goal_id)) == before + 1
