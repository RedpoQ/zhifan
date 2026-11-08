"""0003_notes: the revision trail is append-only, contiguous and soft-deletable.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §3 (one transaction per
step, recorded in `schema_migrations`) and plan §5.4 (stable note id, integer
revision, Markdown body, no rewrite of history).

These tests assert the *database* invariants. Business decisions (which write is
a replay, what ``expectedRevision`` means, what the caller sees) live in
``tests/test_note_service.py``; api shape lives in ``tests/test_notes_api.py``.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database
from app.storage import migrations
from app.storage.migrations.m0003_notes import TABLES as NOTE_TABLES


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


def _seed_note(conn: sqlite3.Connection, note_id: str = "note-1") -> None:
    conn.execute(
        "INSERT INTO notes (id, current_revision, created_at, updated_at, deleted_at)"
        " VALUES (?, 1, '2026-11-05T00:00:00+00:00', '2026-11-05T00:00:00+00:00', NULL)",
        (note_id,),
    )
    conn.execute(
        "INSERT INTO note_revisions (note_id, revision, title, body_markdown,"
        " idempotency_key, request_fingerprint, created_at)"
        " VALUES (?, 1, '标题', '# 正文', NULL, NULL, '2026-11-05T00:00:00+00:00')",
        (note_id,),
    )


def test_fresh_database_records_the_notes_step_and_creates_both_tables(db_path: Path) -> None:
    assert _ledger(db_path) == list(migrations.baseline_and_steps())
    assert set(NOTE_TABLES) == {"notes", "note_revisions"}
    assert set(NOTE_TABLES) <= _tables(db_path)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_repeated_init_neither_duplicates_nor_redates_the_notes_step(db_path: Path) -> None:
    before = [
        (row["version"], row["applied_at"])
        for row in _ledger_rows(db_path)
    ]
    database.init_database(db_path)
    database.init_database(db_path)
    assert [(row["version"], row["applied_at"]) for row in _ledger_rows(db_path)] == before


def _ledger_rows(path: Path) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return list(
            conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        )


def test_a_revision_row_can_be_neither_updated_nor_deleted(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE note_revisions SET body_markdown = 'rewritten'")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM note_revisions")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute("SELECT body_markdown FROM note_revisions").fetchone()
    assert row["body_markdown"] == "# 正文"


def test_a_note_cannot_be_hard_deleted(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError, match="soft delete"):
            conn.execute("DELETE FROM notes")
        conn.rollback()


def test_revisions_must_be_contiguous_and_start_at_one(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="start at revision 1"):
            conn.execute(
                "INSERT INTO notes (id, current_revision, created_at, updated_at)"
                " VALUES ('note-bad', 2, 'now', 'now')"
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        with pytest.raises(sqlite3.IntegrityError, match="contiguous"):
            conn.execute(
                "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
                " VALUES ('note-1', 3, '跳号', '', 'now')"
            )
        conn.rollback()


def test_a_revision_needs_a_note_and_a_unique_idempotency_key(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="note does not exist"):
            conn.execute(
                "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
                " VALUES ('missing', 1, '孤儿', '', 'now')"
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.commit()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO note_revisions (note_id, revision, title, body_markdown,"
            " idempotency_key, request_fingerprint, created_at)"
            f" VALUES ('note-1', 2, 'v2', '', 'key-1', '{'a' * 64}', 'now')"
        )
        with pytest.raises(sqlite3.IntegrityError, match="idempotency key already used"):
            conn.execute(
                "INSERT INTO note_revisions (note_id, revision, title, body_markdown,"
                " idempotency_key, request_fingerprint, created_at)"
                f" VALUES ('note-1', 3, 'v3', '', 'key-1', '{'b' * 64}', 'now')"
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 1


def test_the_revision_pointer_must_match_an_existing_row_and_advance_by_one(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        with pytest.raises(sqlite3.IntegrityError, match="revision row does not exist"):
            conn.execute("UPDATE notes SET current_revision = 2 WHERE id = 'note-1'")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        with pytest.raises(sqlite3.IntegrityError, match="advance by one"):
            conn.execute("UPDATE notes SET current_revision = 3 WHERE id = 'note-1'")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.execute(
            "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
            " VALUES ('note-1', 2, 'v2', '', 'now')"
        )
        conn.execute("UPDATE notes SET current_revision = 2 WHERE id = 'note-1'")
        conn.commit()
        assert conn.execute(
            "SELECT current_revision FROM notes WHERE id = 'note-1'"
        ).fetchone()[0] == 2


def test_a_soft_deleted_note_takes_no_new_revision_but_can_be_restored(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.execute(
            "UPDATE notes SET deleted_at = '2026-11-06T00:00:00+00:00' WHERE id = 'note-1'"
        )
        conn.commit()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="soft deleted"):
            conn.execute(
                "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
                " VALUES ('note-1', 2, 'v2', '', 'now')"
            )
        conn.rollback()

    # Restoring clears the timestamp without inventing a revision. The service
    # does not expose restore yet (C wave), the schema does not forbid it.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE notes SET deleted_at = NULL WHERE id = 'note-1'")
        conn.commit()
        assert conn.execute("SELECT deleted_at FROM notes WHERE id = 'note-1'").fetchone()[0] is None


def test_notes_keep_created_at_and_id_immutable(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_note(conn)
        conn.commit()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="created_at is immutable"):
            conn.execute("UPDATE notes SET created_at = 'other' WHERE id = 'note-1'")
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="id is immutable"):
            conn.execute("UPDATE notes SET id = 'note-2' WHERE id = 'note-1'")
        conn.rollback()


def test_the_body_lives_only_in_note_revisions(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        note_columns = {row["name"] for row in conn.execute("PRAGMA table_info(notes)")}
        revision_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(note_revisions)")
        }
    assert "body_markdown" not in note_columns
    assert "title" not in note_columns
    assert {"body_markdown", "title", "revision", "note_id"} <= revision_columns
