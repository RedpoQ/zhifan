"""Startup converges historical ingestion states without discarding evidence."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app import main
from app.services.document_processor import reprocess_document
from app.storage import database, migrations

VERSION = "0553_document_ingestion_status"
STAMP = "2026-11-09T00:00:00+00:00"


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(main, "get_default_database_path", lambda: path)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    return path


def _init_legacy_db(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    previous_registry = tuple(step for step in migrations.registered() if step.version < VERSION)
    with monkeypatch.context() as legacy:
        legacy.setattr(migrations, "registered", lambda: previous_registry)
        database.init_database(db_path)


def _layout_document(
    db_path: Path, *, document_id: str, status: str = "parsed", chunk: str | None = None,
) -> Path:
    document_dir = db_path.parent.parent / "documents" / document_id
    document_dir.mkdir()
    source_path = document_dir / "source.md"
    source = b"# Imported document\n\nRetained source bytes.\n"
    source_path.write_bytes(source)
    (document_dir / "source-evidence.md").write_bytes(source)
    (document_dir / "metadata.json").write_text(json.dumps({
        "documentId": document_id, "status": status, "sourceEvidenceFile": "source-evidence.md",
    }), encoding="utf-8")
    (document_dir / "pages.jsonl").write_text('{"pageNumber":1,"text":"Retained page"}\n', encoding="utf-8")
    (document_dir / "chunks.jsonl").write_text(
        "" if chunk is None else json.dumps({"content": chunk}) + "\n", encoding="utf-8",
    )
    revision = f"initial_{document_id}"
    with database.connection(db_path) as conn:
        conn.execute("""INSERT INTO documents VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)""",
                     (document_id, "Original title", "notes.md", str(source_path), status, STAMP, STAMP, revision))
        conn.execute("INSERT INTO pages VALUES (?, ?, 1, ?, ?)",
                     (f"page-{document_id}", document_id, "Retained page", STAMP))
        if chunk is not None:
            chunk_id = f"chunk-{document_id}"
            conn.execute("INSERT INTO chunks VALUES (?, ?, 1, 1, NULL, ?, ?, ?)",
                         (chunk_id, document_id, chunk, len(chunk), STAMP))
            conn.execute("INSERT INTO chunks_fts VALUES (?, ?, ?)", (chunk_id, document_id, chunk))
        conn.execute("""
            INSERT INTO learning_units
              (id, document_id, title, content_revision_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (f"unit-{document_id}", document_id, "Retained chapter", revision, STAMP, STAMP))
    return document_dir


def _statuses(db_path: Path) -> dict[str, str]:
    with database.readonly_connection(db_path) as conn:
        return dict(map(tuple, conn.execute("SELECT id, status FROM documents")))


def _ledger(db_path: Path) -> list[tuple]:
    with database.readonly_connection(db_path) as conn:
        return list(map(tuple, conn.execute("SELECT * FROM schema_migrations ORDER BY version")))


def _content(db_path: Path) -> tuple[dict[str, list[tuple]], dict[Path, bytes]]:
    with database.readonly_connection(db_path) as conn:
        rows = {table: list(map(tuple, conn.execute(f"SELECT * FROM {table} ORDER BY rowid")))
                for table in ("documents", "pages", "chunks", "chunks_fts", "learning_units")}
        status_column = next(row[0] for row in conn.execute("PRAGMA table_info(documents)") if row[1] == "status")
        rows["documents"] = [row[:status_column] + row[status_column + 1:] for row in rows["documents"]]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    files = {path: path.read_bytes() for path in (db_path.parent.parent / "documents").rglob("*") if path.is_file()}
    return rows, files


def test_empty_database_records_migration_once_at_startup(db_path: Path) -> None:
    assert not db_path.exists()

    main.init_app_state()

    assert _statuses(db_path) == {}
    first = _ledger(db_path)
    assert [row[0] for row in first].count(VERSION) == 1
    main.init_app_state()
    assert _ledger(db_path) == first


def test_startup_marks_historical_zero_chunk_document_failed(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_legacy_db(db_path, monkeypatch)
    folder = _layout_document(db_path, document_id="doc_zero_chunks")
    # A sidecar left on disk is not evidence of a committed chunk.
    (folder / "chunks.jsonl").write_text('{"content":"only a sidecar"}\n', encoding="utf-8")
    before = _content(db_path)

    main.init_app_state()

    assert _statuses(db_path) == {"doc_zero_chunks": "failed"}
    assert _content(db_path) == before

    retried = reprocess_document("doc_zero_chunks", db_path=db_path, data_dir=db_path.parent.parent)
    assert retried.error_message is None
    assert retried.chunk_count > 0
    assert _statuses(db_path) == {"doc_zero_chunks": "ready"}
    assert (folder / "source.md").read_bytes() == before[1][folder / "source.md"]


@pytest.mark.real_migrations
def test_startup_converges_legacy_rows_and_keeps_original_bytes(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_legacy_db(db_path, monkeypatch)
    _layout_document(db_path, document_id="usable", chunk="A committed chunk")
    index_only = _layout_document(db_path, document_id="index_only", chunk="Retained learnable text")
    (index_only / "source.md").unlink()
    (index_only / "metadata.json").unlink()
    _layout_document(db_path, document_id="zero")
    _layout_document(db_path, document_id="blank", chunk=" \t\n ")
    _layout_document(db_path, document_id="already_ready", status="ready")
    _layout_document(db_path, document_id="already_failed", status="failed", chunk="Preserved")
    damaged = _layout_document(db_path, document_id="damaged")
    (damaged / "source.md").unlink()
    (damaged / "metadata.json").write_bytes(b"{malformed legacy metadata")
    (damaged / ".staging.tmp").mkdir()
    before = _content(db_path)
    expected = {
        "usable": "ready", "index_only": "ready", "zero": "failed", "blank": "failed",
        "already_ready": "ready", "already_failed": "failed", "damaged": "failed",
    }

    main.init_app_state()

    assert _statuses(db_path) == expected
    assert _content(db_path) == before
    first = _ledger(db_path)
    assert [row[0] for row in first].count(VERSION) == 1
    assert (damaged / ".staging.tmp").is_dir()

    main.init_app_state()
    assert _statuses(db_path) == expected
    assert _content(db_path) == before
    assert _ledger(db_path) == first


def test_migration_failure_rolls_back_all_statuses_and_can_retry(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_legacy_db(db_path, monkeypatch)
    _layout_document(db_path, document_id="first", chunk="Saved content")
    _layout_document(db_path, document_id="second")
    before = _content(db_path)
    ledger = _ledger(db_path)
    with database.connection(db_path) as conn:
        conn.execute("""
            CREATE TRIGGER abort_document_status_upgrade BEFORE UPDATE OF status ON documents
            WHEN NEW.id = 'second' BEGIN SELECT RAISE(ABORT, 'injected migration failure'); END
        """)

    with pytest.raises(migrations.MigrationFailed, match="injected migration failure"):
        main.init_app_state()
    assert _statuses(db_path) == {"first": "parsed", "second": "parsed"}
    assert _content(db_path) == before
    assert _ledger(db_path) == ledger

    with database.connection(db_path) as conn:
        conn.execute("DROP TRIGGER abort_document_status_upgrade")
    main.init_app_state()
    assert _statuses(db_path) == {"first": "ready", "second": "failed"}
    assert _content(db_path) == before


def test_startup_surfaces_global_database_failure(db_path: Path) -> None:
    db_path.mkdir(parents=True)
    with pytest.raises(sqlite3.OperationalError):
        main.init_app_state()
