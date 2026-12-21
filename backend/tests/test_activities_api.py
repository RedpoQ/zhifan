"""HTTP shape of the activity/observation API.

`app/api/activities.py` must stay thin: validate, call the application layer,
map the frozen error codes. It may not import `app.storage` (gate G10), which is
why it resolves the database path through `activity_service.default_db_path()`.
"""
from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.activity_service import start_activity
from app.services.teaching_activity_service import abandon_teaching_activity
from app.storage import database, init_database
from app.storage.activity_repository import insert_external_learning_record
from app.storage.repositories import insert_document


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    return TestClient(app), db_path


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


def test_teaching_activity_round_trip_uses_the_existing_status_set(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api
    activity = start_activity(
        activity_kind="teaching",
        title="读懂 DNS",
        activity_id="activity-teaching-run-1",
        resources=[{"kind": "document", "id": "doc-1"}],
        db_path=db_path,
    )

    fetched = client.get(f"/api/activities/{activity['id']}")

    assert fetched.status_code == 200
    assert fetched.json() == activity
    assert fetched.json()["activityKind"] == "teaching"
    assert fetched.json()["status"] == "active"

    abandoned = abandon_teaching_activity(run_id="run-1", db_path=db_path)

    assert abandoned is not None
    assert abandoned["status"] == "abandoned"
    closed = client.get(f"/api/activities/{activity['id']}")
    assert closed.status_code == 200
    assert closed.json()["status"] == "abandoned"
    assert closed.json()["endedAt"] is not None
    with closing(database.get_connection(db_path)) as conn:
        observations = conn.execute(
            "SELECT COUNT(*) FROM learning_observations"
        ).fetchone()[0]
    assert observations == 0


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
    client, db_path = api
    url = "/api/external-learning-records"
    raw_text = "\n  学习者：为什么要主动回忆？\r\n" + "AI：Réponse e\u0301，先试着复述 🧠\n" * 4096 + "\n  "
    source = {"title": "复习方法", "platform": "示例对话"}
    note = {"kind": "note", "id": "note-1", "revision": "3"}
    body = {
        "rawText": raw_text,
        "parsed": {"source": source},
        "occurredOn": "2026-11-05",
        "timezone": "Asia/Shanghai",
        "reportedAt": "2026-11-05T10:00:00+08:00",
        "resourceRef": note,
        "dedupeKey": "external-1",
    }

    first = client.post(url, json=body)
    assert first.status_code == 200, first.text
    saved = first.json()
    record = saved["record"]
    activity_id = saved["activity"]["id"]
    assert saved["status"] == "applied"
    assert record["activityId"] == activity_id

    second = client.post(url, json={
        "rawText": "同一活动的另一段对话", "dedupeKey": "external-2", "activityId": activity_id,
    })
    assert second.status_code == 200, second.text
    second_record = second.json()["record"]
    assert second_record["id"] != record["id"]

    # A new client reads both rows after the write connections have closed.
    with closing(TestClient(app)) as reopened_client:
        fetched = reopened_client.get(f"{url}/{record['id']}")
        assert fetched.status_code == 200
        assert fetched.headers["cache-control"] == "no-store"
        assert fetched.json() == record == {
            "id": record["id"],
            "activityId": activity_id,
            "rawText": raw_text,
            "parsed": {"source": source},
            "occurredOn": body["occurredOn"],
            "timezone": body["timezone"],
            "reportedAt": body["reportedAt"],
            # No provenance sent → stored and projected as NULL (#118).
            "platform": None,
            "sourceUrl": None,
            "sourceType": "user_report",
            "dedupeKey": body["dedupeKey"],
            "createdAt": record["createdAt"],
            "verification": "not_verified",
        }
        fetched_second = reopened_client.get(f"{url}/{second_record['id']}")
        assert fetched_second.status_code == 200
        assert fetched_second.json() == second_record
        assert reopened_client.get(f"/api/activities/{activity_id}").json() == saved["activity"]
        assert saved["activity"]["resources"] == [note]
        assert reopened_client.get(f"/api/activities/{activity_id}/observations").json() == {
            "activityId": activity_id, "observations": [],
        }

    replay = client.post(url, json=body)
    assert replay.status_code == 200
    assert replay.json() == {**saved, "status": "already_applied"}
    for changed_text in ("不同内容", raw_text.strip()):
        conflict = client.post(url, json={**body, "rawText": changed_text})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    with database.readonly_connection(db_path) as conn:
        row = conn.execute(
            "SELECT raw_text FROM external_learning_records WHERE id = ?", (record["id"],)
        ).fetchone()
        assert row["raw_text"] == raw_text
        assert conn.execute("SELECT COUNT(*) FROM external_learning_records").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM learning_activities").fetchone()[0] == 1
        for table in ("answer_attempts", "learning_observations", "weakness_items", "review_tasks"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_external_learning_record_get_uses_read_only_storage(
    api: tuple[TestClient, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = api
    url = "/api/external-learning-records"
    saved = client.post(url, json={"rawText": "原文", "dedupeKey": "read-only"})
    assert saved.status_code == 200
    record = saved.json()["record"]
    before = db_path.read_bytes()

    def reject_writable_connection(*args, **kwargs):
        pytest.fail("GET opened a writable SQLite connection")

    monkeypatch.setattr(database, "get_connection", reject_writable_connection)
    assert client.get(f"{url}/{record['id']}").json() == record
    for unrelated_id in ("external-missing", record["activityId"], record["dedupeKey"]):
        missing = client.get(f"{url}/{unrelated_id}")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert db_path.read_bytes() == before


def test_legacy_external_record_can_be_read_and_replayed(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    activity = start_activity(activity_kind="practice", activity_id="activity-legacy", db_path=db_path)
    with database.connection(db_path) as conn:
        insert_external_learning_record(
            conn,
            id="external-legacy",
            activity_id=activity["id"],
            raw_text="旧版原文",
            parsed_json="{}",
            occurred_on=None,
            timezone=None,
            reported_at="2026-11-05T10:00:00+00:00",
            dedupe_key="legacy-external",
            # Written by the pre-change service for a whitespace-padded request.
            request_fingerprint="c9dc5e0a0a791e0603acb95c603359be0afa014d6c6f078904458a8bf8385f0f",
            created_at="2026-11-05T10:00:00+00:00",
        )

    url = "/api/external-learning-records"
    fetched = client.get(f"{url}/external-legacy")
    assert fetched.status_code == 200
    assert fetched.json()["rawText"] == "旧版原文"
    body = {
        "rawText": "\n旧版原文  ", "dedupeKey": "legacy-external", "activityId": activity["id"],
    }
    replay = client.post(url, json=body)
    assert replay.status_code == 200
    assert replay.json() == {"status": "already_applied", "activity": activity, "record": fetched.json()}
    conflict = client.post(url, json={**body, "rawText": "另一段原文"})
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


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


def test_generic_observation_reserves_artifact_submission_method(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException
    from app.api import activities as route

    monkeypatch.setattr(route, "_call", lambda *a, **kw: pytest.fail("reserved method reached a writer"))
    request = route.ObservationRequest(resourceRef={"kind": "note", "id": "fixture"}, sourceType="user_report",
                                       method=" openui_submission ", dedupeKey="test")
    with pytest.raises(HTTPException) as refused:
        route.record_observation("fixture", request)
    assert refused.value.status_code == 422 and refused.value.detail["code"] == "INVALID_OBSERVATION_METHOD"
