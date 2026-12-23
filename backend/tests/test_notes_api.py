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
def notes_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    return db_path


@pytest.fixture()
def api(notes_db: Path) -> TestClient:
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


def test_legacy_save_fingerprints_still_replay_with_omitted_or_null_source(api, notes_db):
    create = {"title": "Legacy", "bodyMarkdown": "v1", "idempotencyKey": "legacy-create", "noteId": "legacy-note"}
    update = {"expectedRevision": 1, "bodyMarkdown": "v2", "idempotencyKey": "legacy-update"}
    url = "/api/notes/legacy-note"
    assert api.post("/api/notes", json=create).status_code == 200
    assert api.put(url, json=update).status_code == 200

    # These digests are from the pre-confirmation request payloads.
    with database.readonly_connection(notes_db) as conn:
        fingerprints = dict(conn.execute("SELECT idempotency_key, request_fingerprint FROM note_revisions").fetchall())
    assert fingerprints == {
        "legacy-create": "f3f757d48269b5202cbb70bac47e215106f8f7f39834adc13592c602e8a2c72d",
        "legacy-update": "33b168d0bc4e70444d8e8e925b8f83cc69a93d8bf53ff0e38d754774ce232a0a",
    }
    for suffix in ({}, {"externalRecordId": None}):
        for replay in (api.post("/api/notes", json={**create, **suffix}), api.put(url, json={**update, **suffix})):
            assert replay.status_code == 200, replay.text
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


# ---------------------------------------------------------------------------
# Organization and search
# ---------------------------------------------------------------------------


def test_search_route_wins_over_the_note_id_route(api: TestClient) -> None:
    _create(api, title="二分查找", bodyMarkdown="每次把区间减半", idempotencyKey="create-1")

    response = api.get("/api/notes/search", params={"q": "区间减半"})

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "fts"
    assert body["total"] == 1
    assert body["items"][0]["title"] == "二分查找"


def test_search_separates_validation_empty_and_no_match(api: TestClient) -> None:
    _create(api)

    assert api.get("/api/notes/search", params={"q": ""}).status_code == 422
    assert api.get("/api/notes/search", params={"q": "   "}).status_code == 422

    no_match = api.get("/api/notes/search", params={"q": "完全不存在的词"})
    assert no_match.status_code == 200
    assert no_match.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
        "mode": "fts",
    }


def test_folder_lifecycle_over_http(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]

    created = api.post("/api/notes/folders", json={"name": "算法"})
    assert created.status_code == 200
    folder = created.json()
    assert folder["noteCount"] == 0

    assert api.post("/api/notes/folders", json={"name": "算法"}).status_code == 409

    move = api.put(f"/api/notes/{note_id}/folder", json={"folderId": folder["id"]})
    assert move.status_code == 200
    assert move.json()["folderId"] == folder["id"]

    listed = api.get("/api/notes/folders").json()
    assert listed["items"][0]["noteCount"] == 1
    assert listed["unfiledCount"] == 0
    assert api.get("/api/notes", params={"folderId": folder["id"]}).json()["total"] == 1
    assert api.get("/api/notes", params={"unfiled": True}).json()["total"] == 0

    renamed = api.put(f"/api/notes/folders/{folder['id']}", json={"name": "算法与结构"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "算法与结构"

    deleted = api.delete(f"/api/notes/folders/{folder['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["movedNoteCount"] == 1
    # The note survives, unfiled.
    assert api.get(f"/api/notes/{note_id}").json()["folderId"] is None
    assert api.get("/api/notes", params={"unfiled": True}).json()["total"] == 1


def test_folder_filters_are_mutually_exclusive(api: TestClient) -> None:
    folder = api.post("/api/notes/folders", json={"name": "x"}).json()
    response = api.get("/api/notes", params={"folderId": folder["id"], "unfiled": True})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_NOTE_INPUT"


def test_tag_endpoints_never_delete_notes(api: TestClient) -> None:
    note_id = _create(api)["note"]["id"]
    tag = api.post("/api/notes/tags", json={"name": "复习"}).json()

    tagged = api.put(f"/api/notes/{note_id}/tags", json={"tagIds": [tag["id"]]})
    assert tagged.status_code == 200
    assert [item["name"] for item in tagged.json()["tags"]] == ["复习"]

    listed = api.get("/api/notes/tags").json()
    assert listed["items"][0]["noteCount"] == 1

    deleted = api.delete(f"/api/notes/tags/{tag['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["detachedNoteCount"] == 1

    note = api.get(f"/api/notes/{note_id}")
    assert note.status_code == 200
    assert note.json()["tags"] == []
    assert note.json()["title"] == "笔记"


def test_goal_links_over_http_keep_one_body(api: TestClient, notes_db: Path) -> None:
    import sqlite3

    with sqlite3.connect(notes_db) as conn:
        for goal_id in ("goal-1", "goal-2"):
            conn.execute(
                "INSERT INTO goals (id, created_at) VALUES (?, '2026-11-05T00:00:00+00:00')",
                (goal_id,),
            )
        conn.commit()
    note_id = _create(api)["note"]["id"]

    linked = api.put(f"/api/notes/{note_id}/goals", json={"goalIds": ["goal-1", "goal-2"]})
    assert linked.status_code == 200
    assert linked.json()["goalIds"] == ["goal-1", "goal-2"]

    # one body: a single revision row, unchanged content
    with sqlite3.connect(notes_db) as conn:
        rows = conn.execute(
            "SELECT revision, body_markdown FROM note_revisions WHERE note_id = ?", (note_id,)
        ).fetchall()
    assert rows == [(1, "# 正文\n")]


def test_organization_errors_are_structured(api: TestClient) -> None:
    missing_note = api.put("/api/notes/absent/folder", json={"folderId": None})
    assert missing_note.status_code == 404
    assert missing_note.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    missing_tag = api.delete("/api/notes/tags/absent")
    assert missing_tag.status_code == 404
    assert missing_tag.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    note_id = _create(api)["note"]["id"]
    bad_tags = api.put(f"/api/notes/{note_id}/tags", json={"tagIds": ["absent"]})
    assert bad_tags.status_code == 404
    assert bad_tags.json()["detail"]["details"]["tagId"] == "absent"


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


def test_link_candidates_route_is_static_and_reports_every_match(api: TestClient) -> None:
    _create(api, title="同名", bodyMarkdown="a", idempotencyKey="dup-1")
    _create(api, title="同名", bodyMarkdown="b", idempotencyKey="dup-2")

    response = api.get("/api/notes/link-candidates", params={"label": "同名"})

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert len({candidate["id"] for candidate in body["candidates"]}) == 2
    # Static path: it must not be captured by /notes/{note_id}.
    assert "label" in body


def test_outgoing_links_and_backlinks_over_http(api: TestClient) -> None:
    target = _create(api, title="目标笔记", bodyMarkdown="目标正文", idempotencyKey="t-1")["note"]
    source = _create(
        api, title="来源", bodyMarkdown="参考 [[目标笔记]]", idempotencyKey="s-1"
    )["note"]

    links = api.get(f"/api/notes/{source['id']}/links")
    assert links.status_code == 200
    assert links.json()["total"] == 1
    assert links.json()["items"][0]["targetNoteId"] == target["id"]
    assert links.json()["items"][0]["status"] == "resolved"

    backlinks = api.get(f"/api/notes/{target['id']}/backlinks")
    assert backlinks.status_code == 200
    assert backlinks.json()["total"] == 1
    assert backlinks.json()["items"][0]["sourceNoteId"] == source["id"]
    assert backlinks.json()["items"][0]["label"] == "目标笔记"


def test_ambiguous_and_unresolved_links_are_reported_without_a_target(api: TestClient) -> None:
    _create(api, title="重名", bodyMarkdown="x", idempotencyKey="amb-1")
    _create(api, title="重名", bodyMarkdown="y", idempotencyKey="amb-2")
    source = _create(
        api, title="来源", bodyMarkdown="[[重名]] 与 [[还没写]]", idempotencyKey="s-1"
    )["note"]

    items = api.get(f"/api/notes/{source['id']}/links").json()["items"]
    by_label = {item["label"]: item for item in items}

    assert by_label["重名"]["status"] == "ambiguous"
    assert by_label["重名"]["targetNoteId"] is None
    assert len(by_label["重名"]["candidates"]) == 2
    assert by_label["还没写"]["status"] == "unresolved"
    assert by_label["还没写"]["targetNoteId"] is None
    # and nothing was created for the unresolved label
    assert api.get("/api/notes", params={"limit": 50}).json()["total"] == 3


def test_a_deleted_target_shows_a_broken_link_over_http(api: TestClient) -> None:
    target = _create(api, title="要删的", bodyMarkdown="x", idempotencyKey="t-1")["note"]
    source = _create(api, title="来源", bodyMarkdown="[[要删的]]", idempotencyKey="s-1")["note"]
    api.delete(f"/api/notes/{target['id']}", params={"expectedRevision": 1})

    item = api.get(f"/api/notes/{source['id']}/links").json()["items"][0]

    assert item["status"] == "deleted"
    assert item["targetNoteId"] == target["id"]
    assert "已删除" in item["hint"]
    # A deleted note has no backlink surface of its own.
    assert api.get(f"/api/notes/{target['id']}/backlinks").status_code == 404


def test_link_endpoints_report_structured_errors(api: TestClient) -> None:
    missing = api.get("/api/notes/absent/links")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    blank = api.get("/api/notes/link-candidates", params={"label": ""})
    assert blank.status_code == 422


def test_list_notes_reports_bound_study_thread_attribution(
    api: TestClient, notes_db: Path
) -> None:
    from app.services import study_thread_service

    standalone = _create(api, title="独立笔记", bodyMarkdown="正文", idempotencyKey="st-1")["note"]
    existing = _create(api, title="已有笔记", bodyMarkdown="原内容", idempotencyKey="ex-1")["note"]

    auto_thread = study_thread_service.create_thread(
        db_path=notes_db,
        title="自动笔记线程",
        problem_statement="理解自动创建的坑点笔记",
        idempotency_key="th-auto-1",
    )["bundle"]["thread"]

    reused_thread = study_thread_service.create_thread(
        db_path=notes_db,
        title="绑定已有笔记线程",
        problem_statement="复用已有笔记",
        note_id=existing["id"],
        idempotency_key="th-bound-1",
    )["bundle"]["thread"]

    items = api.get("/api/notes", params={"limit": 50}).json()["items"]
    by_id = {item["id"]: item for item in items}

    assert by_id[standalone["id"]]["studyThread"] is None
    assert by_id[auto_thread["noteId"]]["studyThread"] == {
        "id": auto_thread["id"],
        "title": "自动笔记线程",
    }
    assert by_id[existing["id"]]["studyThread"] == {
        "id": reused_thread["id"],
        "title": "绑定已有笔记线程",
    }
