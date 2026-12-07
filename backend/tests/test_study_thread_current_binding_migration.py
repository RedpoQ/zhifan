from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service, study_thread_service
from app.services.agent_store_sqlite import create_conversation_in_tx
from app.services.study_thread_scope import source_json
from app.storage import database, migrations
from tests.test_study_thread_service import _seed_source
from tests.test_study_threads_api import _seed_material

SOURCE = {"documentId": "doc-1", "learningUnitId": "unit-1"}
VERSION = "0579_study_thread_current_bindings"
BARE_INSERT_ERROR = "study_threads already has a current binding for this document and learning unit"


def _open(db_path: Path, key: str, source: dict[str, str] = SOURCE) -> dict:
    return study_thread_service.open_unit_thread(
        db_path=db_path, idempotency_key=key, problem_statement="课题", source=source,
    )


def _bare_copy(conn: sqlite3.Connection, thread_id: str) -> None:
    conn.execute(
        """
        INSERT INTO study_threads (id, problem_statement, source_json, created_at, updated_at)
        SELECT 'bare-copy', problem_statement, source_json, created_at, updated_at
        FROM study_threads WHERE id = ?
        """,
        (thread_id,),
    )


def test_bare_insert_cannot_duplicate_the_current_unit_binding(tmp_path: Path) -> None:
    db_path = database.init_database(tmp_path / "index" / "zhifan.sqlite3")
    _seed_material(db_path)
    thread = _open(db_path, "ordinary-open")["bundle"]["thread"]

    with closing(sqlite3.connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match=BARE_INSERT_ERROR) as error:
            _bare_copy(conn, thread["id"])
        assert error.value.sqlite_errorname == "SQLITE_CONSTRAINT_TRIGGER"
        assert conn.execute("SELECT count(*) FROM study_threads").fetchone()[0] == 1
    print(f"{error.value.sqlite_errorname}: {error.value}")


def _seed_legacy_thread(
    db_path: Path, thread_id: str, created_at: str, source: dict[str, str]
) -> tuple[str, str]:
    note_id, conversation_id = f"note-{thread_id}", f"conversation-{thread_id}"
    with database.connection(db_path) as conn:
        note_service.create_note_in_tx(
            conn, title=thread_id, body_markdown=f"私有笔记 {thread_id}", note_id=note_id,
            timestamp=created_at,
        )
        create_conversation_in_tx(
            conn, conversation_id=conversation_id, title=thread_id,
            created_at=created_at, updated_at=created_at,
        )
        conn.execute(
            """
            INSERT INTO study_threads (
                id, problem_statement, source_json, note_id, conversation_id, created_at, updated_at
            ) VALUES (?, '显式课题', ?, ?, ?, ?, ?)
            """,
            (thread_id, source_json(source), note_id, conversation_id, created_at, created_at),
        )
    return note_id, conversation_id


def test_backfill_keeps_the_oldest_ready_explicit_thread_and_replays_without_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    before = tuple(migration for migration in migrations.registered() if migration.version < VERSION)
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "registered", lambda: before)
        database.init_database(db_path)
    _seed_material(db_path)
    frozen_source = {**SOURCE, "contentRevisionId": "rev-1"}
    rows = {}
    for thread_id, created_at, source in (
        ("obsolete", "2025-12-31", {**SOURCE, "contentRevisionId": "rev-0"}),
        ("explicit-oldest", "2026-01-01", frozen_source),
        ("explicit-later", "2026-01-02", frozen_source),
        ("legacy-unversioned", "2026-01-03", SOURCE),
    ):
        note_id, conversation_id = _seed_legacy_thread(db_path, thread_id, created_at, source)
        rows[thread_id] = (source_json(source), note_id, conversation_id)

    with caplog.at_level(logging.WARNING):
        database.init_database(db_path)
    for duplicate in ("explicit-later", "legacy-unversioned"):
        decision = f"id={duplicate!r} retained without current binding; current thread id='explicit-oldest'"
        assert decision in caplog.text
    assert "id='obsolete' retained without current binding" not in caplog.text
    for replay in (False, True):
        if replay:
            with database.connection(db_path) as conn:
                conn.execute("DROP TABLE schema_migrations")
            database.init_database(db_path)
        with database.connection(db_path) as conn:
            stored_rows = conn.execute(
                "SELECT id, source_json, note_id, conversation_id FROM study_threads"
            )
            assert {row[0]: tuple(row)[1:] for row in stored_rows} == rows
            assert [tuple(row) for row in conn.execute(
                "SELECT document_id, learning_unit_id, thread_id FROM study_thread_current_bindings"
            )] == [("doc-1", "unit-1", "explicit-oldest")]
            # The readiness view is schema, not a cached result: a file upgraded
            # from before 0579 must have it, and it reports *every* stored pointer
            # that still resolves. More than one may be ready — that is why a
            # projection table, not the view, decides which one is current.
            assert sorted(row[0] for row in conn.execute(
                "SELECT thread_id FROM study_thread_ready_bindings"
            )) == ["explicit-later", "explicit-oldest", "legacy-unversioned"]
            for _, note_id, conversation_id in rows.values():
                assert conn.execute("SELECT 1 FROM notes WHERE id = ?", (note_id,)).fetchone()
                assert conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            assert conn.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (VERSION,)).fetchone()
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
                conn.execute(
                    "INSERT INTO study_thread_current_bindings VALUES ('doc-1', 'unit-1', 'explicit-later')"
                )
            with pytest.raises(sqlite3.IntegrityError, match=BARE_INSERT_ERROR):
                _bare_copy(conn, "explicit-later")
        opened = _open(db_path, f"open-after-upgrade-{replay}")
        assert opened["status"] == "reused"
        assert opened["bundle"]["thread"]["id"] == "explicit-oldest"
        print(f"ledger replay={replay}, retained={sorted(rows)}, ordinary open=reused explicit-oldest")


def test_current_binding_follows_chunk_membership_and_thread_source(tmp_path: Path) -> None:
    db_path = database.init_database(tmp_path / "index" / "zhifan.sqlite3")
    source = _seed_source(db_path)
    original = _open(db_path, "open-with-chunk", source)["bundle"]["thread"]["id"]
    alternate = study_thread_service.create_thread(
        db_path=db_path, idempotency_key="explicit-without-chunk", problem_statement="另一条", source=SOURCE,
    )["bundle"]["thread"]["id"]
    with database.connection(db_path) as conn:
        conn.execute("UPDATE study_threads SET created_at = '2026-01-01' WHERE id = ?", (original,))
    assert _open(db_path, "before-chunk-edit")["bundle"]["thread"]["id"] == original

    with database.connection(db_path) as conn:
        chunk = tuple(conn.execute("SELECT * FROM chunks WHERE id = 'chunk-1'").fetchone())
        conn.execute("DELETE FROM chunks WHERE id = 'chunk-1'")
    old = study_thread_service.get_thread_bundle(original, db_path=db_path)
    assert old["sourceState"]["detail"] == "chunk_not_in_document"
    assert _open(db_path, "after-chunk-delete")["bundle"]["thread"]["id"] == alternate

    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?)", chunk)
        conn.execute("UPDATE learning_units SET source_refs_json = '[\"ignored\"]' WHERE id = 'unit-1'")
    old = study_thread_service.get_thread_bundle(original, db_path=db_path)
    assert old["sourceState"]["detail"] == "chunk_not_in_learning_unit"
    assert _open(db_path, "after-chunk-unlink")["bundle"]["thread"]["id"] == alternate

    with database.connection(db_path) as conn:
        conn.execute("UPDATE learning_units SET source_refs_json = ? WHERE id = 'unit-1'", ('[{"chunkId":"chunk-1"}]',))
    assert _open(db_path, "after-chunk-relink")["bundle"]["thread"]["id"] == original

    study_thread_service.update_thread(
        original, db_path=db_path, idempotency_key="detach-source", expected_thread_revision=1, source=None,
    )
    assert _open(db_path, "after-thread-detach")["bundle"]["thread"]["id"] == alternate

    with database.connection(db_path) as conn:
        conn.execute("UPDATE study_threads SET deleted_at = '2026-02-01' WHERE id = ?", (alternate,))
    opened = _open(db_path, "after-soft-delete")
    assert opened["status"] == "applied"
    assert opened["bundle"]["thread"]["id"] not in {original, alternate}
