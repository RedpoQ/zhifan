"""B2 guardrails: backup restoration is intentionally unavailable in 0.1."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import backup_service
from app.storage import database

RESTORE_DISABLED_CODE = "BACKUP_RESTORE_DISABLED"
RESTORE_DISABLED_REASONS = (
    "并发写入",
    "跨数据根路径",
    "journal/启动恢复",
    "创建、校验和列出备份",
)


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


def _db_fingerprint(db_path: Path) -> tuple[int, int, str]:
    stat = db_path.stat()
    return stat.st_size, stat.st_mtime_ns, hashlib.sha256(db_path.read_bytes()).hexdigest()


def _create_backup(api: TestClient) -> str:
    response = api.post("/api/backups")
    assert response.status_code == 200, response.text
    return response.json()["snapshotId"]


def _create_note(api: TestClient) -> str:
    response = api.post(
        "/api/notes",
        json={
            "title": "恢复闸门测试笔记",
            "bodyMarkdown": "live database change",
            "idempotencyKey": "restore-disabled-note-create",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["note"]["id"]


def test_restore_api_returns_disabled_error(installation) -> None:
    api, _data_root, _db_path = installation
    snapshot_id = _create_backup(api)

    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 501, response.text
    detail = response.json()["detail"]
    assert detail["code"] == RESTORE_DISABLED_CODE
    message = detail["message"]
    for reason in RESTORE_DISABLED_REASONS:
        assert reason in message


def test_restore_api_rejects_without_calling_service(
    installation, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, _data_root, _db_path = installation
    snapshot_id = _create_backup(api)

    def must_not_call_restore(*args, **kwargs):
        raise AssertionError("API restore gate delegated to the service")

    monkeypatch.setattr(backup_service, "restore_backup", must_not_call_restore)
    response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})

    assert response.status_code == 501, response.text
    assert response.json()["detail"]["code"] == RESTORE_DISABLED_CODE


def test_direct_service_restore_refuses_before_any_file_or_database_change(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    _create_note(api)
    (data_root / "documents" / "live-only.txt").write_text("keep me", encoding="utf-8")
    before_data = _fingerprint(data_root)
    before_db = _db_fingerprint(db_path)

    raised: Exception | None = None
    try:
        backup_service.restore_backup(snapshot_id, confirm=True, db_path=db_path)
    except Exception as exc:
        raised = exc

    after_data = _fingerprint(data_root)
    after_db = _db_fingerprint(db_path)
    assert before_data == after_data, f"data/ fingerprint changed: {before_data!r} -> {after_data!r}"
    assert before_db == after_db, f"database fingerprint changed: {before_db!r} -> {after_db!r}"
    assert isinstance(raised, backup_service.BackupError), f"unexpected service result: {raised!r}"
    assert raised.code == RESTORE_DISABLED_CODE
    assert raised.status == 501


def test_api_refusal_has_identical_data_and_database_fingerprints(installation) -> None:
    api, data_root, db_path = installation
    snapshot_id = _create_backup(api)
    _create_note(api)
    (data_root / "documents" / "live-only.txt").write_text("keep me", encoding="utf-8")
    before_data = _fingerprint(data_root)
    before_db = _db_fingerprint(db_path)

    response = None
    api_error: Exception | None = None
    try:
        response = api.post(f"/api/backups/{snapshot_id}/restore", json={"confirm": True})
    except Exception as exc:
        api_error = exc

    after_data = _fingerprint(data_root)
    after_db = _db_fingerprint(db_path)
    assert before_data == after_data, f"data/ fingerprint changed: {before_data!r} -> {after_data!r}"
    assert before_db == after_db, f"database fingerprint changed: {before_db!r} -> {after_db!r}"
    assert api_error is None, f"API restore raised instead of returning a refusal: {api_error!r}"
    assert response is not None
    assert response.status_code == 501, response.text
    assert response.json()["detail"]["code"] == RESTORE_DISABLED_CODE


def test_backup_creation_remains_available(installation) -> None:
    api, data_root, _db_path = installation

    response = api.post("/api/backups")

    assert response.status_code == 200, response.text
    artifact = data_root / "backups" / response.json()["snapshotId"]
    assert artifact.is_dir()
    assert (artifact / "manifest.json").is_file()


def test_backup_validation_and_listing_remain_available(installation) -> None:
    api, _data_root, _db_path = installation
    snapshot_id = _create_backup(api)

    inspected = api.get(f"/api/backups/{snapshot_id}")
    listing = api.get("/api/backups")

    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["verified"] is True
    assert listing.status_code == 200, listing.text
    assert snapshot_id in {entry["snapshotId"] for entry in listing.json()["backups"]}


def test_normal_note_write_and_read_remain_available(installation) -> None:
    api, _data_root, _db_path = installation
    note_id = _create_note(api)

    fetched = api.get(f"/api/notes/{note_id}")

    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["bodyMarkdown"] == "live database change"
