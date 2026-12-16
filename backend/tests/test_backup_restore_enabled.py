"""Owner ruling #713: restore is available, explicit, verified and reversible.

The previous guardrails in this module pinned ``BACKUP_RESTORE_DISABLED``; with the
2026-12-12 owner ruling the entry is opened and these tests pin the enabled
contract instead: an explicit confirmation is required, a refused restore leaves
the data root and database unchanged, a confirmed restore rolls the live
installation back to the snapshot, and the artifact stays restorable afterwards.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import backup_service
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes


@pytest.fixture()
def installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    return TestClient(app), data_root, db_path


def _fingerprint(root: Path) -> tuple[tuple[str, ...], tuple[tuple[str, int, int, str], ...]]:
    directories: set[str] = set()
    files: list[tuple[str, int, int, str]] = []
    for directory, subdirectories, filenames in os.walk(root):
        for name in subdirectories:
            directories.add(str((Path(directory) / name).relative_to(root)))
        for name in filenames:
            if name.endswith(("-shm", "-wal")):
                continue
            path = Path(directory) / name
            stat = path.stat()
            files.append(
                (
                    str(path.relative_to(root)),
                    stat.st_size,
                    stat.st_mtime_ns,
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )
            )
    return tuple(sorted(directories)), tuple(sorted(files))


def _create_backup(api: TestClient) -> str:
    response = api.post("/api/backups")
    assert response.status_code == 200, response.text
    return response.json()["snapshotId"]


def _create_note(api: TestClient, key: str = "restore-enabled-note") -> str:
    response = api.post(
        "/api/notes",
        json={
            "title": "恢复测试笔记",
            "bodyMarkdown": "live database change",
            "idempotencyKey": key,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["note"]["id"]


def test_restore_api_requires_explicit_confirmation(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    _create_note(api)
    before_db = checkpointed_bytes(db_path)
    before_data = _fingerprint(data_root)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": False})

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_CONFIRM_REQUIRED"
    assert "覆盖当前数据" in detail["message"]
    assert _fingerprint(data_root) == before_data
    assert checkpointed_bytes(db_path) == before_db


def test_direct_service_restore_refuses_without_confirmation_before_any_change(
    installation,
) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    _create_note(api)
    (data_root / "documents" / "live-only.txt").write_text("keep me", encoding="utf-8")
    before_db = checkpointed_bytes(db_path)
    before_data = _fingerprint(data_root)

    with pytest.raises(backup_service.BackupError) as raised:
        backup_service.restore_backup(snapshot_id, confirm=False, db_path=db_path)

    assert raised.value.code == "BACKUP_CONFIRM_REQUIRED"
    assert raised.value.status == 400
    assert _fingerprint(data_root) == before_data
    assert checkpointed_bytes(db_path) == before_db


def test_api_restore_overwrites_live_data_with_the_snapshot(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    note_id = _create_note(api)
    (data_root / "documents" / "live-only.txt").write_text("keep me", encoding="utf-8")

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshotId"] == snapshot_id
    assert body["verified"] is True
    assert not (data_root / "documents" / "live-only.txt").exists()
    fetched = api.get(f"/api/notes/{note_id}")
    assert fetched.status_code == 404, fetched.text
    assert body["restoredFrom"] == str(data_root / "backups" / snapshot_id)

    # The restored database predates the snapshot's own ledger row; the artifact is
    # still listed from disk and stays restorable by id.
    listing = api.get("/api/backups").json()
    entry = {item["snapshotId"]: item for item in listing["backups"]}[snapshot_id]
    assert entry["inLedger"] is False
    assert entry["artifactPresent"] is True
    again = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})
    assert again.status_code == 200, again.text


def test_restore_refuses_a_tampered_artifact_and_changes_nothing(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    _create_note(api)
    artifact = data_root / "backups" / snapshot_id
    (artifact / "index" / "zhifan.sqlite3").write_bytes(b"tampered artifact bytes")
    before_db = checkpointed_bytes(db_path)
    before_data = _fingerprint(data_root)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "BACKUP_INVALID"
    assert _fingerprint(data_root) == before_data
    assert checkpointed_bytes(db_path) == before_db


def test_restore_refuses_while_a_previous_restore_record_is_pending(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    leftover = data_root / ".restore-previous-20260101T000000-deadbeef"
    leftover.mkdir()
    before_db = checkpointed_bytes(db_path)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "BACKUP_RESTORE_PENDING"
    assert detail["details"]["pendingDirs"] == [str(leftover)]
    assert checkpointed_bytes(db_path) == before_db
    assert leftover.is_dir()


def test_backup_creation_and_reads_remain_available(installation) -> None:
    api, data_root, _db_path = installation

    response = api.post("/api/backups")

    assert response.status_code == 200, response.text
    artifact = data_root / "backups" / response.json()["snapshotId"]
    assert artifact.is_dir()
    assert (artifact / "manifest.json").is_file()
    inspected = api.get(f"/api/backups/{response.json()['snapshotId']}")
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["verified"] is True
