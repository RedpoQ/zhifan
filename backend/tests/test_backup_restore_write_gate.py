"""The restore window excludes ordinary writes instead of discarding them.

`app/services/backup_service.maintenance_lock` swaps the data root's files and
database while an ordinary API write stays available. Before this gate existed such
a write could commit inside the window and be answered with success, and the swap
then silently overwrote it. These tests pin the contract:

* a write inside the window is refused (`409 BACKUP_MAINTENANCE_ACTIVE`) through the
  real API handler, never answered success and then dropped;
* a connection opened before the restore refuses its commit after the swap
  (`DATABASE_REPLACED`) instead of writing into the replaced database file;
* a second process's write is refused while the data root's lock file is held;
* a write transaction already open before the restore makes the restore refuse with
  `409 BACKUP_WRITER_ACTIVE`, and the write still commits intact.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import backup_restore_service, backup_service, os_file_lock
from app.storage import database, write_gate
from app.storage.repositories import insert_document


def _seed_installation(data_root: Path) -> Path:
    db_path = data_root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    document_dir = data_root / "documents" / "doc_1"
    document_dir.mkdir(parents=True)
    (document_dir / "source.pdf").write_bytes(b"v1")
    (document_dir / "metadata.json").write_text("{}", encoding="utf-8")
    with database.connection(db_path) as conn:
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
    return db_path


def _configure_default_root(monkeypatch: pytest.MonkeyPatch, data_root: Path) -> Path:
    db_path = data_root / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_root)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    return db_path


def _document_title(db_path: Path) -> str:
    with database.get_connection(db_path) as conn:
        row = conn.execute("SELECT title FROM documents WHERE id = 'doc_1'").fetchone()
    return str(row[0])


def test_a_write_inside_the_restore_window_is_refused_not_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "data"
    db_path = _configure_default_root(monkeypatch, data_root)
    _seed_installation(data_root)
    api = TestClient(app)
    snapshot_id = api.post("/api/backups").json()["snapshotId"]

    entered = threading.Event()
    release = threading.Event()
    real_rebase = backup_restore_service._rebase_document_paths

    def blocking_rebase(*args, **kwargs):
        entered.set()
        assert release.wait(20), "the restore window was never released"
        return real_rebase(*args, **kwargs)

    monkeypatch.setattr(backup_restore_service, "_rebase_document_paths", blocking_rebase)

    outcome: dict[str, object] = {}

    def run_restore() -> None:
        try:
            outcome["result"] = backup_service.restore_backup(
                snapshot_id, confirm=True, db_path=db_path
            )
        except BaseException as exc:  # noqa: BLE001 - reported to the assertion below
            outcome["error"] = exc

    worker = threading.Thread(target=run_restore, name="restore-window")
    worker.start()
    try:
        assert entered.wait(20), "the restore never reached its swap window"
        response = api.post(
            "/api/notes",
            json={
                "title": "窗口内写入",
                "bodyMarkdown": "恢复窗口内必须被拒绝",
                "idempotencyKey": "restore-window-write",
            },
        )
    finally:
        release.set()
        worker.join(30)

    assert not worker.is_alive()
    assert "error" not in outcome, outcome.get("error")
    restored = outcome["result"]
    assert isinstance(restored, dict)
    assert restored["verified"] is True
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == write_gate.MAINTENANCE_ACTIVE_CODE
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0

    after = api.post(
        "/api/notes",
        json={
            "title": "恢复后写入",
            "bodyMarkdown": "恢复完成后写入新库",
            "idempotencyKey": "after-restore-write",
        },
    )
    assert after.status_code == 200, after.text
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1


def test_a_connection_opened_before_the_restore_refuses_its_commit(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    db_path = _seed_installation(data_root)
    snapshot_id = backup_service.create_backup(db_path=db_path)["snapshotId"]
    stale = database.get_connection(db_path)
    try:
        restored = backup_service.restore_backup(snapshot_id, confirm=True, db_path=db_path)
        assert restored["verified"] is True
        with pytest.raises(write_gate.WriteRefused) as raised:
            with stale:
                stale.execute("UPDATE documents SET title = 'stale write'")
        assert raised.value.code == write_gate.DATABASE_REPLACED_CODE
    finally:
        stale.close()
    assert _document_title(db_path) == "资料"


def test_a_write_transaction_open_before_the_restore_is_not_lost(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    db_path = _seed_installation(data_root)
    snapshot_id = backup_service.create_backup(db_path=db_path)["snapshotId"]

    writer = database.get_connection(db_path)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE documents SET title = 'in flight' WHERE id = 'doc_1'")
        with pytest.raises(backup_service.BackupError) as raised:
            backup_service.restore_backup(snapshot_id, confirm=True, db_path=db_path)
        assert (raised.value.code, raised.value.status) == ("BACKUP_WRITER_ACTIVE", 409)
        writer.commit()
    finally:
        writer.close()

    assert _document_title(db_path) == "in flight"


_CROSS_PROCESS_WRITE = """
import sys

sys.path.insert(0, sys.argv[1])

from app.services import note_service

try:
    note_service.create_note(
        db_path=sys.argv[2],
        title="跨进程写入",
        body_markdown="数据根被占用时必须被拒绝",
        idempotency_key="cross-process-write",
    )
except RuntimeError as exc:
    print(getattr(exc, "code", type(exc).__name__))
else:
    print("COMMITTED")
"""


def test_a_write_in_another_process_is_refused_while_the_lock_file_is_held(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    db_path = _seed_installation(data_root)
    lock_path = data_root / write_gate.MAINTENANCE_LOCK_NAME
    backend_dir = str(Path(__file__).resolve().parents[1])

    def run_child() -> str:
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                _CROSS_PROCESS_WRITE,
                backend_dir,
                str(db_path),
            ],
            capture_output=True,
            text=True,
            env=dict(os.environ),
            timeout=60,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        return completed.stdout.strip().splitlines()[-1]

    with os_file_lock.ExclusiveFileLock.acquire(lock_path):
        assert run_child() == write_gate.MAINTENANCE_ACTIVE_CODE

    assert run_child() == "COMMITTED"
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
