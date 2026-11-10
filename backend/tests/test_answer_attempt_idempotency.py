"""P0-D 复现：普通答题缺少幂等键 → 网络重试落多条 Attempt。

本文件先作为**缺陷复现**存在：断言当前行为（重试产生 2 条 attempt），
证明 ``POST /api/questions/{id}/answer`` 没有幂等语义。修复落地后，
同一个文件应翻转为 D1–D5 的回归断言（见 CONTRACT）。

只用 tmp 数据根，不触碰仓库的 ``data/``。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database, init_database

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


def _seed_question(document_id: str = "doc-p0d-repro") -> tuple[str, str]:
    """Seed document → learning unit → question, return (learning_unit_id, question_id)."""
    from datetime import UTC, datetime

    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from app.services.question_service import (
        generate_questions_for_learning_unit,
        save_questions,
    )
    from app.storage import insert_chunks, insert_document

    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="P0-D 复现文档",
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
    unit_id = units[0].id
    questions = generate_questions_for_learning_unit(unit_id, db_path=db_path)
    save_questions(questions, db_path=db_path)
    return unit_id, questions[0].id


def _attempt_count(question_id: str) -> int:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM answer_attempts WHERE question_id = ?;",
            (question_id,),
        ).fetchone()
    return int(row["n"])


def test_repro_network_retry_creates_duplicate_attempts() -> None:
    """复现：同一 POST 连发两次（模拟网络重试）→ 当前产生 2 条 Attempt。

    缺陷证据：服务端忽略/不接受幂等键，每次都为同一份回答新建 UUID Attempt，
    两条 Attempt 又各自被聚合进 supporting/counter evidence。
    """
    _, question_id = _seed_question()
    payload = {"answer": "概念 A 与概念 B 是不同的理论框架"}

    first = client.post(f"/api/questions/{question_id}/answer", json=payload)
    second = client.post(f"/api/questions/{question_id}/answer", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200

    attempt_ids = [first.json()["attemptId"], second.json()["attemptId"]]
    count = _attempt_count(question_id)
    print(f"P0D-REPRO attemptIds={attempt_ids} answer_attempts={count}")

    # 当前（缺陷）行为：两次请求 = 两条独立 Attempt
    assert attempt_ids[0] != attempt_ids[1]
    assert count == 2
