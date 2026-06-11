"""Documents list & detail API 测试。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database, insert_chunks, insert_document, init_database

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)


def _seed_document(
    db_path: Path,
    document_id: str = "doc-001",
    title: str = "测试文档",
    page_count: int = 3,
    status: str = "ready",
    chunk_count: int = 2,
) -> None:
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title=title,
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=page_count,
            status=status,
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": f"{document_id}-chunk-{i:04d}",
                "document_id": document_id,
                "page_start": i,
                "page_end": i,
                "section": "",
                "content": f"第{i}章 内容。",
                "token_count": 20,
                "created_at": timestamp,
            }
            for i in range(1, chunk_count + 1)
        ]
        insert_chunks(conn, chunks)


def test_list_documents_empty() -> None:
    response = client.get("/api/documents")
    assert response.status_code == 200
    body = response.json()
    assert body["documents"] == []
    assert body["total"] == 0


def test_list_documents_returns_seeded_documents(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_document(db_path, "doc-aaa", title="文档 A", chunk_count=3)
    _seed_document(db_path, "doc-bbb", title="文档 B", chunk_count=1)

    response = client.get("/api/documents")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    ids = [d["id"] for d in body["documents"]]
    assert "doc-aaa" in ids
    assert "doc-bbb" in ids


def test_list_documents_includes_chunk_count(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_document(db_path, "doc-001", chunk_count=5)

    response = client.get("/api/documents")
    body = response.json()
    assert body["total"] == 1
    assert body["documents"][0]["chunkCount"] == 5


def test_list_documents_excludes_full_text() -> None:
    """响应不应包含文件路径等内部信息。"""
    db_path = database.get_default_database_path()
    _seed_document(db_path, "doc-sensitive")

    response = client.get("/api/documents")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    for doc in body["documents"]:
        assert "filePath" not in doc
        assert "file_path" not in doc


def test_list_and_detail_documents_include_zero_chunk_count(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_document(db_path, "doc-zero", chunk_count=0)

    list_response = client.get("/api/documents")
    assert list_response.status_code == 200
    list_body = list_response.json()
    assert list_body["total"] == 1
    assert list_body["documents"][0]["id"] == "doc-zero"
    assert list_body["documents"][0]["chunkCount"] == 0

    detail_response = client.get("/api/documents/doc-zero")
    assert detail_response.status_code == 200
    detail_body = detail_response.json()
    assert detail_body["id"] == "doc-zero"
    assert detail_body["chunkCount"] == 0


def test_get_document_detail_success(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_document(db_path, "doc-001", title="详情测试", page_count=10, chunk_count=4)

    response = client.get("/api/documents/doc-001")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "doc-001"
    assert body["title"] == "详情测试"
    assert body["pageCount"] == 10
    assert body["chunkCount"] == 4
    assert body["status"] == "ready"
    assert "createdAt" in body


def test_get_document_detail_not_found() -> None:
    response = client.get("/api/documents/nonexistent-id")
    assert response.status_code == 404
    body = response.json()
    assert body["detail"]["code"] == "DOCUMENT_NOT_FOUND"


def test_get_document_detail_excludes_file_path(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    _seed_document(db_path)

    response = client.get("/api/documents/doc-001")
    body = response.json()
    assert "filePath" not in body
    assert "file_path" not in body
