"""0012_artifacts: the teaching-artifact table and its run index.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §6.1 (DDL) and §3 (one
transaction per step, recorded in ``schema_migrations``).

These tests hold the *database* invariants only: the table exists with the
contracted columns, the two closed sets (``kind``, ``ephemeral``) are enforced by
SQLite rather than by a caller's good manners, and an installation that stopped
at 0011 picks the step up on its next start without a second ledger row. Artifact
repositories, services and HTTP handlers are other Work's files and are not
exercised here.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.migrations.m0012_artifacts import TABLES as ARTIFACT_TABLES

ARTIFACTS_STEP = "0012_artifacts"

CONTRACTED_COLUMNS = {
    "id",
    "kind",
    "title",
    "renderer_kind",
    "schema_version",
    "catalog_version",
    "raw",
    "document_json",
    "sources_json",
    "ephemeral",
    "revision",
    "run_id",
    # 0018 adds the optional practice binding: a card that exercises one stored
    # question is the only shape whose submission can become weakness evidence.
    "practice_question_id",
    # 0019 adds the verified option binding a choice submission is checked against.
    "practice_choice_json",
    "created_at",
    "updated_at",
}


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


def _tables(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def _insert(conn: sqlite3.Connection, **overrides: object) -> None:
    row: dict[str, object] = {
        "id": "art_" + "0" * 32,
        "kind": "openui",
        "title": "二分查找的直觉",
        "renderer_kind": "openui",
        "schema_version": 1,
        "catalog_version": 1,
        "raw": "{\"component\":\"Stack\"}",
        "document_json": "{\"component\":\"Stack\"}",
        "created_at": "2026-11-06T00:00:00+00:00",
        "updated_at": "2026-11-06T00:00:00+00:00",
    }
    row.update(overrides)
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    conn.execute(
        f"INSERT INTO artifacts ({columns}) VALUES ({placeholders})",
        tuple(row.values()),
    )


# ---------------------------------------------------------------------------
# Fresh install
# ---------------------------------------------------------------------------


def test_fresh_database_creates_the_table_the_index_and_records_the_step(
    db_path: Path,
) -> None:
    assert ARTIFACTS_STEP in _ledger(db_path)
    assert set(ARTIFACT_TABLES) == {"artifacts"}
    assert set(ARTIFACT_TABLES) <= _tables(db_path)

    with closing(database.get_connection(db_path)) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(artifacts)")}
        indexes = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        index_columns = [
            row["name"] for row in conn.execute("PRAGMA index_info(idx_artifacts_run_id)")
        ]
        rows = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    assert columns == CONTRACTED_COLUMNS, "the contracted column set is the whole table"
    assert "idx_artifacts_run_id" in indexes
    assert index_columns == ["run_id"]
    assert rows == 0, "a fresh install starts with no artifacts"


def test_the_step_is_registered_after_the_backup_ledger() -> None:
    versions = [migration.version for migration in migrations.registered()]
    assert versions.index(ARTIFACTS_STEP) == versions.index("0011_backups") + 1


def test_the_closed_sets_are_rejected_by_the_database(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed: kind"):
            _insert(conn, kind="markdown")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed: ephemeral"):
            _insert(conn, ephemeral=2)
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed: revision"):
            _insert(conn, revision=0)
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0


def test_the_contracts_defaults_apply(db_path: Path) -> None:
    """`ephemeral`, `revision` and `sources_json` default themselves."""
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO artifacts (id, kind, title, renderer_kind, schema_version,"
            " catalog_version, raw, document_json, created_at, updated_at)"
            " VALUES ('art_" + "1" * 32 + "', 'lesson', '标题', 'lesson', 1, 1,"
            " '原文', '{}', 't', 't')"
        )
        conn.commit()
        row = conn.execute(
            "SELECT ephemeral, revision, sources_json, run_id FROM artifacts"
        ).fetchone()

    assert (row["ephemeral"], row["revision"], row["sources_json"]) == (0, 1, "[]")
    assert row["run_id"] is None, "an artifact created outside a run has no run id"


# ---------------------------------------------------------------------------
# Upgrade path and idempotency
# ---------------------------------------------------------------------------


def test_upgrading_an_0011_installation_adds_the_table_and_the_ledger_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Deliberately not the `db_path` fixture: this test starts from an install
    # that stopped at 0011, so it must not have been initialised by 0012 first.
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    through_0011 = tuple(
        migration for migration in real_registered() if migration.version <= "0011_backups"
    )
    assert through_0011, "the fixture install must have the earlier steps"

    # Stop the install at 0011, the state a shipped desktop build is in.
    monkeypatch.setattr(migrations, "registered", lambda: through_0011)
    database.init_database(db_path)
    assert ARTIFACTS_STEP not in _ledger(db_path)
    assert "artifacts" not in _tables(db_path)

    # The next start with 0012 registered applies exactly that one step.
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        ledger = [
            (row["version"], row["applied_at"])
            for row in conn.execute(
                "SELECT version, applied_at FROM schema_migrations WHERE version = ?",
                (ARTIFACTS_STEP,),
            )
        ]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    assert len(ledger) == 1, "exactly one ledger row"
    assert ledger[0][0] == ARTIFACTS_STEP
    assert ledger[0][1], "the ledger row is stamped with an applied_at timestamp"
    assert "artifacts" in _tables(db_path)
    # Every registered step is applied, in order - not "0012 happens to be the
    # newest step registered", which another migration would silently break.
    assert _ledger(db_path) == list(migrations.baseline_and_steps())


def test_repeated_init_neither_duplicates_nor_redates_the_step(db_path: Path) -> None:
    before = [
        (row["version"], row["applied_at"])
        for row in _ledger_rows(db_path)
    ]
    database.init_database(db_path)
    database.init_database(db_path)

    assert [(row["version"], row["applied_at"]) for row in _ledger_rows(db_path)] == before
    assert _ledger(db_path).count(ARTIFACTS_STEP) == 1


def test_repeated_init_keeps_existing_artifact_rows(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _insert(conn)
        conn.commit()

    database.init_database(db_path)
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        rows = [
            (row["id"], row["kind"], row["document_json"])
            for row in conn.execute("SELECT id, kind, document_json FROM artifacts")
        ]

    assert rows == [("art_" + "0" * 32, "openui", "{\"component\":\"Stack\"}")]


def _ledger_rows(path: Path) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return list(
            conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        )
