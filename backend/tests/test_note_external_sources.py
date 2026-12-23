"""Note source references through the real routers and versioned SQLite schema."""
from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database, migrations

VERSION = "0024_note_external_sources"
PROVENANCE_VERSION = "0118_external_record_source_fields"
#: Steps a note *read* needs regardless of the note-source step under test: the
#: reading anchor (#1186) is read on every note detail, so it is registered on
#: both sides of the upgrade the same way the #118 provenance step is.
ALSO_REQUIRED = (PROVENANCE_VERSION, "1186_note_source_anchors")
RECORDS = "/api/external-learning-records"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    return database.get_default_database_path()


@pytest.fixture()
def api(db_path: Path):
    database.init_database(db_path)
    with closing(TestClient(app)) as client:
        yield client


def _note(api: TestClient, title: str = "学习笔记", body: str = "我的总结") -> dict:
    response = api.post("/api/notes", json={"title": title, "bodyMarkdown": body})
    assert response.status_code == 200, response.text
    return response.json()["note"]


def _record(api: TestClient, key: str, raw_text: str = "\n学习者：复习？\r\nAI：先回忆 🧠\n ", **fields) -> dict:
    response = api.post(RECORDS, json={
        "rawText": raw_text, "dedupeKey": key, "parsed": {"platform": "示例"}, **fields,
    })
    assert response.status_code == 200, response.text
    return response.json()["record"]


def _detail_url(note: dict) -> str:
    return f"/api/notes/{note['id']}"


def _source_url(note: dict, record_id: str) -> str:
    return f"{_detail_url(note)}/external-sources/{record_id}"


def _source(record: dict, status: str = "available") -> dict:
    return {"recordId": record["id"], "status": status}


def _attach(api: TestClient, note: dict, record: dict, revision: int = 1):
    return api.put(_source_url(note, record["id"]), json={"expectedRevision": revision})


def test_confirmed_save_creates_and_updates_with_sources(api, db_path):
    first, second = _record(api, "confirm-first"), _record(api, "confirm-second")
    create = {
        "title": "确认后的笔记",
        "bodyMarkdown": "第一版",
        "idempotencyKey": "confirm-create",
        "externalRecordId": first["id"],
    }
    created = api.post("/api/notes", json=create)
    assert created.status_code == 200, created.text
    result = created.json()
    note = result["note"]
    assert result == {
        "status": "applied",
        "resourceIds": [note["id"]],
        "revisions": {note["id"]: 1},
        "note": note,
    }
    assert "externalSources" not in note
    assert api.get(_detail_url(note)).json()["externalSources"] == [_source(first)]
    replay = api.post("/api/notes", json=create)
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**result, "status": "already_applied"}

    update = {
        "expectedRevision": 1,
        "bodyMarkdown": "确认修改",
        "idempotencyKey": "confirm-update",
        "externalRecordId": second["id"],
    }
    updated = api.put(_detail_url(note), json=update)
    assert updated.status_code == 200, updated.text
    assert updated.json()["note"]["revision"] == 2
    replay = api.put(_detail_url(note), json=update)
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**updated.json(), "status": "already_applied"}
    detail = api.get(_detail_url(note)).json()
    assert detail["bodyMarkdown"] == update["bodyMarkdown"]
    assert detail["externalSources"] == [
        _source(record) for record in sorted((first, second), key=lambda record: record["id"])
    ]

    for response in (
        api.post("/api/notes", json={**create, "externalRecordId": second["id"]}),
        api.put(_detail_url(note), json={**update, "externalRecordId": first["id"]}),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 2


def test_confirmed_save_rolls_back_when_source_is_missing_or_revision_is_stale(api, db_path):
    source = _record(api, "confirm-available")
    missing = "external-missing"
    create = api.post("/api/notes", json={
        "title": "孤儿笔记",
        "bodyMarkdown": "[[目标]]",
        "idempotencyKey": "confirm-missing-create",
        "externalRecordId": missing,
    })
    assert create.status_code == 404, create.text
    assert create.json()["detail"]["details"] == {"recordId": missing}
    with database.readonly_connection(db_path) as conn:
        for table in ("notes", "note_revisions", "note_search_fts", "note_links", "note_external_sources"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0

    note = _note(api)
    url = _detail_url(note)
    original = api.get(url).json()
    update = {"bodyMarkdown": "[[目标]]", "idempotencyKey": "confirm-retry", "expectedRevision": 1}
    absent = api.put(url, json={**update, "externalRecordId": missing})
    assert absent.status_code == 404, absent.text
    assert absent.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    stale = api.put(url, json={**update, "externalRecordId": source["id"], "expectedRevision": 2})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert api.get(url).json() == original
    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM note_links").fetchone()[0] == 0
    retry = api.put(url, json={**update, "externalRecordId": source["id"]})
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "applied"


def test_confirmed_save_requires_a_key_and_an_update_requires_content(api):
    record = _record(api, "confirm-inputs")
    source = {"externalRecordId": record["id"]}
    for key in ({}, {"idempotencyKey": " "}):
        invalid = api.post("/api/notes", json={"title": "待确认", **source, **key})
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["detail"]["code"] == "INVALID_NOTE_INPUT"
    assert api.get("/api/notes").json()["total"] == 0

    note = _note(api)
    invalid = api.put(_detail_url(note), json={
        **source, "idempotencyKey": "source-only", "expectedRevision": 1,
    })
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["detail"]["code"] == "INVALID_NOTE_INPUT"
    detail = api.get(_detail_url(note)).json()
    assert detail["revision"] == 1
    assert detail["externalSources"] == []


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_confirmed_save_replay_preserves_later_detach_and_soft_delete(api, method):
    record = _record(api, "confirm-detach")
    payload = {
        "title": "后来解绑的笔记",
        "idempotencyKey": "confirm-detach",
        "externalRecordId": record["id"],
    }
    save_url = "/api/notes"
    if method == "PUT":
        note = _note(api)
        save_url = _detail_url(note)
        payload["expectedRevision"] = note["revision"]

    saved = api.request(method, save_url, json=payload)
    assert saved.status_code == 200, saved.text
    note = saved.json()["note"]
    detail_url = _detail_url(note)
    revision = {"expectedRevision": note["revision"]}
    assert api.get(detail_url).json()["externalSources"] == [_source(record)]
    detached = api.delete(_source_url(note, record["id"]), params=revision)
    assert detached.status_code == 200, detached.text
    replay = api.request(method, save_url, json=payload)
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**saved.json(), "status": "already_applied"}
    assert api.get(detail_url).json()["externalSources"] == []

    assert api.delete(detail_url, params=revision).status_code == 200
    replay = api.request(method, save_url, json=payload)
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["note"]["deletedAt"] is not None
    assert api.get(detail_url).status_code == 404


@pytest.mark.parametrize("table", ["note_external_sources", "note_links"])
def test_confirmed_update_rolls_back_on_sqlite_integrity_failure(api, db_path, table):
    note, record = _note(api), _record(api, "confirm-rollback")
    url = _detail_url(note)
    original = api.get(url).json()
    update = {
        "expectedRevision": 1,
        "bodyMarkdown": "会触发笔记链接 [[目标]]",
        "idempotencyKey": "confirm-rollback",
        "externalRecordId": record["id"],
    }
    with database.connection(db_path) as conn:
        conn.execute(f"""
            CREATE TRIGGER fail_confirmed_update BEFORE INSERT ON {table}
            BEGIN
              SELECT RAISE(ABORT, 'forced confirmed write failure');
            END
        """)
    with closing(TestClient(app, raise_server_exceptions=False)) as client:
        failure = client.put(url, json=update)
    assert failure.status_code == 500, failure.text
    assert api.get(url).json() == original
    assert api.get(f"{url}/links").json()["items"] == []
    with database.connection(db_path) as conn:
        assert conn.execute(
            "SELECT 1 FROM note_revisions WHERE idempotency_key = ?", (update["idempotencyKey"],)
        ).fetchone() is None
        conn.execute("DROP TRIGGER fail_confirmed_update")
    retry = api.put(url, json=update)
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "applied"
    assert api.get(url).json()["externalSources"] == [_source(record)]


@pytest.mark.parametrize(("method", "same_key"), [("POST", True), ("PUT", True), ("PUT", False)])
def test_concurrent_confirmed_save_commits_one_revision(api, db_path, method, same_key):
    record = _record(api, "confirm-concurrent")
    payload = {
        "title": "并发保存",
        "idempotencyKey": "confirm-concurrent",
        "externalRecordId": record["id"],
    }
    url = "/api/notes"
    saved_revision = 1
    if method == "PUT":
        note = _note(api)
        url = _detail_url(note)
        payload["expectedRevision"] = note["revision"]
        saved_revision = note["revision"] + 1
    ready = Barrier(2, timeout=5)

    def submit(request_body):
        with closing(TestClient(app)) as client:
            ready.wait()
            return client.request(method, url, json=request_body)

    other_payload = payload if same_key else {**payload, "idempotencyKey": "confirm-concurrent-other"}
    with ThreadPoolExecutor(max_workers=2) as threads:
        requests = [threads.submit(submit, body) for body in (payload, other_payload)]
        first, second = sorted((request.result(timeout=10) for request in requests), key=lambda r: r.status_code)
    assert first.status_code == 200, first.text
    if same_key:
        assert second.status_code == 200, second.text
        assert {first.json()["status"], second.json()["status"]} == {"applied", "already_applied"}
        assert first.json()["note"] == second.json()["note"]
    else:
        assert first.json()["status"] == "applied"
        assert second.status_code == 409, second.text
        error = second.json()["detail"]
        assert error["code"] == "REVISION_CONFLICT"
        assert error["details"]["currentRevision"] == saved_revision
    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == saved_revision
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 1


def test_note_sources_round_trip_after_reopen_without_copying_raw_text(api, db_path):
    note, another_note = _note(api), _note(api, "另一篇笔记")
    first, second = _record(api, "first"), _record(api, "second", "另一段原文")
    before = api.get(_detail_url(note)).json()
    assert before["externalSources"] == []

    for owner, record in ((note, first), (note, second), (another_note, first)):
        applied = _attach(api, owner, record)
        assert applied.status_code == 200, applied.text
        assert applied.json()["status"] == "applied"
    replay = _attach(api, note, first)
    assert replay.status_code == 200 and replay.json()["status"] == "already_applied"

    # All request connections have closed. A new client resolves the same file.
    with closing(TestClient(app)) as reopened:
        original_bytes = db_path.read_bytes()
        detail = reopened.get(_detail_url(note)).json()
        assert detail == {**before, "externalSources": [_source(record) for record in sorted(
            (first, second), key=lambda record: record["id"],
        )]}
        assert reopened.get(_detail_url(another_note)).json()["externalSources"] == [_source(first)]
        expected_records = {first["id"]: first, second["id"]: second}
        for ref in detail["externalSources"]:
            payload = reopened.get(f"{RECORDS}/{ref['recordId']}")
            assert payload.status_code == 200
            assert payload.json() == expected_records[ref["recordId"]]
            assert payload.json()["sourceType"] == "user_report"
            assert payload.json()["verification"] == "not_verified"
        assert db_path.read_bytes() == original_bytes

    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM external_learning_records").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM answer_attempts").fetchone()[0] == 0


def test_revision_conflicts_and_retries_preserve_the_body_and_relationships(api, db_path):
    note = _note(api)
    linked, unlinked = _record(api, "linked"), _record(api, "unlinked")
    assert _attach(api, note, linked).status_code == 200
    updated = api.put(_detail_url(note), json={
        "expectedRevision": 1, "idempotencyKey": "edit", "bodyMarkdown": "编辑后的正文",
    })
    assert updated.status_code == 200, updated.text
    saved = api.get(_detail_url(note)).json()
    assert saved["externalSources"] == [_source(linked)]
    assert saved["revision"] == 2

    stale_add = _attach(api, note, unlinked)
    stale_remove = api.delete(_source_url(note, linked["id"]), params={"expectedRevision": 1})
    for rejected in (stale_add, stale_remove):
        assert rejected.status_code == 409, rejected.text
        detail = rejected.json()["detail"]
        assert detail["code"] == "REVISION_CONFLICT"
        assert detail["details"] == {"noteId": note["id"], "currentRevision": 2}
    assert api.get(_detail_url(note)).json() == saved

    for expected_status in ("applied", "already_applied"):
        removed = api.delete(_source_url(note, linked["id"]), params={"expectedRevision": 2})
        assert removed.status_code == 200, removed.text
        assert removed.json()["status"] == expected_status
    assert api.get(_detail_url(note)).json() == {**saved, "externalSources": []}
    assert api.get(f"{RECORDS}/{linked['id']}").json() == linked
    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 0

    # Opposite writes can apply in turn at the same body revision.
    assert _attach(api, note, linked, revision=2).json()["status"] == "applied"
    assert api.get(_detail_url(note)).json() == saved


def test_soft_deleted_note_hides_sources_and_refuses_link_edits(api, db_path):
    note, record = _note(api), _record(api, "soft-delete")
    assert _attach(api, note, record).status_code == 200
    assert api.delete(_detail_url(note), params={"expectedRevision": 1}).status_code == 200
    assert api.get(_detail_url(note)).status_code == 404
    deleted = api.get(_detail_url(note), params={"includeDeleted": True})
    assert deleted.status_code == 200
    assert deleted.json()["externalSources"] == []
    for response in (
        _attach(api, note, record),
        api.delete(_source_url(note, record["id"]), params={"expectedRevision": 1}),
    ):
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert api.get(f"{RECORDS}/{record['id']}").json() == record
    with database.readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 1


def test_rejects_unknown_source_and_preserves_an_anomalous_missing_reference(api, db_path):
    note, record = _note(api), _record(api, "missing")
    unknown = api.put(_source_url(note, record["activityId"]), json={"expectedRevision": 1})
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert api.get(_detail_url(note)).json()["externalSources"] == []
    assert _attach(api, note, record).status_code == 200
    other_record = _record(api, "same-activity", activityId=record["activityId"])

    # Emulate a damaged/imported SQLite file. Only this fixture connection disables FKs.
    with database.connection(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM external_learning_records WHERE id = ?", (record["id"],))
    before = db_path.read_bytes()
    assert api.get(_detail_url(note)).json()["externalSources"] == [_source(record, "missing")]
    assert api.get(f"{RECORDS}/{record['id']}").status_code == 404
    assert api.get(f"{RECORDS}/{other_record['id']}").json() == other_record
    assert db_path.read_bytes() == before
    assert _attach(api, note, record).status_code == 404
    assert api.delete(_source_url(note, record["id"]), params={"expectedRevision": 1}).status_code == 200
    assert api.get(_detail_url(note)).json()["externalSources"] == []


def test_fresh_schema_enforces_both_foreign_keys_and_restricts_source_deletion(api, db_path):
    note, record = _note(api), _record(api, "foreign-keys")
    insert = "INSERT INTO note_external_sources (note_id, external_record_id) VALUES (?, ?)"
    with database.connection(db_path) as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert list(conn.execute("SELECT version FROM schema_migrations WHERE version = ?", (VERSION,)))
        columns = conn.execute("PRAGMA table_info(note_external_sources)").fetchall()
        assert [(row["name"], row["pk"]) for row in columns] == [("note_id", 1), ("external_record_id", 2)]
        for pair in ((note["id"], "external-missing"), ("note-missing", record["id"])):
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                conn.execute(insert, pair)
        conn.execute(insert, (note["id"], record["id"]))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(insert, (note["id"], record["id"]))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute("DELETE FROM external_learning_records WHERE id = ?", (record["id"],))


def test_upgrade_preserves_old_notes_and_does_not_infer_activity_links(db_path, monkeypatch):
    # The external-record write and read use the #118 provenance columns, which
    # only exist from ``0118_external_record_source_fields`` on, and a note detail
    # reads the #1186 anchor table. This test is about the *note source* step, so
    # those steps are registered on both sides of the upgrade: the only difference
    # the test creates stays "note_external_sources is missing".
    upgrade_steps = tuple(
        step
        for step in migrations.registered()
        if step.version <= VERSION or step.version in ALSO_REQUIRED
    )
    prior_steps = tuple(step for step in upgrade_steps if step.version != VERSION)
    monkeypatch.setattr(migrations, "registered", lambda: upgrade_steps)
    with closing(TestClient(app)) as client:
        with monkeypatch.context() as old_build:
            old_build.setattr(migrations, "registered", lambda: prior_steps)
            database.init_database(db_path)
            target = _note(client, "目标")
            note = _note(client, body="我的正文 [[目标]]")
            record = _record(client, "old", resourceRef={"kind": "note", "id": note["id"]})
            old_links = client.get(f"{_detail_url(note)}/links").json()
            assert old_links["items"][0]["targetNoteId"] == target["id"]
            before_read = db_path.read_bytes()
            missing_table = client.get(_detail_url(note))
            assert missing_table.status_code == 503
            assert missing_table.json()["detail"]["code"] == "MIGRATION_REQUIRED"
            assert db_path.read_bytes() == before_read

        database.init_database(db_path)
        database.init_database(db_path)
        assert client.get(_detail_url(note)).json() == {
            **note,
            "tags": [],
            "goalIds": [],
            "externalSources": [],
            "sourceAnchor": None,
            "studyThread": None,
        }
        assert client.get(f"{_detail_url(note)}/links").json() == old_links
        assert client.get(f"{RECORDS}/{record['id']}").json() == record
        with database.readonly_connection(db_path) as conn:
            head = conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
            ).fetchone()[0]
            assert head == max(step.version for step in upgrade_steps)
            assert conn.execute("SELECT COUNT(*) FROM note_external_sources").fetchone()[0] == 0
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert _attach(client, note, record).status_code == 200


def test_concurrent_add_and_remove_of_different_ids_do_not_overwrite_each_other(api):
    note = _note(api)
    removed, added = _record(api, "removed"), _record(api, "added")
    kept = _record(api, "kept")
    for record in (removed, kept):
        assert _attach(api, note, record).status_code == 200
    ready = Barrier(2, timeout=5)

    def change(method: str, record: dict):
        with closing(TestClient(app)) as client:
            ready.wait()
            path = _source_url(note, record["id"])
            if method == "PUT":
                return client.put(path, json={"expectedRevision": 1})
            return client.delete(path, params={"expectedRevision": 1})

    with ThreadPoolExecutor(max_workers=2) as threads:
        pending = (threads.submit(change, "PUT", added), threads.submit(change, "DELETE", removed))
        for request in pending:
            response = request.result(timeout=10)
            assert response.status_code == 200, response.text
    detail = api.get(_detail_url(note)).json()
    assert detail["externalSources"] == [_source(record) for record in sorted((added, kept), key=lambda record: record["id"])]
    assert detail["revision"] == 1
