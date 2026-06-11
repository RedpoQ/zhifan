"""Questions API 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database, init_database, insert_chunks, insert_document

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    from app.storage import init_database as init_db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)


def _seed_with_units(document_id: str = "doc-001") -> str:
    """Seed document, chunks, generate learning units, return first unit id."""
    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from datetime import UTC, datetime

    db_path = database.get_default_database_path()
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
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    return units[0].id


def test_get_questions_empty() -> None:
    unit_id = _seed_with_units("doc-q-empty")
    response = client.get(f"/api/learning-units/{unit_id}/questions")
    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitId"] == unit_id
    assert body["questions"] == []
    assert body["total"] == 0


def test_get_questions_not_found() -> None:
    response = client.get("/api/learning-units/nonexistent/questions")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "LEARNING_UNIT_NOT_FOUND"


def test_generate_questions_success() -> None:
    unit_id = _seed_with_units("doc-q-gen")
    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitId"] == unit_id
    assert body["generated"] >= 1
    assert len(body["questions"]) >= 1

    q = body["questions"][0]
    assert q["id"]
    assert q["type"] == "回忆题"
    assert q["stem"]
    assert q["answer"]
    assert q["explanation"]


def test_generate_questions_not_found() -> None:
    response = client.post("/api/learning-units/nonexistent/generate-questions")
    assert response.status_code == 404


def test_get_questions_after_generate() -> None:
    unit_id = _seed_with_units("doc-q-after")
    gen_response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert gen_response.status_code == 200

    get_response = client.get(f"/api/learning-units/{unit_id}/questions")
    assert get_response.status_code == 200
    body = get_response.json()
    assert body["total"] >= 1
    assert body["questions"][0]["stem"]
