"""HTTP shape of the activity/observation API.

`app/api/activities.py` must stay thin: validate, call the application layer,
map the frozen error codes. It may not import `app.storage` (gate G10), which is
why it resolves the database path through `activity_service.default_db_path()`.

Router registration in `app/api/router.py` belongs to W0, so these tests mount
the router on a local app instead of going through `app.main:app`.
"""
from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.activities import router
from app.storage import database, init_database
from app.storage.repositories import insert_document


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    api_app = FastAPI()
    api_app.include_router(router, prefix="/api")
    return TestClient(api_app), db_path


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _seed_document(db_path: Path) -> str:
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-1",
            title="测试资料",
            file_name="a.pdf",
            file_path="/a.pdf",
            page_count=1,
            status="ready",
            created_at=_now(),
            updated_at=_now(),
        )
        conn.commit()
        return conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = 'doc-1'"
        ).fetchone()[0]


def _create_activity(client: TestClient) -> dict:
    response = client.post(
        "/api/activities",
        json={
            "activityKind": "practice",
            "title": "练一组题",
            "resources": [{"kind": "document", "id": "doc-1"}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_and_read_an_activity(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create_activity(client)

    assert created["activityKind"] == "practice"
    assert created["resources"] == [{"kind": "document", "id": "doc-1", "revision": None}]

    fetched = client.get(f"/api/activities/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created


def test_unknown_activity_returns_the_contract_error_code(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    response = client.get("/api/activities/activity-missing")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_observation_applies_replays_and_conflicts(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    activity = _create_activity(client)
    url = f"/api/activities/{activity['id']}/observations"
    body = {
        "resourceRef": {"kind": "document", "id": "doc-1"},
        "sourceType": "app_observed",
        "method": "manual_answer",
        "dedupeKey": "submit-1",
        "body": "我的回答",
        "hintUsed": True,
    }

    first = client.post(url, json=body)
    replay = client.post(url, json=body)
    conflict = client.post(url, json={**body, "body": "不同回答"})

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "applied"
    assert first.json()["observation"]["hintUsed"] is True
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["observation"]["id"] == first.json()["observation"]["id"]
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    listed = client.get(url)
    assert listed.status_code == 200
    assert len(listed.json()["observations"]) == 1
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 1


def test_revision_conflict_is_a_409_with_the_frozen_code(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    _seed_document(_db_path)
    activity = _create_activity(client)

    response = client.post(
        f"/api/activities/{activity['id']}/observations",
        json={
            "resourceRef": {"kind": "document", "id": "doc-1"},
            "sourceType": "app_observed",
            "method": "manual_answer",
            "dedupeKey": "submit-1",
            "expectedRevision": "revision_superseded",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "REVISION_CONFLICT"


def test_invalid_source_type_is_a_request_error(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    activity = _create_activity(client)

    response = client.post(
        f"/api/activities/{activity['id']}/observations",
        json={
            "resourceRef": {"kind": "document", "id": "doc-1"},
            "sourceType": "telepathy",
            "method": "manual_answer",
            "dedupeKey": "submit-1",
        },
    )

    assert response.status_code == 422
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 0


def test_external_learning_record_round_trip(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    body = {
        "rawText": "两套听力各约 65%",
        "parsed": {"listening_sets": 2, "accuracy_percent": 65},
        "occurredOn": "2026-11-05",
        "timezone": "Asia/Shanghai",
        "dedupeKey": "external-1",
    }

    first = client.post("/api/external-learning-records", json=body)
    replay = client.post("/api/external-learning-records", json=body)

    assert first.status_code == 200, first.text
    assert first.json()["record"]["sourceType"] == "user_report"
    assert first.json()["record"]["verification"] == "not_verified"
    assert replay.json()["status"] == "already_applied"


def test_legacy_refs_endpoint_is_read_only(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    before = db_path.read_bytes()

    response = client.get("/api/documents/doc-missing/legacy-observation-refs")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert db_path.read_bytes() == before


def test_legacy_refs_page_limit_is_validated(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    _seed_document(db_path)

    response = client.get("/api/documents/doc-1/legacy-observation-refs", params={"limit": 5000})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_PAGE_LIMIT"
