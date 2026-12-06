"""Shared drive helpers for the IPC write-side-effect tests.

Two files observe what a *refused*, *cancelled* or *interrupted* write leaves in
the database (``test_ipc_cancelled_write.py``, ``test_ipc_refused_write.py``).
Both need the same small drives: a real worker on an isolated data root, one
call helper, a read-only view of the note ledger, and the cross-process write
lock that parks a synchronous handler inside its own transaction.
"""

from __future__ import annotations

import json
import queue
import sqlite3
import time
from pathlib import Path

from tests.test_ipc_worker import WorkerProcess, read_ready, spawn_worker

#: Tables a write entry may touch. A refusal must leave every one of them alone.
ROW_TABLES = (
    "documents",
    "learning_units",
    "study_threads",
    "study_thread_receipts",
    "study_thread_checkpoints",
    "conversations",
    "messages",
    "notes",
    "note_revisions",
    "note_external_sources",
    "note_links",
)


def database_for(tmp_path: Path) -> Path:
    """The database the worker resolves for this drive, inside the test root."""
    database = tmp_path / "data" / "index" / "zhifan.sqlite3"
    assert database.resolve().is_relative_to(tmp_path.resolve()), (
        "refusing to inspect a database outside this drive's tmp_path"
    )
    return database


def open_worker(tmp_path: Path) -> WorkerProcess:
    worker = spawn_worker(tmp_path)
    read_ready(worker)
    return worker


def reopen_worker(tmp_path: Path) -> WorkerProcess:
    """Boot a new worker on a data root a previous worker already created."""
    worker = WorkerProcess(tmp_path / "home", tmp_path / "data")
    read_ready(worker)
    return worker


def call(worker: WorkerProcess, ids, method: str, path: str, *, status: int = 200, **payload) -> dict:
    frame = call_any(worker, ids, method, path, **payload)
    assert frame.get("status") == status, frame
    return frame


def call_any(worker: WorkerProcess, ids, method: str, path: str, **payload) -> dict:
    """One call whose status the caller does not want to pin."""
    request_id = f"req-{next(ids)}"
    worker.send({"op": "call", "id": request_id, "method": method, "path": path, **payload})
    frame = worker.read()
    assert frame.get("id") == request_id, frame
    return frame


def detail_of(frame: dict) -> dict:
    try:
        detail = json.loads(frame.get("body") or "{}").get("detail")
    except (json.JSONDecodeError, AttributeError):
        return {}
    return detail if isinstance(detail, dict) else {}


def note_facts(database: Path, note_id: str) -> dict:
    """Read the note the way a later reader sees it: pointer plus ledger."""
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT current_revision FROM notes WHERE id = ?;", (note_id,)
        ).fetchone()
        revisions = connection.execute(
            "SELECT revision, idempotency_key FROM note_revisions "
            "WHERE note_id = ? ORDER BY revision;",
            (note_id,),
        ).fetchall()
        return {
            "currentRevision": None if row is None else row[0],
            "revisions": [(revision, key) for revision, key in revisions],
        }
    finally:
        connection.close()


def row_counts(database: Path, tables: tuple[str, ...] = ROW_TABLES) -> dict[str, int]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return {table: connection.execute(f"SELECT count(*) FROM {table};").fetchone()[0] for table in tables}
    finally:
        connection.close()


def wait_for_revision(
    database: Path, note_id: str, revision: int, timeout: float = 10.0
) -> dict:
    """Wait for a handler thread to finish its own transaction."""
    deadline = time.monotonic() + timeout
    facts = note_facts(database, note_id)
    while facts["currentRevision"] != revision:
        if time.monotonic() > deadline:
            raise AssertionError(
                f"the note never reached revision {revision}; facts={facts}. "
                "Either the signal reached the worker before the handler opened "
                "its transaction (nothing was written, so this drive proved "
                "nothing) or a started write did not settle. Both need a look."
            )
        time.sleep(0.02)
        facts = note_facts(database, note_id)
    return facts


class HeldWrite:
    """This process holds the write lock the worker's handler is waiting for."""

    def __init__(self, database: Path) -> None:
        self._connection = sqlite3.connect(database, timeout=5.0, isolation_level=None)
        self._connection.execute("PRAGMA journal_mode = WAL;")
        self._connection.execute("BEGIN IMMEDIATE")

    def release(self) -> None:
        self._connection.execute("COMMIT")

    def close(self) -> None:
        try:
            self._connection.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass
        self._connection.close()


def assert_no_frame(worker: WorkerProcess, timeout: float, why: str) -> None:
    try:
        frame = worker.lines.get(timeout=timeout)
    except queue.Empty:
        return
    raise AssertionError(f"{why}; worker sent {frame}")
