"""document_query_service: read-only, never creates or migrates storage."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services import document_query_service
from app.storage import database
from app.storage.repositories import insert_document


def _db(tmp_path: Path) -> Path:
    return tmp_path / "index" / "zhifan.sqlite3"


def test_display_title_matches_the_list_endpoint_rule() -> None:
    assert document_query_service.display_title("真实标题", "a.pdf") == "真实标题"
    assert (
        document_query_service.display_title(
            "d41d8cd98f00b204e9800998ecf8427e", "binary-search.md"
        )
        == "binary-search"
    )
    assert (
        document_query_service.display_title("d41d8cd98f00b204e9800998ecf8427e", None)
        == document_query_service.UNNAMED_DOCUMENT_FALLBACK
    )
    assert document_query_service.display_title("   ", None) == (
        document_query_service.UNNAMED_DOCUMENT_FALLBACK
    )


def test_list_documents_refuses_a_missing_database_instead_of_reporting_empty(
    tmp_path: Path,
) -> None:
    db_path = _db(tmp_path)

    with pytest.raises(sqlite3.OperationalError):
        document_query_service.list_documents(db_path=db_path)

    # Reading must not create the file, a directory or an empty schema.
    assert not db_path.exists()


def test_list_documents_returns_real_rows_with_chunk_counts(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_document(
            connection,
            id="doc-1",
            title="二分查找",
            file_name="binary-search.md",
            file_path=str(tmp_path / "binary-search.md"),
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )

    documents = document_query_service.list_documents(db_path=db_path)

    assert len(documents) == 1
    document = documents[0]
    assert document["documentId"] == "doc-1"
    assert document["title"] == "二分查找"
    assert document["fileName"] == "binary-search.md"
    assert document["pageCount"] == 3
    assert document["chunkCount"] == 0
    assert document["status"] == "ready"
    assert document["createdAt"] == timestamp
    # The migration seeds an initial content revision; the read reports it.
    assert isinstance(document["contentRevisionId"], str)


def test_list_documents_does_not_write(tmp_path: Path) -> None:
    db_path = _db(tmp_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db_path)
    before = db_path.read_bytes()

    document_query_service.list_documents(db_path=db_path)

    assert db_path.read_bytes() == before
