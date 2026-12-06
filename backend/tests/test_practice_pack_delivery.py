"""Practice-pack read side: no answer key before submission (#524 F1).

``GET /learning-units/{id}/questions`` deliberately withholds the option set, and
the pack read delivered ``options[].isCorrect`` on every item, so the answer was
readable one request before the learner submitted. Both reads are the same
policy: what reaches the client before an answer is the option *text*, never the
verdict. The verdict arrives on its own path (the submission receipt), which is
what the second test asserts.

These tests drive the real HTTP surface against a real database. A service-level
assertion would prove nothing here: the leak was in what the response body held.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import study_thread_service
from app.storage import database

client = TestClient(app)

RAW_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系，不是同时变化。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "图中两个变量确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "图中箭头从甲指向乙。",
                },
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "图中箭头方向相反。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}


@pytest.fixture()
def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A committed unit, a thread bound to it, and a deterministic pack reply."""

    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db_path)
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)

    with database.get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents
              (id, title, file_name, file_path, page_count, status,
               created_at, updated_at, current_content_revision_id)
            VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',
                    '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','rev-1')
            """
        )
        conn.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, summary, key_points_json, difficulties_json,
               source_refs_json, content_revision_id, status, created_at, updated_at)
            VALUES ('unit-1','doc-1','图 3','摘要','[]','[]','[{"chunkId":"chunk-1"}]','rev-1',
                    'active','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO chunks
              (id, document_id, page_start, page_end, section, content,
               token_count, created_at)
            VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,
                    '2026-01-01T00:00:00+00:00')
            """
        )
        conn.commit()

    monkeypatch.setattr(
        study_thread_service,
        "_pack_model_generation",
        lambda snapshot, *, focus_hint=None, retry_feedback=None: json.loads(
            json.dumps(RAW_PACK)
        ),
    )

    created = client.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "thread-1",
            "problemStatement": "讲清图 3 的因果链",
            "sourceRef": {
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
                "contentRevisionId": "rev-1",
            },
        },
    )
    assert created.status_code == 201, created.text
    return {"threadId": created.json()["bundle"]["thread"]["id"]}


def _options(body: dict) -> list[dict]:
    return [option for item in body["pack"]["items"] for option in item["options"]]


def test_generated_pack_carries_no_answer_key(seeded: dict[str, str]) -> None:
    response = client.post(
        f"/api/study-threads/{seeded['threadId']}/practice-pack", json={}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    # The option text is what the learner chooses from; the verdict is not sent.
    assert _options(body), body
    for option in _options(body):
        assert "isCorrect" not in option, option
        # The prompt asks the model to put the answer's rationale in the correct
        # option's explanation, so that field is an answer too.
        assert "explanation" not in option, option
        assert option["key"] and option["label"]


def test_read_pack_carries_no_answer_key(seeded: dict[str, str]) -> None:
    generated = client.post(
        f"/api/study-threads/{seeded['threadId']}/practice-pack", json={}
    )
    assert generated.status_code == 200, generated.text

    response = client.get(f"/api/study-threads/{seeded['threadId']}/practice-pack")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert _options(body), body
    for option in _options(body):
        assert "isCorrect" not in option, option
        assert "explanation" not in option, option


def test_submission_still_returns_the_solution(seeded: dict[str, str]) -> None:
    """The verdict keeps its own path: the submission receipt, not the pack read."""

    generated = client.post(
        f"/api/study-threads/{seeded['threadId']}/practice-pack", json={}
    )
    assert generated.status_code == 200, generated.text
    item = generated.json()["pack"]["items"][1]

    submitted = client.post(
        f"/api/study-threads/{seeded['threadId']}/practice-pack/items/"
        f"{item['itemId']}/submit",
        json={"idempotencyKey": "submit-1", "selectedKey": "B"},
    )
    assert submitted.status_code == 200, submitted.text
    verdict = submitted.json()
    assert verdict["result"] == "wrong"
    assert verdict["correctKey"] == "A"
    assert verdict["correctLabel"] == "甲导致乙"
    assert verdict["correctExplanation"] == "图中箭头从甲指向乙。"

    # Reading the pack again returns the same verdict from the receipt, and still
    # no per-option answer key.
    read = client.get(f"/api/study-threads/{seeded['threadId']}/practice-pack")
    assert read.status_code == 200, read.text
    body = read.json()
    for option in _options(body):
        assert "isCorrect" not in option, option
        assert "explanation" not in option, option
    assert body["submissions"][item["itemId"]]["correctKey"] == "A"
