"""0019_choice_evidence: two additive columns, one closed set, no backfill.

Contract: the migration contract in ``app/storage/migrations/__init__.py`` (one
transaction per step, ledger checksum, ``foreign_key_check``) plus the column
semantics documented in ``m0019_choice_evidence``:

* ``weakness_items.evidence_type`` states which class a row is evidence of. It is
  nullable, its set is closed by SQLite, and **nothing is backfilled**: a row
  written before the column keeps ``NULL`` and readers fall back to the
  historical sentence rule (covered in ``test_answer_service``).
* ``artifacts.practice_choice_json`` is the verified option binding a choice
  submission is checked against; ``NULL`` means "no verified option set".
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.migrations.m0019_choice_evidence import (
    CHOICE_COLUMN,
    EVIDENCE_TYPES,
    MIGRATION,
)

STEP = "0019_choice_evidence"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _ledger(path: Path) -> list[str]:
    with closing(database.get_connection(path)) as conn:
        return [
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]


def _columns(path: Path, table: str) -> dict[str, sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return {row["name"]: row for row in conn.execute(f"PRAGMA table_info({table})")}


# ---------------------------------------------------------------------------
# Fresh install
# ---------------------------------------------------------------------------


def test_fresh_database_has_both_columns_and_records_the_step(db_path: Path) -> None:
    assert _ledger(db_path).count(STEP) == 1
    assert _ledger(db_path) == list(migrations.baseline_and_steps())

    evidence = _columns(db_path, "weakness_items")["evidence_type"]
    assert evidence["notnull"] == 0, "a pre-0019 row has no class, so the column is nullable"
    assert evidence["dflt_value"] is None, "no default means no class is invented for old rows"
    assert "practice_choice_json" in _columns(db_path, "artifacts")
    assert _columns(db_path, "artifacts")[CHOICE_COLUMN]["notnull"] == 0


def test_the_evidence_class_set_is_closed_by_the_database(db_path: Path) -> None:
    assert set(EVIDENCE_TYPES) == {"failed_criterion", "hint_dependency"}
    insert = (
        "INSERT INTO weakness_items (id, document_id, learning_unit_id, question_id,"
        " attempt_id, review_status, created_at, updated_at, evidence_type)"
        " VALUES (?, 'd', 'u', 'q', 'a', 'pending', 't', 't', ?)"
    )
    with closing(database.get_connection(db_path)) as conn:
        # The class column is what is under test; the parent rows are not seeded.
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        # A row without a class is valid: that is what every pre-0019 row looks like.
        conn.execute(insert, ("w-null", None))
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
            conn.execute(insert, ("w-bad", "guess"))
        conn.rollback()


# ---------------------------------------------------------------------------
# Upgrade path and idempotency
# ---------------------------------------------------------------------------


def test_upgrading_an_0018_installation_adds_both_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "legacy" / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    through_0018 = tuple(
        migration for migration in real_registered() if migration.version < STEP
    )
    assert through_0018, "the upgrade fixture needs the earlier steps"

    monkeypatch.setattr(migrations, "registered", lambda: through_0018)
    database.init_database(path)
    assert STEP not in _ledger(path)
    assert "evidence_type" not in _columns(path, "weakness_items")
    assert CHOICE_COLUMN not in _columns(path, "artifacts")

    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(path)

    assert _ledger(path).count(STEP) == 1
    assert _columns(path, "weakness_items")["evidence_type"]["notnull"] == 0
    assert CHOICE_COLUMN in _columns(path, "artifacts")
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    # A second start replays nothing and does not fail on a duplicate column.
    database.init_database(path)
    assert _ledger(path).count(STEP) == 1


def test_applying_the_step_again_is_a_no_op(tmp_path: Path) -> None:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        MIGRATION.apply(conn)
        assert conn.in_transaction, "the step must never end the runner's transaction"
        conn.rollback()
    assert "evidence_type" in _columns(path, "weakness_items")
