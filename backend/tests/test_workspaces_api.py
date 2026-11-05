"""HTTP shape of the workspace snapshot API.

`app/api/workspaces.py` must stay thin: validate, call the application layer,
map the contract codes. It may not import `app.storage` (gate G10), so it
resolves the database path through `workspace_snapshot_service.default_db_path()`.

Router registration in `app/api/router.py` belongs to W0, so these tests mount
the router on a local app instead of going through `app.main:app`.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.workspaces import router
from app.storage import database, init_database

ALIAS = "workspace_local"
LAYOUT = {
    "focusedPaneId": "pane_1",
    "layout": {"kind": "pane", "paneId": "pane_1"},
    "panes": [{"paneId": "pane_1", "tabs": [], "activeTabId": None}],
    "viewStates": {},
}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app), db_path


def _put(client: TestClient, workspace_id: str, **overrides):
    body = {"expectedRevision": 0, "schemaVersion": 1, "payload": LAYOUT}
    body.update(overrides)
    return client.put(f"/api/workspaces/{workspace_id}/snapshot", json=body)


def test_get_before_any_save_returns_an_empty_layout_not_an_error(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api

    response = client.get(f"/api/workspaces/{ALIAS}/snapshot")

    assert response.status_code == 200
    assert response.json() == {
        "workspaceId": ALIAS,
        "revision": 0,
        "schemaVersion": None,
        "payload": None,
        "resetRequired": False,
        "degradedReason": None,
        "updatedAt": None,
    }


def test_first_save_returns_the_generated_workspace_id(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    saved = _put(client, ALIAS)

    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["workspaceId"].startswith("workspace_")
    assert body["revision"] == 1
    assert body["payload"]["workspaceId"] == body["workspaceId"]

    fetched = client.get(f"/api/workspaces/{body['workspaceId']}/snapshot")
    assert fetched.status_code == 200
    assert fetched.json() == body


def test_stale_revision_is_a_409_with_the_current_revision(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api
    saved = _put(client, ALIAS).json()

    response = _put(client, saved["workspaceId"], expectedRevision=0)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["details"] == {"expectedRevision": 0, "currentRevision": 1}


def test_unknown_workspace_id_is_a_404(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    _put(client, ALIAS)

    assert client.get("/api/workspaces/workspace_other/snapshot").status_code == 404
    response = _put(client, "workspace_other", expectedRevision=1)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_unsupported_schema_version_is_refused_by_the_service(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api

    response = _put(client, ALIAS, schemaVersion=2)

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "UNSUPPORTED_SCHEMA_VERSION"
    assert detail["details"] == {"supported": 1, "received": 2}


@pytest.mark.parametrize(
    "body",
    [
        {"schemaVersion": 1, "payload": LAYOUT},  # expectedRevision missing
        {"expectedRevision": 0, "payload": LAYOUT},  # schemaVersion missing
        {"expectedRevision": 0, "schemaVersion": 1, "payload": ["not", "an", "object"]},
        {"expectedRevision": -1, "schemaVersion": 1, "payload": LAYOUT},
    ],
)
def test_request_validation_rejects_malformed_bodies(
    api: tuple[TestClient, Path], body: dict
) -> None:
    client, db_path = api

    response = client.put(f"/api/workspaces/{ALIAS}/snapshot", json=body)

    assert response.status_code == 422
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM workspace_snapshots").fetchone()[0] == 0


def test_reads_do_not_write_the_database(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    saved = _put(client, ALIAS).json()
    before = db_path.read_bytes()

    assert client.get(f"/api/workspaces/{ALIAS}/snapshot").status_code == 200
    assert client.get(f"/api/workspaces/{saved['workspaceId']}/snapshot").status_code == 200

    assert db_path.read_bytes() == before
