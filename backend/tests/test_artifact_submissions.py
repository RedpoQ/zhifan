"""Tests for POST /api/artifacts/{artifact_id}/submissions."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import activity_service, artifact_service
from app.storage import init_database


@pytest.fixture()
def client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app), db_path


def _seed_artifact(db_path: Path) -> str:
    view = artifact_service.create_artifact(
        kind="openui",
        title="二分查找境界探测",
        document=[{"id": "q1", "component": "shortAnswer", "props": {"prompt": "解释边界"}}],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        db_path=db_path,
    )
    return view["artifactId"]


def test_submit_artifact_answer_records_observation_and_replays_idempotently(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    artifact_id = _seed_artifact(db_path)

    payload = {
        "revision": 1,
        "componentId": "q1",
        "answer": {"kind": "short-answer", "text": "闭区间时 left <= right 合法"},
        "hintUsed": True,
        "submittedAt": "2026-11-16T12:00:00Z",
    }
    first = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "applied"
    assert body["observation"]["sourceType"] == "app_observed"
    assert body["observation"]["method"] == "openui_submission"
    assert body["observation"]["hintUsed"] is True
    assert body["observation"]["body"] == "闭区间时 left <= right 合法"

    listed = activity_service.list_observations(body["activityId"], db_path=db_path)
    assert len(listed["observations"]) == 1

    # The submission also answers "what does this mean for me?": the card is not
    # bound to a question, so nothing is judged and nothing is claimed, but the
    # hint fact and the pending-diagnosis state are reported back.
    feedback = body["feedback"]
    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["blindSpot"]["kind"] == "hint_dependency"
    assert feedback["blindSpot"]["recorded"] is False
    assert feedback["review"]["scheduleId"]

    replay = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["observation"]["id"] == body["observation"]["id"]

    conflict = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={**payload, "answer": {"kind": "short-answer", "text": "不同答案"}},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_submit_artifact_answer_rejects_stale_revision_and_missing_artifact(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    artifact_id = _seed_artifact(db_path)

    stale = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 2,
            "componentId": "q1",
            "answer": {"kind": "choice", "optionIndex": 0},
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "REVISION_CONFLICT"

    missing = client.post(
        "/api/artifacts/art_missing/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "choice", "optionIndex": 0},
        },
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
