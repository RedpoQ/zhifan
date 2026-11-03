"""Contract tests for the storage connection context managers.

``with get_connection(...) as conn:`` only committed or rolled back: sqlite3's
``Connection.__exit__`` never closed the connection. ``database.connection``
keeps that commit/rollback behaviour and adds ``close()``; these tests pin both
halves of the contract so a future "just wrap it in contextlib.closing" change
fails loudly.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest

from app.services import document_ingestion, document_processor
from app.services.document_parsers import ParsedDocument, ParsedPage
from app.storage import database, init_database


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A throwaway database whose schema is built without the code under test."""
    path = tmp_path / "connection.sqlite3"
    raw = sqlite3.connect(path)
    try:
        raw.execute("CREATE TABLE items (id TEXT PRIMARY KEY);")
        raw.commit()
    finally:
        raw.close()
    return path


def _ids(db_path: Path) -> list[str]:
    raw = sqlite3.connect(db_path)
    try:
        return [str(row[0]) for row in raw.execute("SELECT id FROM items ORDER BY id")]
    finally:
        raw.close()


def _is_closed(conn: sqlite3.Connection) -> bool:
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        conn.execute("SELECT 1")
    return True


# ---------------------------------------------------------------------------
# Commit / rollback semantics are preserved
# ---------------------------------------------------------------------------


def test_normal_exit_commits_the_transaction(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('keep')")

    # A plain closing() wrapper would have rolled this back on close.
    assert _ids(db_path) == ["keep"]


def test_explicit_begin_immediate_and_commit_like_the_migrated_services(
    db_path: Path,
) -> None:
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('explicit')")
        conn.commit()

    assert _ids(db_path) == ["explicit"]


def test_body_failure_rolls_back_and_reraises_the_same_exception(db_path: Path) -> None:
    failure = RuntimeError("injected body failure")

    with pytest.raises(RuntimeError) as caught:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('discard')")
            raise failure

    assert caught.value is failure
    assert _ids(db_path) == []


def test_explicit_rollback_inside_the_body_is_not_undone_by_exit(db_path: Path) -> None:
    # Mirrors `conn.rollback(); return None` in the migrated services.
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('discard')")
        conn.rollback()

    assert _ids(db_path) == []


def test_early_return_commits_and_still_closes(db_path: Path) -> None:
    def submit() -> sqlite3.Connection:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('early')")
            conn.commit()
            return conn

    conn = submit()

    assert _ids(db_path) == ["early"]
    assert _is_closed(conn)


# ---------------------------------------------------------------------------
# The connection is always closed
# ---------------------------------------------------------------------------


def test_connection_is_closed_after_normal_exit(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        pass

    assert _is_closed(conn)


def test_connection_is_closed_after_a_body_failure(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(RuntimeError, match="boom"):
        with database.connection(db_path) as conn:
            holder["conn"] = conn
            raise RuntimeError("boom")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Read-only connection
# ---------------------------------------------------------------------------


def test_readonly_connection_reads_and_refuses_writes(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('seed')")

    holder: dict[str, sqlite3.Connection] = {}
    with database.readonly_connection(db_path) as ro:
        holder["conn"] = ro
        assert [str(row[0]) for row in ro.execute("SELECT id FROM items")] == ["seed"]
        with pytest.raises(
            sqlite3.OperationalError, match="attempt to write a readonly database"
        ):
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _ids(db_path) == ["seed"]
    assert _is_closed(holder["conn"])


def test_readonly_connection_is_closed_after_a_raised_error(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(sqlite3.OperationalError, match="attempt to write"):
        with database.readonly_connection(db_path) as ro:
            holder["conn"] = ro
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Existing fixtures monkeypatch the module-level factory
# ---------------------------------------------------------------------------


def test_connection_uses_a_monkeypatched_get_connection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []
    real_get_connection = database.get_connection

    def fake_get_connection(*args: object, **kwargs: object) -> sqlite3.Connection:
        calls.append(args)
        return real_get_connection(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(database, "get_connection", fake_get_connection)

    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('patched')")

    assert calls == [(db_path,)]
    assert _ids(db_path) == ["patched"]
    assert _is_closed(conn)


# ---------------------------------------------------------------------------
# Migrated call sites (slice 2): the services now go through connection()
# ---------------------------------------------------------------------------


def _parsed_document() -> ParsedDocument:
    pages = [
        ParsedPage(1, "第一页内容，用于写入 pages 表。" * 20),
        ParsedPage(2, "第二页内容，用于写入 pages 表。" * 20),
    ]
    return ParsedDocument(
        title="入库测试文档",
        fileName="source.md",
        pageCount=2,
        pages=pages,
    )


def _spy_on_connection(
    monkeypatch: pytest.MonkeyPatch, module: object, attribute: str = "connection"
) -> list[sqlite3.Connection]:
    """Record the connections a migrated call site obtains from the manager.

    ``attribute`` is the name the module imports it under; two modules alias it
    to ``storage_connection`` because they bind the connection to a local named
    ``connection``.
    """
    captured: list[sqlite3.Connection] = []

    @contextmanager
    def spy(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
        with database.connection(db_path) as conn:
            captured.append(conn)
            yield conn

    monkeypatch.setattr(module, attribute, spy)
    return captured


def _raw_count(db_path: Path, table: str) -> int:
    raw = sqlite3.connect(db_path)
    try:
        return int(raw.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        raw.close()


def test_ingest_parsed_document_commits_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    source = tmp_path / "source.md"
    source.write_text("# 主动回忆\n\n主动回忆是提取练习。", encoding="utf-8")
    captured = _spy_on_connection(monkeypatch, document_ingestion, "storage_connection")

    ingested = document_ingestion.ingest_parsed_document(
        _parsed_document(), source, db_path=db_path, data_dir=data_dir
    )

    # The BEGIN IMMEDIATE path committed: a fresh connection sees the rows.
    raw = sqlite3.connect(db_path)
    try:
        document = raw.execute(
            "SELECT title, status, page_count FROM documents WHERE id = ?",
            (ingested.documentId,),
        ).fetchone()
        page_count = raw.execute(
            "SELECT COUNT(*) FROM pages WHERE document_id = ?", (ingested.documentId,)
        ).fetchone()[0]
        chunk_count = raw.execute(
            "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (ingested.documentId,)
        ).fetchone()[0]
    finally:
        raw.close()

    assert document == ("入库测试文档", "parsed", 2)
    assert page_count == 2
    assert chunk_count >= 1
    # The call site really uses connection(), and it closed what it opened.
    assert len(captured) == 1
    assert _is_closed(captured[0])


def test_ingest_parsed_document_rolls_back_when_the_write_path_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    source = tmp_path / "source.md"
    source.write_text("# 主动回忆\n\n主动回忆是提取练习。", encoding="utf-8")

    def fail_insert_pages(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
        raise RuntimeError("injected page insert failure")

    # insert_document already ran inside BEGIN IMMEDIATE at this point.
    monkeypatch.setattr(document_ingestion, "insert_pages", fail_insert_pages)

    with pytest.raises(RuntimeError) as caught:
        document_ingestion.ingest_parsed_document(
            _parsed_document(), source, db_path=db_path, data_dir=data_dir
        )

    assert str(caught.value) == "injected page insert failure"
    assert _raw_count(db_path, "documents") == 0
    assert _raw_count(db_path, "pages") == 0
    assert _raw_count(db_path, "chunks") == 0
    # The failure path also removes the half-written sidecars.
    assert not any((data_dir / "documents").iterdir())


def test_document_processor_cleanup_commits_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at) VALUES ('doc-cleanup', 't', 'f.md',"
            " '/tmp/f.md', 1, 'parsed', 't', 't')"
        )
        raw.execute(
            "INSERT INTO pages (id, document_id, page_number, text, created_at)"
            " VALUES ('page-1', 'doc-cleanup', 1, 'text', 't')"
        )
        raw.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES ('chunk-1', 'doc-cleanup',"
            " 1, 1, NULL, 'text', 1, 't')"
        )
        raw.commit()
    finally:
        raw.close()
    captured = _spy_on_connection(monkeypatch, document_processor, "storage_connection")

    document_processor._cleanup_ingested_document(
        db_path=db_path, data_dir=data_dir, document_id="doc-cleanup"
    )

    assert captured
    assert all(_is_closed(conn) for conn in captured)
    assert _raw_count(db_path, "documents") == 0
    assert _raw_count(db_path, "pages") == 0
    assert _raw_count(db_path, "chunks") == 0

def test_ai_learning_service_uses_the_closing_context_manager() -> None:
    # Its single call site binds `conn`, so it imports the manager under its own
    # name; this pins that the import is the closing context manager and not the
    # bare get_connection factory.
    from app.services import ai_learning_service

    assert ai_learning_service.connection is database.connection
