"""HTTP shape of the notes API.

`app/api/notes.py` must stay thin: validate, call the application layer, map the
frozen error codes. It may not import `app.storage` (gate G10), which is why it
resolves the database path through `note_service.default_db_path()`.

Router registration in `app/api/router.py` belongs to W0, so these tests mount
the router on a local app instead of going through `app.main:app`.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.notes import router
from app.storage import database


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    api_app = FastAPI()
    api_app.include_router(router, prefix="/api")
    return TestClient(api_app)


def _create(client: TestClient, **overrides) -> dict:
    payload = {
        "title": "笔记",
        "bodyMarkdown": "# 正文\n",
        "idempotencyKey": "create-1",
    }
    payload.update(overrides)
    response = client.post("/api/notes", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_create_read_update_round_trip(api: TestClient) -> None:
    created = _create(api)
    assert created["status"] == "applied"
    note_id = created["note"]["id"]
    assert created["revisions"] == {note_id: 1}
    assert created["resourceIds"] == [note_id]

    fetched = api.get(f"/api/notes/{note_id}")
    assert fetched.status_code == 200
    assert fetched.json()["bodyMarkdown"] == "# 正文\n"

    updated = api.put(
        f"/api/notes/{note_id}",
        json={"expectedRevision": 1, "idempotencyKey": "save-1", "bodyMarkdown": "改过的"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "applied"
    assert updated.json()["note"]["revision"] == 2
    assert updated.json()["note"]["bodyMarkdown"] == "改过的"


def test_replaying_one_save_over_http_is_already_applied(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]
    body = {"expectedRevision": 1, "idempotencyKey": "save-1", "bodyMarkdown": "v2"}

    first = api.put(f"/api/notes/{note_id}", json=body)
    replay = api.put(f"/api/notes/{note_id}", json=body)

    assert first.json()["status"] == "applied"
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["note"]["revision"] == 2


def test_a_stale_revision_is_a_409_with_the_contract_code(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]
    api.put(
        f"/api/notes/{note_id}",
        json={"expectedRevision": 1, "idempotencyKey": "save-1", "bodyMarkdown": "v2"},
    )

    response = api.put(
        f"/api/notes/{note_id}",
        json={"expectedRevision": 1, "idempotencyKey": "save-2", "bodyMarkdown": "覆盖"},
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["details"]["currentRevision"] == 2
    assert api.get(f"/api/notes/{note_id}").json()["bodyMarkdown"] == "v2"


def test_reusing_a_key_for_other_content_is_a_409(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]
    api.put(
        f"/api/notes/{note_id}",
        json={"expectedRevision": 1, "idempotencyKey": "save-1", "bodyMarkdown": "v2"},
    )

    response = api.put(
        f"/api/notes/{note_id}",
        json={"expectedRevision": 2, "idempotencyKey": "save-1", "bodyMarkdown": "不同"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_delete_hides_the_note_but_keeps_it_readable_on_request(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]

    deleted = api.delete(f"/api/notes/{note_id}", params={"expectedRevision": 1})
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "applied"
    assert deleted.json()["note"]["deletedAt"]

    assert api.get(f"/api/notes/{note_id}").status_code == 404
    kept = api.get(f"/api/notes/{note_id}", params={"includeDeleted": True})
    assert kept.status_code == 200
    assert kept.json()["bodyMarkdown"] == "# 正文\n"

    assert api.get("/api/notes").json()["total"] == 0
    assert api.get("/api/notes", params={"includeDeleted": True}).json()["total"] == 1


def test_list_shape_and_paging(api: TestClient) -> None:
    for index in range(3):
        _create(api, title=f"笔记 {index}", idempotencyKey=f"create-{index}")

    page = api.get("/api/notes", params={"limit": 2, "offset": 0}).json()
    assert page["total"] == 3
    assert page["limit"] == 2
    assert page["offset"] == 0
    assert len(page["items"]) == 2
    assert {"id", "title", "bodyMarkdown", "revision", "updatedAt"} <= set(page["items"][0])


def test_unknown_note_is_a_structured_404(api: TestClient) -> None:
    response = api.get("/api/notes/absent")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_the_api_rejects_shape_errors_before_the_service(api: TestClient) -> None:
    assert api.post("/api/notes", json={"title": ""}).status_code == 422
    note_id = _create(api)["note"]["id"]
    assert (
        api.put(
            f"/api/notes/{note_id}",
            json={"expectedRevision": 0, "idempotencyKey": "save-1", "bodyMarkdown": "v2"},
        ).status_code
        == 422
    )
    assert (
        api.put(
            f"/api/notes/{note_id}",
            json={"expectedRevision": 1, "bodyMarkdown": "v2"},
        ).status_code
        == 422
    )
