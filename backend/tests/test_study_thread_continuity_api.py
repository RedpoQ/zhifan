"""HTTP shapes for shelving a question, returning and wrapping up."""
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
    assert db_path.exists()
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return TestClient(application)


def _create(api: TestClient) -> dict:
    response = api.post(
        "/api/study-threads",
        json={"idempotencyKey": "create-1", "problemStatement": "准备汇报"},
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]["thread"]


def test_continuity_routes_round_trip_and_expose_projection(
    api: TestClient,
) -> None:
    thread = _create(api)
    patched = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "mainline-1",
            "expectedThreadRevision": 1,
            "checkpointSummary": "主线断点",
            "nextAction": "主线下一步",
        },
    )
    assert patched.status_code == 200, patched.text

    shelved = api.post(
        f"/api/study-threads/{thread['id']}/questions",
        json={
            "idempotencyKey": "shelve-1",
            "expectedThreadRevision": 2,
            "question": "岔开的疑问",
        },
    )
    assert shelved.status_code == 200, shelved.text
    body = shelved.json()
    assert body["checkpoint"]["entryKind"] == "open_question"
    assert body["thread"]["nextAction"] == "主线下一步"
    assert body["continuityState"]["activeQuestion"]["question"] == "岔开的疑问"
    assert body["continuityState"]["mainline"] == {
        "checkpointSummary": "主线断点",
        "nextAction": "主线下一步",
    }

    returned = api.post(
        f"/api/study-threads/{thread['id']}/return",
        json={
            "idempotencyKey": "return-1",
            "expectedThreadRevision": 3,
            "nextAction": "回主线下一步",
        },
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["continuityState"]["activeQuestion"] is None
    assert returned.json()["thread"]["nextAction"] == "回主线下一步"

    wrapped = api.post(
        f"/api/study-threads/{thread['id']}/wrap-up",
        json={
            "idempotencyKey": "wrap-1",
            "expectedThreadRevision": 4,
            "nextAction": "明天继续",
        },
    )
    assert wrapped.status_code == 200, wrapped.text
    assert wrapped.json()["summarySkipped"] is True
    assert wrapped.json()["thread"]["checkpointSummary"] == "主线断点"
    assert wrapped.json()["thread"]["nextAction"] == "明天继续"

    bundle = api.get(f"/api/study-threads/{thread['id']}")
    assert bundle.status_code == 200, bundle.text
    assert bundle.json()["continuityState"] == wrapped.json()["continuityState"]
    assert bundle.json()["thread"]["nextAction"] == "明天继续"


def test_return_without_active_question_is_a_409(api: TestClient) -> None:
    thread = _create(api)

    response = api.post(
        f"/api/study-threads/{thread['id']}/return",
        json={
            "idempotencyKey": "return-none",
            "expectedThreadRevision": 1,
            "nextAction": "回主线",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "NO_ACTIVE_QUESTION"


def test_wrap_up_requires_an_explicit_next_action(api: TestClient) -> None:
    thread = _create(api)

    response = api.post(
        f"/api/study-threads/{thread['id']}/wrap-up",
        json={
            "idempotencyKey": "wrap-empty",
            "expectedThreadRevision": 1,
            "nextAction": "   ",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_STUDY_THREAD_INPUT"
