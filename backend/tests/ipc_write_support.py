"""Shared drive helpers for the IPC write-side-effect tests.

Two files observe what a *refused*, *cancelled* or *interrupted* write leaves in
the database (``test_ipc_cancelled_write.py``, ``test_ipc_refused_write.py``).
Both need the same small drives: a real worker on an isolated data root, one
call helper, a read-only view of the note ledger, and the cross-process write
lock that parks a synchronous handler inside its own transaction.

The last two helpers here serve the commit-boundary tests, which need a signal
point *between* a handler's last write and its COMMIT: ``InProcessWorker``
runs the same ``app.ipc_worker.Worker`` in the test process, and
``CommitBarrier`` parks the handler on the commit it is about to make.
``InProcessWorker`` also takes an ``on_frame`` hook, which parks a frame inside
the writer — the other half of that boundary, where the caller could observe the
answer.
"""

from __future__ import annotations

import asyncio
import json
import queue
import sqlite3
import sys
import threading
import time
import types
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


def booted_data_root(tmp_path: Path) -> Path:
    """A data root whose schema was created by the real worker, now stopped."""
    worker = open_worker(tmp_path)
    worker.close()
    return database_for(tmp_path)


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


def watch_note(
    database: Path, note_id: str, seconds: float, interval: float = 0.02
) -> tuple[dict, int]:
    """Poll the note for ``seconds`` and stop at the first change.

    Returns the facts last read and the number of observations taken, so a test
    that asserts "nothing was written" can report the sample it actually took
    instead of a single hopeful sleep.
    """
    baseline = note_facts(database, note_id)
    deadline = time.monotonic() + seconds
    samples = 0
    facts = baseline
    while time.monotonic() < deadline:
        samples += 1
        facts = note_facts(database, note_id)
        if facts != baseline:
            return facts, samples
        time.sleep(interval)
    return facts, samples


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


class _FrameSink:
    """The in-process worker's stdout: frames land in a queue as they are written.

    ``on_frame`` runs in the writing thread before the frame reaches the queue —
    which is where the desktop's stdout pipe would receive it — so a hook that
    blocks there holds ``await FrameWriter.send(...)`` open. That is the only way
    to observe the order between a frame leaving and the code after the send.
    """

    def __init__(self, on_frame=None) -> None:
        self._frames: queue.Queue[dict] = queue.Queue()
        self._pending = b""
        self._on_frame = on_frame

    def write(self, data: bytes) -> int:
        self._pending += data
        while b"\n" in self._pending:
            line, self._pending = self._pending.split(b"\n", 1)
            frame = json.loads(line)
            if self._on_frame is not None:
                self._on_frame(frame)
            self._frames.put(frame)
        return len(data)

    def flush(self) -> None:
        return None

    def read(self, timeout: float = 20.0) -> dict:
        try:
            return self._frames.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError("the in-process worker sent no frame") from exc


class _LiveStdin:
    """The desktop shell's stdin pipe: a frame arrives when the test sends it."""

    def __init__(self) -> None:
        self._frames: queue.Queue[bytes | None] = queue.Queue()

    def readline(self, limit: int = -1) -> bytes:
        frame = self._frames.get()
        return b"" if frame is None else frame

    def send(self, message: dict) -> None:
        self._frames.put(json.dumps(message).encode("utf-8") + b"\n")

    def close(self) -> None:
        self._frames.put(None)


class InProcessWorker:
    """The real worker loop and its app, driven inside the test process.

    The commit-boundary tests need a signal point *between* a handler's last
    write and its COMMIT. No database lock can park a handler there: a
    transaction holds its write lock from ``BEGIN IMMEDIATE`` until COMMIT, so a
    competing writer only ever stops it before it starts. Those tests therefore
    drive the same ``app.ipc_worker.Worker`` here and place the barrier on the
    commit path itself (``CommitBarrier``).

    The frames are the real ones: same ``FrameWriter``, same ``_start_call`` /
    ``_cancel`` / ``_await_call`` code, same ASGITransport into the app.
    """

    def __init__(self, app, monkeypatch, *, on_frame=None) -> None:
        from app import ipc_worker

        self._sink = _FrameSink(on_frame)
        self._stdin = _LiveStdin()
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=self._stdin))
        worker = ipc_worker.Worker(app, ipc_worker.FrameWriter(self._sink))
        self._thread = threading.Thread(
            target=lambda: asyncio.run(worker.run()), name="in-process-ipc", daemon=True
        )
        self._thread.start()
        ready = self.read()
        assert ready.get("op") == "ready", ready

    def send(self, message: dict) -> None:
        self._stdin.send(message)

    def read(self, timeout: float = 20.0) -> dict:
        return self._sink.read(timeout)

    def close(self) -> None:
        self._stdin.close()
        self._thread.join(timeout=20)
        assert not self._thread.is_alive(), "the in-process worker did not stop at EOF"

    def __enter__(self) -> "InProcessWorker":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


class CommitBarrier:
    """A signal point on the worker's commit path, not a retry loop.

    ``app.storage.write_scope.WriteGuardedConnection.commit`` is where an
    abandoned write is refused, so parking a handler there is the deterministic
    version of "the handler has written its rows and has not committed yet".
    ``arrived`` / ``committed`` say which side of the COMMIT the handler reached;
    ``outcome`` records how the commit it was parked on actually ended, so a test
    can report the branch it observed instead of inferring it.

    Instrument this from the test process only: production code has no pause
    hook, and the subprocess drives prove the same contract without one.
    """

    def __init__(self, monkeypatch, *, after_commit: bool = False) -> None:
        from app.storage import write_scope

        self.after_commit = after_commit
        self.arrived = threading.Event()
        self.committed = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.outcome: str | None = None
        self._armed = False
        self.calls = 0
        original = write_scope.WriteGuardedConnection.commit

        def parked(connection) -> None:
            if not self._armed:
                return original(connection)
            self.calls += 1
            if self.after_commit:
                original(connection)
                self.outcome = "committed"
                self.committed.set()
                assert self.release.wait(timeout=30), "the test never released the commit"
                self.finished.set()
                return
            self.arrived.set()
            assert self.release.wait(timeout=30), "the test never released the commit"
            try:
                original(connection)
                self.outcome = "committed"
            except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised
                self.outcome = type(exc).__name__
                raise
            finally:
                self.finished.set()

        monkeypatch.setattr(write_scope.WriteGuardedConnection, "commit", parked)

    def arm(self) -> None:
        self._armed = True

    def disarm(self) -> None:
        self._armed = False


def note_app(monkeypatch, database: Path):
    """The real notes router over this drive's database.

    ``app/api/notes.py`` resolves its path through ``note_service.default_db_path``
    → ``database.get_default_database_path()``, so pointing that one function at
    the drive's file mounts the real route, the real service and the real commit
    boundary. Booting ``app.main.init_app_state`` instead would also start Agent
    runtime assembly, which these tests do not need.
    """
    from fastapi import FastAPI

    from app.api import notes
    from app.storage import database as storage_database

    monkeypatch.setattr(storage_database, "get_default_database_path", lambda: database)
    monkeypatch.setattr(
        storage_database, "get_default_data_dir", lambda: database.parent.parent
    )
    app = FastAPI()
    app.include_router(notes.router, prefix="/api")
    return app
