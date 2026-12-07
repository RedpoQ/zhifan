"""Learning Units API 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import documents as documents_module
from app.main import app
from app.services import learning_unit_service
from app.services.learning_unit_service import GeneratedLearningUnit, SourceRef
from app.storage import database

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    # 初始化空数据库，确保连接可用
    from app.storage import init_database

    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)


def _seed_document(db_path: Path, document_id: str = "doc-001") -> None:
    from datetime import UTC, datetime

    from app.storage import insert_chunks, insert_document

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "第一章 介绍。本章介绍基本概念。学习者需要理解核心定义。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
                {
                    "id": f"{document_id}-chunk-0002",
                    "document_id": document_id,
                    "page_start": 2,
                    "page_end": 2,
                    "section": "",
                    "content": "第二章 应用。在实际场景中应用概念。然而并非所有情况都适用。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()


def test_get_learning_units_empty() -> None:
    db_path = database.get_default_database_path()
    from app.storage import insert_document

    from datetime import UTC, datetime

    ts = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc-empty",
            title="空文档",
            file_name="empty.pdf",
            file_path="/tmp/empty.pdf",
            page_count=1,
            status="ready",
            created_at=ts,
            updated_at=ts,
        )
        conn.commit()

    response = client.get("/api/documents/doc-empty/learning-units")
    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == "doc-empty"
    assert body["units"] == []
    assert body["total"] == 0


def test_get_learning_units_not_found() -> None:
    response = client.get("/api/documents/nonexistent/learning-units")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "DOCUMENT_NOT_FOUND"


def test_generate_learning_units_success() -> None:
    db_path = database.get_default_database_path()
    _seed_document(db_path)

    response = client.post("/api/documents/doc-001/generate-learning-units")
    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == "doc-001"
    assert body["generated"] >= 1
    assert len(body["units"]) >= 1

    unit = body["units"][0]
    assert unit["id"]
    assert unit["title"]
    assert unit["summary"]
    assert isinstance(unit["keyPoints"], list)
    assert isinstance(unit["difficulties"], list)
    assert isinstance(unit["sourceRefs"], list)


def test_generate_learning_units_not_found() -> None:
    response = client.post("/api/documents/nonexistent/generate-learning-units")
    assert response.status_code == 404


def test_generate_learning_units_not_ready() -> None:
    db_path = database.get_default_database_path()
    from app.storage import insert_document

    from datetime import UTC, datetime

    ts = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc-processing",
            title="处理中",
            file_name="proc.pdf",
            file_path="/tmp/proc.pdf",
            page_count=1,
            status="processing",
            created_at=ts,
            updated_at=ts,
        )
        conn.commit()

    response = client.post("/api/documents/doc-processing/generate-learning-units")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "DOCUMENT_NOT_READY"


def test_get_learning_units_after_generate() -> None:
    db_path = database.get_default_database_path()
    _seed_document(db_path, document_id="doc-002")

    # 先生成
    gen_response = client.post("/api/documents/doc-002/generate-learning-units")
    assert gen_response.status_code == 200

    # 再查询
    get_response = client.get("/api/documents/doc-002/learning-units")
    assert get_response.status_code == 200
    body = get_response.json()
    assert body["total"] >= 1
    assert body["units"][0]["title"]
