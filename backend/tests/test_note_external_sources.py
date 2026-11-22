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
    prior_steps = tuple(step for step in migrations.registered() if step.version != VERSION)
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
        assert client.get(_detail_url(note)).json() == {**note, "tags": [], "goalIds": [], "externalSources": []}
        assert client.get(f"{_detail_url(note)}/links").json() == old_links
        assert client.get(f"{RECORDS}/{record['id']}").json() == record
        with database.readonly_connection(db_path) as conn:
            assert conn.execute("SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1").fetchone()[0] == VERSION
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
