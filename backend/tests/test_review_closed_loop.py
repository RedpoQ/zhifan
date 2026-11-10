"""P0-E 闭环回归：新复习会话的产品调用顺序。

The new review UI creates a session from a learning unit (``resource_section``
scope), records the first prompt in the same interaction, starts the activity,
accepts answers only while ``active``, closes the activity and reads the finished
session back. These tests drive the mounted API in exactly that order and pin the
semantics the UI relies on:

* a ``prepared`` session refuses answers (``409 INVALID_SESSION_TRANSITION``), so
  "activate first" is a hard precondition, not a UI preference;
* ``activate`` / ``close`` move ``revision`` and the response body is the only
  source of state;
* a finished session stays readable through ``list`` + ``get`` with its records,
  and ``completed`` never becomes mastery.

No schema, service or state-machine change is involved: this is the existing
contract exercised in product order.
"""
from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.review_sessions import router
from app.storage import database, init_database, insert_document, insert_learning_unit

DOCUMENT_ID = "doc-p0e"
UNIT_ID = "lu-p0e"
CONTENT_REVISION = "revision-p0e"
IDEMPOTENCY_KEY = "review-page-session:test-unit"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _seed(db_path: Path) -> None:
    timestamp = _now()
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="P0-E 资料",
            file_name="p0e.pdf",
            file_path="/p0e.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = ?",
            (CONTENT_REVISION, DOCUMENT_ID),
        )
        insert_learning_unit(
            conn,
            id=UNIT_ID,
            document_id=DOCUMENT_ID,
            title="第一章 内存模型",
            summary="",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
            content_revision_id=CONTENT_REVISION,
        )
        conn.commit()


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_dir = tmp_path / "api-data"
    path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    init_database(path)
    _seed(path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _create(api: TestClient, key: str = IDEMPOTENCY_KEY) -> dict:
    created = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "resource_section",
            "scope": {
                "documentId": DOCUMENT_ID,
                "unitId": UNIT_ID,
                "title": "第一章 内存模型",
            },
            "idempotencyKey": key,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def test_create_prompt_activate_answer_close_and_read_back(api: TestClient) -> None:
    # 1) create: the scope resolves to a real row and the session starts prepared.
    created = _create(api)
    assert created["status"] == "applied"
    session = created["session"]
    assert session["state"] == "prepared"
    assert session["revision"] == 1
    assert session["startedAt"] is None
    assert session["endedAt"] is None
    assert session["scope"]["contentRevisionId"] == CONTENT_REVISION
    assert session["records"]["prompts"] == []

    # Repeating the same interaction (same derived key) does not open a second session.
    repeated = _create(api)
    assert repeated["status"] == "already_applied"
    assert repeated["session"]["id"] == session["id"]

    # 2) record_prompt: the workspace is not empty after creation.
    prompt = api.post(
        f"/api/review-sessions/{session['id']}/prompts",
        json={
            "interaction": "recall",
            "body": "不看原文，回忆「第一章 内存模型」讲了什么，写下你还记得的要点。",
            "origin": "user",
            "dedupeKey": "review-page-prompt:test-unit",
        },
    )
    assert prompt.status_code == 200, prompt.text
    prompt_body = prompt.json()["prompt"]
    assert prompt_body["sequence"] == 1

    # A prepared session cannot be answered: the UI must activate first.
    refused = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={"body": "提前作答", "promptId": prompt_body["id"]},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "INVALID_SESSION_TRANSITION"

    # 3) activate: the only edge into ``active``, guarded by the current revision.
    activated = api.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    assert activated.status_code == 200, activated.text
    active = activated.json()
    assert active["state"] == "active"
    assert active["revision"] == session["revision"] + 1
    assert active["startedAt"] is not None
    assert active["endedAt"] is None
    assert [item["id"] for item in active["records"]["prompts"]] == [prompt_body["id"]]

    # A stale revision is refused instead of overwriting the transition.
    stale = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": session["revision"], "state": "completed"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "REVISION_CONFLICT"

    # 4) answer while the activity is active.
    answered = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "容器、镜像与卷三部分。",
            "promptId": prompt_body["id"],
            "selfAssessment": "partial",
            "sourceType": "user_report",
        },
    )
    assert answered.status_code == 200, answered.text
    answer = answered.json()["response"]
    assert answer["verification"] is None
    assert answer["selfAssessmentSource"] == "user_report"
    assert answer["capabilityConclusion"] is None

    # 5) close: completion means the activity ended, never mastery.
    closed = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": active["revision"], "state": "completed"},
    )
    assert closed.status_code == 200, closed.text
    finished = closed.json()
    assert finished["state"] == "completed"
    assert finished["revision"] == active["revision"] + 1
    assert finished["endedAt"] is not None
    assert finished["mastery"] is None

    # Writing after the end is refused, not silently accepted.
    after_end = api.post(
        f"/api/review-sessions/{session['id']}/prompts",
        json={"interaction": "recall", "body": "结束后新增题目"},
    )
    assert after_end.status_code == 409
    assert after_end.json()["detail"]["code"] == "INVALID_SESSION_TRANSITION"

    # 6) history read-back: the list carries the finished state, ``get`` its records.
    listed = api.get("/api/review-sessions")
    assert listed.status_code == 200
    states = {item["id"]: item["state"] for item in listed.json()["sessions"]}
    assert states[session["id"]] == "completed"

    detail = api.get(f"/api/review-sessions/{session['id']}")
    assert detail.status_code == 200
    history = detail.json()
    assert history["state"] == "completed"
    assert history["startedAt"] == finished["startedAt"]
    assert history["endedAt"] == finished["endedAt"]
    assert [item["body"] for item in history["records"]["prompts"]] == [prompt_body["body"]]
    assert [item["body"] for item in history["records"]["responses"]] == ["容器、镜像与卷三部分。"]


def test_abandoned_session_is_readable_history_without_mastery(api: TestClient) -> None:
    session = _create(api, key="review-page-session:abandoned")["session"]
    abandoned = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": session["revision"], "state": "abandoned"},
    )
    assert abandoned.status_code == 200, abandoned.text
    assert abandoned.json()["state"] == "abandoned"
    assert abandoned.json()["endedAt"] is not None
    assert abandoned.json()["mastery"] is None

    listed = api.get("/api/review-sessions").json()["sessions"]
    assert [item["state"] for item in listed if item["id"] == session["id"]] == ["abandoned"]
