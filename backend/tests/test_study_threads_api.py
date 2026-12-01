"""HTTP shape of the study-thread API.

The router is mounted directly (registration also lives in ``app/api/router.py``).
These tests check the wire contract and the frozen error mapping; the transaction
semantics live in ``test_study_thread_service.py``.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study_threads import router
from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _create(api: TestClient, **overrides) -> dict:
    payload = {
        "idempotencyKey": "create-1",
        "problemStatement": "准备实验报告汇报",
    }
    payload.update(overrides)
    response = api.post("/api/study-threads", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_read_and_patch_round_trip(api: TestClient) -> None:
    created = _create(api, title="实验报告")
    bundle = created["bundle"]
    thread = bundle["thread"]

    assert created["status"] == "applied"
    assert thread["title"] == "实验报告"
    assert bundle["artifactNoteState"]["status"] == "ready"
    assert bundle["sourceState"]["status"] == "none"

    fetched = api.get(f"/api/study-threads/{thread['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["thread"]["revision"] == 1
    assert fetched.json()["checkpoints"] == []

    replay = api.post(
        "/api/study-threads",
        json={"idempotencyKey": "create-1", "problemStatement": "准备实验报告汇报", "title": "实验报告"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"

    listed = api.get("/api/study-threads")
    assert listed.status_code == 200
    assert listed.json()["threads"][0]["id"] == thread["id"]

    updated = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-1",
            "expectedThreadRevision": 1,
            "checkpointSummary": "讲稿写完了",
            "nextAction": "拿图 3 再讲一次",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["thread"]["revision"] == 2
    assert updated.json()["thread"]["checkpointSummary"] == "讲稿写完了"

    cleared = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-2",
            "expectedThreadRevision": 2,
            "nextAction": None,
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["thread"]["nextAction"] is None
    assert cleared.json()["thread"]["checkpointSummary"] == "讲稿写完了"


def test_stale_thread_revision_is_a_409_with_current_revision(api: TestClient) -> None:
    thread = _create(api)["bundle"]["thread"]
    api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-1",
            "expectedThreadRevision": 1,
            "checkpointSummary": "断点",
        },
    )

    response = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-2",
            "expectedThreadRevision": 1,
            "checkpointSummary": "另一个断点",
        },
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["details"]["currentRevision"] == 2


def test_missing_thread_is_a_404(api: TestClient) -> None:
    response = api.get("/api/study-threads/thread-missing")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_unknown_source_field_is_a_422(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-bad-source",
            "problemStatement": "课题",
            "sourceRef": {"documentId": "doc", "wrong": "x"},
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SOURCE_REF"


def test_checkpoint_and_challenge_wire_shape(api: TestClient) -> None:
    bundle = _create(api)["bundle"]
    thread = bundle["thread"]
    note = bundle["artifactNoteState"]["note"]

    checkpoint = api.post(
        f"/api/study-threads/{thread['id']}/checkpoints",
        json={
            "idempotencyKey": "checkpoint-1",
            "expectedThreadRevision": 1,
            "entryKind": "learning_record",
            "learnerQuote": "先讲图 3 的因果链",
            "checkpointSummary": "讲稿已到因果链",
            "note": {
                "confirmed": True,
                "expectedRevision": note["revision"],
                "appendMarkdown": "- 下次先讲图 3",
            },
        },
    )
    assert checkpoint.status_code == 200, checkpoint.text
    assert checkpoint.json()["checkpoint"]["noteRevision"] == 2
    assert checkpoint.json()["thread"]["revision"] == 2

    challenge = api.post(
        f"/api/study-threads/{thread['id']}/challenges",
        json={
            "idempotencyKey": "challenge-1",
            "expectedThreadRevision": 2,
            "mode": "manual",
            "promptBody": "解释图 3 的因果链。",
        },
    )
    assert challenge.status_code == 200, challenge.text
    body = challenge.json()
    assert body["challenge"]["state"] == "active"
    assert body["challenge"]["promptBody"] == "解释图 3 的因果链。"
    assert body["thread"]["revision"] == 3

    submitted = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-1", "answerText": "图 3 有两个变量。"},
    )
    assert submitted.status_code == 200, submitted.text
    submission = submitted.json()["submission"]
    assert submission["hintUsed"] is False
    assert submission["formalJudgement"]["result"] == "unknown"
    assert submission["formalJudgement"]["source"] == "not_judged"
    assert submission["formalJudgement"]["reason"] == "no_frozen_rubric"
    assert submission["formalJudgement"]["capabilityStatus"] == "unverified"

    # Same key + same answer is a replay, not a second response.
    replay = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-1", "answerText": "图 3 有两个变量。"},
    )
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert (
        replay.json()["submission"]["response"]["id"]
        == submission["response"]["id"]
    )

    second = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-2", "answerText": "再交一次"},
    )
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "CHALLENGE_ALREADY_SUBMITTED"


def _seed_conversation(db_path: Path, conversation_id: str = "conversation-1") -> str:
    with database.get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO conversations (id, title, created_at, updated_at)
            VALUES (?, '为什么会有潮汐锁定', '2026-01-01T00:00:00+00:00',
                    '2026-01-01T00:00:00+00:00')
            """,
            (conversation_id,),
        )
        conn.commit()
    return conversation_id


def _thread_rows(db_path: Path) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM study_threads").fetchone()[0])


def test_conversation_context_is_the_third_source_shape(
    api: TestClient, db_path: Path
) -> None:
    conversation_id = _seed_conversation(db_path)

    created = _create(api, sourceRef={"conversationId": conversation_id})
    thread = created["bundle"]["thread"]

    assert thread["sourceRef"] == {"conversationId": conversation_id}
    assert thread["conversationId"] == conversation_id
    assert created["bundle"]["sourceState"] == {
        "status": "none",
        "source": {"conversationId": conversation_id},
        "detail": "conversation_context",
    }

    replay = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-1",
            "problemStatement": "准备实验报告汇报",
            "sourceRef": {"conversationId": conversation_id},
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert _thread_rows(db_path) == 1


def test_unknown_conversation_context_is_a_404(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-no-conversation",
            "problemStatement": "从一段对话开始",
            "sourceRef": {"conversationId": "conversation-missing"},
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert "教练对话" in response.json()["detail"]["message"]


def test_mixed_source_ref_is_a_422(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-mixed-source",
            "problemStatement": "课题",
            "sourceRef": {
                "conversationId": "conversation-1",
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SOURCE_REF"


def test_read_endpoints_never_create_a_thread(api: TestClient, db_path: Path) -> None:
    assert api.get("/api/study-threads").status_code == 200
    assert api.get("/api/study-threads/thread-missing").status_code == 404
    assert _thread_rows(db_path) == 0

    created = _create(api)["bundle"]["thread"]
    for _ in range(3):
        assert api.get(f"/api/study-threads/{created['id']}").status_code == 200
        assert api.get("/api/study-threads").status_code == 200
        assert (
            api.get(f"/api/study-threads/{created['id']}/practice-questions").status_code
            == 200
        )
        assert (
            api.get(f"/api/study-threads/{created['id']}/practice-pack").status_code
            == 200
        )

    assert _thread_rows(db_path) == 1
