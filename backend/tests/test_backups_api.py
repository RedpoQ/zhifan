"""HTTP shape of the backup API.

`app/api/backups.py` must stay thin: validate, call the application layer, map
the contract codes. It may not import `app.storage` (gate G10), so it resolves
the database path through `backup_service.default_db_path()`.

The router is registered in `app/api/router.py` (one line, W1's own registration
to keep merges small), so these tests go through the real `app.main:app`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import database
from app.storage.repositories import insert_document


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


def test_restore_requires_confirmation(client: tuple[TestClient, Path, Path]) -> None:
    api, db_path, data_root = client
    snapshot_id = api.post("/api/backups").json()["snapshotId"]
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"v2")

    refused = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": False})
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "INVALID_RESTORE_REQUEST"
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v2"

    accepted = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["documents"] == 1
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v1"
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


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
    before = db_path.read_bytes()

    api.get("/api/backups")
    api.get(f"/api/backups/{snapshot_id}")

    assert db_path.read_bytes() == before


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
