from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import note_service, study_thread_service
from app.services.agent_store_sqlite import create_conversation_in_tx
from app.services.study_thread_scope import source_json, source_status
from app.storage import database, migrations
from app.storage.study_thread_repository import revision_is_locatable
from tests.test_study_thread_service import _seed_source
from tests.test_study_threads_api import TIMESTAMP, _seed_material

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


# ---------------------------------------------------------------------------
# m0580: a pointer at a unit's retained revision is still locatable
# ---------------------------------------------------------------------------

READY_VIEW = "study_thread_ready_bindings"
REVISION_VIEW = "study_thread_locatable_revisions"

#: (frozen revision, unit revision, document revision, chunk) for every pointer
#: shape the readiness rule has to answer. ``None`` means "the pointer names
#: none" (a pointer stored before revisions existed) or "the unit names none".
POINTER_SHAPES = [
    pytest.param("rev-1", "rev-1", "rev-1", None, id="all-current"),
    pytest.param("rev-1", "rev-1", "rev-2", None, id="unit-retained-after-reprocess"),
    pytest.param(None, "rev-1", "rev-1", None, id="legacy-pointer-current-unit"),
    pytest.param(None, "rev-1", "rev-2", None, id="legacy-pointer-retained-unit"),
    pytest.param("rev-0", "rev-1", "rev-1", None, id="frozen-revision-gone"),
    pytest.param("rev-1", "rev-2", "rev-2", None, id="frozen-revision-retained-elsewhere"),
    pytest.param("rev-1", None, "rev-1", None, id="unit-names-no-revision"),
    pytest.param("rev-2", None, "rev-1", None, id="unit-names-no-revision-ahead"),
    pytest.param("rev-1", "rev-1", "rev-2", "chunk-1", id="retained-with-paragraph"),
    pytest.param("rev-1", "rev-1", "rev-2", "chunk-gone", id="paragraph-deleted"),
]


def _seed_pointer_shape(
    conn: sqlite3.Connection, *, unit_id: str, unit_revision: str | None,
    document_revision: str, chunk: str | None, thread_id: str, frozen: str | None,
) -> None:
    """One document, unit, optional paragraph and stored pointer of that shape."""
    conn.execute(
        "INSERT INTO documents (id, title, file_name, file_path, page_count, status,"
        " created_at, updated_at, current_content_revision_id)"
        " VALUES ('doc-1', '资料', 'doc.md', 'doc.md', 1, 'ready', ?, ?, ?)",
        (TIMESTAMP, TIMESTAMP, document_revision),
    )
    conn.execute(
        "INSERT INTO learning_units (id, document_id, title, summary, key_points_json,"
        " difficulties_json, source_refs_json, content_revision_id, status, created_at, updated_at)"
        " VALUES (?, 'doc-1', '单元', '摘要', '[]', '[]', ?, ?, 'active', ?, ?)",
        (unit_id, '[{"chunkId":"chunk-1"}]' if chunk else "[]", unit_revision, TIMESTAMP, TIMESTAMP),
    )
    if chunk == "chunk-1":
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section, content,"
            " token_count, created_at) VALUES ('chunk-1', 'doc-1', 1, 1, '图 3', '正文', 2, ?)",
            (TIMESTAMP,),
        )
    source = {"documentId": "doc-1", "learningUnitId": unit_id}
    if frozen is not None:
        source["contentRevisionId"] = frozen
    if chunk is not None:
        source["chunkId"] = chunk
    conn.execute(
        "INSERT INTO study_threads (id, problem_statement, source_json, created_at, updated_at)"
        " VALUES (?, '课题', ?, ?, ?)",
        (thread_id, source_json(source), TIMESTAMP, TIMESTAMP),
    )


@pytest.mark.parametrize(
    ("frozen", "unit_revision", "document_revision", "chunk"), POINTER_SHAPES
)
def test_the_ready_view_and_source_status_agree_on_every_pointer_shape(
    tmp_path: Path, frozen: str | None, unit_revision: str | None,
    document_revision: str, chunk: str | None,
) -> None:
    """``ARCHITECTURE_CONTRACT`` §6.2: binding eligibility *is* source_status.

    The two are necessarily written in two places — the view decides for stored
    threads, ``revision_is_locatable`` answers for the pointer a caller holds —
    so this matrix pins them together: a shape the view calls ready but the
    service refuses (or the reverse) fails here. ``revision_is_locatable`` is the
    revision dimension only; the paragraph condition is the caller's own
    (``_chunk_in_document`` / ``unit source_refs``), so it is compared through
    the view exactly as the view and the service each apply it.
    """
    db_path = database.init_database(tmp_path / "index" / "zhifan.sqlite3")
    with database.connection(db_path) as conn:
        _seed_pointer_shape(
            conn, unit_id="unit-1", unit_revision=unit_revision,
            document_revision=document_revision, chunk=chunk,
            thread_id="thread-1", frozen=frozen,
        )
        # A second unit keeps ``rev-1`` retained for the "retained elsewhere" shape.
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary, key_points_json,"
            " difficulties_json, source_refs_json, content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-retains', 'doc-1', '旁支', '摘要', '[]', '[]', '[]', 'rev-1', 'active', ?, ?)",
            (TIMESTAMP, TIMESTAMP),
        )
    with database.connection(db_path) as conn:
        source = json.loads(
            conn.execute("SELECT source_json FROM study_threads WHERE id = 'thread-1'").fetchone()[0]
        )
        status, detail = source_status(conn, source)
        pointer_says = revision_is_locatable(
            conn,
            document_id="doc-1",
            learning_unit_id="unit-1",
            content_revision_id=source.get("contentRevisionId"),
        )
        in_view = conn.execute(
            f"SELECT 1 FROM {READY_VIEW} WHERE thread_id = 'thread-1'"
        ).fetchone() is not None
        bound = conn.execute(
            "SELECT document_id, learning_unit_id, thread_id FROM study_thread_current_bindings"
        ).fetchall()
        revision_row = conn.execute(
            f"SELECT content_revision_id, names_document_revision FROM {REVISION_VIEW}"
            " WHERE learning_unit_id = 'unit-1'"
        ).fetchone()
    print(
        f"frozen={frozen!r} unit={unit_revision!r} document={document_revision!r} "
        f"chunk={chunk!r} -> view={in_view} pointer={pointer_says} "
        f"status={status} detail={detail!r} binding={[tuple(row) for row in bound]} "
        f"revision_row={tuple(revision_row) if revision_row else None}"
    )
    assert in_view == (status == "ready")
    if chunk is None:
        # Without a paragraph the two answers cover the same facts.
        assert pointer_says == in_view
    assert [tuple(row) for row in bound] == (
        [("doc-1", "unit-1", "thread-1")] if in_view else []
    )
    if status == "ready":
        assert detail is None


def test_upgrade_rebinds_the_thread_of_a_revision_retained_across_reprocessing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """m0580 replays the binding selection so a retained unit is bound again.

    Under 0579 alone the reprocessed unit has no binding *and* its thread is
    refused when opened, so nothing is current; the upgrade must restore exactly
    one, without letting a second thread become current.
    """
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    before = tuple(
        migration
        for migration in migrations.registered()
        if migration.version < "0580_retained_revision_bindings"
    )
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "registered", lambda: before)
        database.init_database(db_path)
    _seed_material(db_path)
    # Stored by hand: this file is a database from before 0580, whose code has no
    # pointer view yet, so only the schema may be exercised here.
    with database.connection(db_path) as conn:
        conn.execute(
            "INSERT INTO study_threads (id, problem_statement, source_json, created_at, updated_at)"
            " VALUES ('thread-before-upgrade', '摘要', ?, ?, ?)",
            (source_json({**SOURCE, "contentRevisionId": "rev-1"}), TIMESTAMP, TIMESTAMP),
        )
        # 0579 alone binds it: the unit's revision is still the document's.
        assert [tuple(row) for row in conn.execute(
            "SELECT document_id, learning_unit_id, thread_id FROM study_thread_current_bindings"
        )] == [("doc-1", "unit-1", "thread-before-upgrade")]
        # The reprocess: the document publishes a new revision, the unit keeps its own.
        conn.execute("UPDATE documents SET current_content_revision_id = 'revision_2' WHERE id = 'doc-1'")

    with database.connection(db_path) as conn:
        assert conn.execute("SELECT 1 FROM study_thread_ready_bindings").fetchone() is None
        assert conn.execute("SELECT 1 FROM study_thread_current_bindings").fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version = '0580_retained_revision_bindings'"
        ).fetchone() is None

    database.init_database(db_path)

    with database.connection(db_path) as conn:
        assert [
            tuple(row)
            for row in conn.execute(
                "SELECT document_id, learning_unit_id, thread_id FROM study_thread_current_bindings"
            )
        ] == [("doc-1", "unit-1", "thread-before-upgrade")]
        assert [row[0] for row in conn.execute("SELECT thread_id FROM study_thread_ready_bindings")] == [
            "thread-before-upgrade"
        ]
        assert conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version = '0580_retained_revision_bindings'"
        ).fetchone()
        # The singleton is still enforced by SQLite, not by the service.
        with pytest.raises(sqlite3.IntegrityError, match=BARE_INSERT_ERROR) as error:
            _bare_copy(conn, "thread-before-upgrade")
        print(f"upgraded: {error.value.sqlite_errorname}: {error.value}")

    reopened = _open(db_path, "open-after-upgrade")
    assert reopened["status"] == "reused"
    assert reopened["bundle"]["thread"]["id"] == "thread-before-upgrade"
    assert reopened["bundle"]["sourceState"]["status"] == "ready"
    print("upgrade reopened reused thread-before-upgrade at frozen revision rev-1")
