"""Practice-pack read side: no answer key before submission (#524 F1).

The pack read delivered ``options[].isCorrect`` on every item, so the answer was
readable one request before the learner submitted. The leak was not only the
option flag: the item-level ``noteTakeaway`` ("两个变量是先后关系。" for the
judgement item "两个变量同时变化。") is the verdict in prose, and the correct
option's ``explanation`` is the rationale for it. So every delivered field is
judged here, not just ``options``.

``GET /learning-units/{id}/questions`` is the neighbouring read, and it does
*not* have the same shape: ``question_delivery.learner_delivery`` returns an
empty option list, because that interaction mode asks the learner to produce the
text themselves, so there is no closed option set to deliver. A pack item is
closed-option by construction, so its pre-submit shape must carry the option
text. Same policy (no verdict before the answer, and the verdict has its own
path — the submission receipt), two different shapes, for that interaction
reason. Neither read is a projection of the other.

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
        lambda snapshot, *, focus_hint=None, retry_feedback=None, conversation_id=None: json.loads(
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


#: The frozen pack's own shape. Delivered items must match this exactly, so a
#: field added to ``normalize_pack`` fails here until someone decides it.
DELIVERED_ITEM_FIELDS = {
    "itemId",
    "questionId",
    "kind",
    "prompt",
    "options",
    "needsReview",
    "coachRevealed",
    "lastRevealedAt",
}
DELIVERED_OPTION_FIELDS = {"key", "label"}


def _answer_side_texts(raw_pack: dict) -> list[str]:
    """Every string in the fixture that would answer an item if delivered.

    Read off the untouched fixture, not off the response under test: the
    item-level ``noteTakeaway`` is the verdict written as a sentence, and each
    option's ``explanation`` is a rationale (the correct one's is the answer).
    """

    texts: list[str] = []
    for item in raw_pack["items"]:
        if item.get("noteTakeaway"):
            texts.append(item["noteTakeaway"])
        texts.extend(option["explanation"] for option in item["options"])
    return texts


ANSWER_SIDE_TEXTS = _answer_side_texts(RAW_PACK)


def _assert_carries_no_answer(pack: dict, label: str) -> None:
    """No field of any item may answer that item, and no extra field ships."""

    serialized = json.dumps(pack, ensure_ascii=False)
    for text in ANSWER_SIDE_TEXTS:
        assert text not in serialized, f"{label}: answer text delivered: {text}"
    assert "noteTakeaway" not in serialized, label
    assert "isCorrect" not in serialized, label
    for item in pack["items"]:
        assert set(item) == DELIVERED_ITEM_FIELDS, item
        assert item["itemId"] and item["questionId"] and item["prompt"], item
        assert item["kind"] in ("true_false", "single_choice"), item
        for option in item["options"]:
            assert set(option) == DELIVERED_OPTION_FIELDS, option
            assert option["key"] and option["label"], option


def test_generated_pack_carries_no_answer_key(seeded: dict[str, str]) -> None:
    response = client.post(
        f"/api/study-threads/{seeded['threadId']}/practice-pack", json={}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    # The option text is what the learner chooses from; the verdict is not sent.
    assert _options(body), body
    _assert_carries_no_answer(body["pack"], "generate response")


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
    _assert_carries_no_answer(body["pack"], "read response")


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
    # no per-item or per-option answer text.
    read = client.get(f"/api/study-threads/{seeded['threadId']}/practice-pack")
    assert read.status_code == 200, read.text
    body = read.json()
    _assert_carries_no_answer(body["pack"], "read after submit")
    assert body["submissions"][item["itemId"]]["correctKey"] == "A"
    # The receipt is the answer's own path, so it does carry the takeaway.
    assert body["submissions"][item["itemId"]]["noteTakeaway"] == "因果方向是甲到乙。"
