"""HTTP shape of the backup API.

`app/api/backups.py` must stay thin: validate, call the application layer, map
the contract codes. It may not import `app.storage` (gate G10), so it resolves
the database path through `backup_service.default_db_path()`.

The router is registered in `app/api/router.py` (one line, W1's own registration
to keep merges small), so these tests go through the real `app.main:app`.
"""

from __future__ import annotations

import errno
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database
from app.storage.repositories import insert_document
from tests.support.database_bytes import checkpointed_bytes


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path, Path]:
    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    document_dir = data_root / "documents" / "doc_1"
    document_dir.mkdir(parents=True)
    (document_dir / "source.pdf").write_bytes(b"v1")
    (document_dir / "metadata.json").write_text("{}", encoding="utf-8")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc_1",
            title="资料",
            file_name="a.pdf",
            file_path=str(document_dir / "source.pdf"),
            page_count=1,
            status="ready",
            created_at="t",
            updated_at="t",
        )
        conn.commit()
    return TestClient(app), db_path, data_root


def test_create_list_and_inspect_through_the_api(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, _db_path, _data_root = client

    created = api.post("/api/backups")
    assert created.status_code == 200, created.text
    snapshot_id = created.json()["snapshotId"]

    listing = api.get("/api/backups")
    assert listing.status_code == 200
    assert [entry["snapshotId"] for entry in listing.json()["backups"]] == [snapshot_id]
    assert listing.json()["databasePresent"] is True

    inspected = api.get(f"/api/backups/{snapshot_id}")
    assert inspected.status_code == 200
    assert inspected.json()["verified"] is True
    assert inspected.json()["documents"] == 1


def test_restore_requires_explicit_confirmation_and_restores_when_confirmed(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, _db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"live-v2")

    for payload in (None, {"confirm": False}):
        response = (
            api.post(f"/api/backups/{snapshot_id}/restore")
            if payload is None
            else api.post(f"/api/backups/{snapshot_id}/restore", json=payload)
        )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "BACKUP_CONFIRM_REQUIRED"
        assert "覆盖当前数据" in detail["message"]
        assert source.read_bytes() == b"live-v2"

    restored = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["snapshotId"] == snapshot_id
    assert body["documents"] == 1
    assert source.read_bytes() == b"v1"


def test_unknown_and_invalid_snapshot_ids_are_mapped(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, _db_path, _data_root = client

    missing = api.get("/api/backups/backup_20260101T000000_deadbeef")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "BACKUP_NOT_FOUND"

    invalid = api.get("/api/backups/not-a-valid-id!")
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_BACKUP_ID"


def test_reads_do_not_write_the_database(client: tuple[TestClient, Path, Path]) -> None:
    api, db_path, _data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    before = checkpointed_bytes(db_path)

    api.get("/api/backups")
    api.get(f"/api/backups/{snapshot_id}")

    assert checkpointed_bytes(db_path) == before


def test_backup_of_a_missing_database_is_a_domain_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "empty"
    db_path = data_root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    api = TestClient(app)

    response = api.post("/api/backups")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert not db_path.exists()


def test_an_unverified_snapshot_is_reported_as_unverified(
    client: tuple[TestClient, Path, Path],
) -> None:
    """The API must not turn a snapshot with a missing original into `verified`."""
    api, _db_path, data_root = client
    (data_root / "documents" / "doc_1" / "source.pdf").unlink()

    created = api.post("/api/backups")
    assert created.status_code == 200, created.text
    assert created.json()["consistent"] is False
    snapshot_id = created.json()["snapshotId"]

    inspected = api.get(f"/api/backups/{snapshot_id}")

    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["verified"] is False
    assert {"code": "BACKUP_MISSING_SOURCE", "path": "documents/doc_1/source.pdf"} in (
        inspected.json()["problems"]
    )


def test_a_snapshot_with_foreign_key_violations_is_refused(
    client: tuple[TestClient, Path, Path],
) -> None:
    """The API refuses the restore and leaves the live files alone."""
    api, db_path, data_root = client
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO pages(id, document_id, page_number, text, created_at)"
            " VALUES ('orphan-page', 'missing-doc', 1, 'text', 't')"
        )
        conn.commit()
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"live-now")

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_FOREIGN_KEYS"
    assert detail["details"]["violations"] == 1
    assert source.read_bytes() == b"live-now"


def test_a_full_disk_is_reported_with_a_code(
    client: tuple[TestClient, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk failure must not reach the client as a bare 500 without a code."""
    api, _db_path, _data_root = client

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)

    response = api.post("/api/backups")

    assert response.status_code == 507
    assert response.json()["detail"]["code"] == "BACKUP_NO_SPACE"


def test_restore_api_refuses_without_confirmation_before_any_file_copy(
    client: tuple[TestClient, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    api, _db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"v2")
    calls = 0

    def full(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": False})

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "BACKUP_CONFIRM_REQUIRED"
    assert calls == 0
    assert source.read_bytes() == b"v2"


def test_a_full_disk_during_restore_is_reported_with_a_code(
    client: tuple[TestClient, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    api, _db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"v2")

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 507
    assert response.json()["detail"]["code"] == "BACKUP_NO_SPACE"
    assert source.read_bytes() == b"v2"


def test_restore_while_a_writer_holds_the_database_is_refused(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"v2")

    writer = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE;")
    try:
        response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})
    finally:
        writer.execute("ROLLBACK;")
        writer.close()

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_WRITER_ACTIVE"
    assert "写入进程" in detail["message"]
    assert source.read_bytes() == b"v2"


def test_a_snapshot_missing_a_source_file_is_refused_and_changes_nothing(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, db_path, data_root = client
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.unlink()
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    source.write_bytes(b"live-again")
    before = checkpointed_bytes(db_path)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_UNVERIFIED"
    assert {
        "code": "BACKUP_MISSING_SOURCE",
        "path": "documents/doc_1/source.pdf",
    } in detail["details"]["problems"]
    assert checkpointed_bytes(db_path) == before
    assert source.read_bytes() == b"live-again"


def test_a_drifted_artifact_is_refused_and_changes_nothing(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    artifact = data_root / "backups" / snapshot_id
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    target = "documents/doc_1/source.pdf"
    payload = b"a-different-moment"
    (artifact / target).write_bytes(payload)
    for entry in manifest["files"]:
        if entry["path"] == target:
            entry["bytes"] = len(payload)
            entry["sha256"] = hashlib.sha256(payload).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"live-now")
    before = checkpointed_bytes(db_path)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_UNVERIFIED"
    assert {"code": "BACKUP_DRIFT", "path": target} in detail["details"]["problems"]
    assert checkpointed_bytes(db_path) == before
    assert source.read_bytes() == b"live-now"


def test_an_artifact_without_a_recorded_data_root_is_refused(
    client: tuple[TestClient, Path, Path],
) -> None:
    api, db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    manifest_path = data_root / "backups" / snapshot_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("dataRoot")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"live-now")
    before = checkpointed_bytes(db_path)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_UNVERIFIED"
    assert {"code": "BACKUP_UNKNOWN_DATA_ROOT"} in detail["details"]["problems"]
    assert checkpointed_bytes(db_path) == before
    assert source.read_bytes() == b"live-now"
