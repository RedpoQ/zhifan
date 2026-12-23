"""1186: a database that predates the anchor table upgrades without losing a note.

The pair this file owns:

* an empty database reaches the ledger with the table (the fresh-install ordering
  belongs to ``test_migrations_versioned`` / ``test_migration_ledger``);
* a database that already holds notes and their revisions - the shape a pre-#1186
  build left behind - applies the step, keeps every row, and reads those notes
  exactly as before ("没有关联资料" is ``sourceAnchor: null``).

Two guards are asserted here because they are what keeps a stored citation
honest: a rewrite of an anchor row is refused by the database, and an anchor
cannot point at a note that does not exist.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service, note_source_anchor
from app.storage import database, migrations
from app.storage.migrations import m1186_note_source_anchors

pytestmark = pytest.mark.real_migrations

STEP = "1186_note_source_anchors"
STAMP = "2026-11-05T00:00:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _ledger(path: Path) -> list[str]:
    with closing(database.get_connection(path)) as conn:
        return [
            str(row["version"])
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]


def _tables(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def _seed_legacy_note(conn: sqlite3.Connection, note_id: str = "note-legacy") -> None:
    conn.execute(
        "INSERT INTO notes (id, current_revision, created_at, updated_at, deleted_at)"
        " VALUES (?, 1, ?, ?, NULL)",
        (note_id, STAMP, STAMP),
    )
    conn.execute(
        "INSERT INTO note_revisions (note_id, revision, title, body_markdown, created_at)"
        " VALUES (?, 1, '旧笔记', '很久以前写的', ?)",
        (note_id, STAMP),
    )


def test_a_fresh_database_has_the_table_and_records_the_step(db_path: Path) -> None:
    assert _ledger(db_path) == list(migrations.baseline_and_steps())
    assert set(m1186_note_source_anchors.TABLES) <= _tables(db_path)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_source_anchors").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_an_older_database_keeps_its_notes_and_takes_the_new_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "old" / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    older = tuple(step for step in real_registered() if step.version < STEP)
    assert STEP not in {step.version for step in older}

    monkeypatch.setattr(migrations, "registered", lambda: older)
    database.init_database(path)
    assert _ledger(path)[-1] != STEP
    with closing(database.get_connection(path)) as conn:
        _seed_legacy_note(conn)
        conn.commit()

    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(path)

    # This step is applied by the run; later steps may follow it, and this test
    # does not own their order.
    assert STEP in _ledger(path)
    assert "note_source_anchors" in _tables(path)
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM note_source_anchors").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    legacy = note_source_anchor.get_note_with_source_anchor("note-legacy", db_path=path)
    assert legacy["bodyMarkdown"] == "很久以前写的"
    assert legacy["sourceAnchor"] is None, "a historical note states no source, as before"

    database.init_database(path)
    # This step is applied by the run; later steps may follow it, and this test
    # does not own their order.
    assert STEP in _ledger(path)


def test_a_stored_anchor_cannot_be_rewritten_or_orphaned(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _seed_legacy_note(conn)
        conn.commit()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO note_source_anchors (
              note_id, document_id, learning_unit_id, content_revision_id, block_id,
              char_start, char_end, quote, created_at
            ) VALUES ('note-legacy', 'doc-1', 'unit-1', 'rev-1', 'block-1', 0, 3, '引用', ?);
            """,
            (STAMP,),
        )
        conn.commit()

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="frozen"):
            conn.execute(
                "UPDATE note_source_anchors SET content_revision_id = 'rev-2'"
                " WHERE note_id = 'note-legacy'"
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO note_source_anchors (
                  note_id, document_id, learning_unit_id, content_revision_id, block_id,
                  char_start, char_end, quote, created_at
                ) VALUES ('note-absent', 'doc-1', 'unit-1', 'rev-1', 'block-1', 0, 3, '引用', ?);
                """,
                (STAMP,),
            )
        conn.rollback()

    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute("SELECT * FROM note_source_anchors").fetchone()
    assert row["content_revision_id"] == "rev-1"
    assert note_service.get_note("note-legacy", db_path=db_path)["revision"] == 1
