"""The run's writer and the status reader must not lock each other out (#421).

``GET /api/agent/runs/{id}`` is polled while the run is live, and the run writes
one event transaction per tool call and per text chunk. With the default
rollback journal a committing writer takes the PENDING lock, which blocks every
new reader until the writer gets its EXCLUSIVE lock, and a reader that is open
when the writer commits blocks that commit. Both sides wait on the shared
``BUSY_TIMEOUT_SECONDS`` and then fail with ``database is locked`` -- observed as
an intermittent 500 from the status endpoint.

The scenario below keeps one read transaction open (the shape a snapshot/backup
read has: `copy_database` streams from a read-only connection), writes events
from two threads at the rate a live run produces them -- retrying like the live
run's event loop, so the pressure is sustained rather than one failed attempt --
and polls the run the way the status endpoint does. Reads and writes must both
succeed without waiting on each other.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.agent.agent_store import ConversationRecord, RunRecord
from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent_store_sqlite import build_store
from app.storage import database

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
POLL_INTERVAL_SECONDS = 0.2
POLL_COUNT = 6
EVENT_INTERVAL_SECONDS = 0.02
READ_BUDGET_SECONDS = 1.0


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def store(db_path: Path):
    return build_store(db_path)


def _seed(store) -> None:
    store.create_conversation(
        ConversationRecord(id="conv-1", title="对话", created_at=NOW, updated_at=NOW)
    )
    store.insert_run(
        RunRecord(
            id="run-1",
            conversation_id="conv-1",
            state=RunState.RUNNING,
            runtime_kind="fake",
            config={},
            user_input="x",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    store.append_event(
        run_id="run-1",
        event_type=EventType.TEXT_DELTA,
        timestamp=NOW,
        payload={"chunk": "seed"},
    )


def test_status_read_does_not_wait_on_the_run_writer(store, db_path: Path) -> None:
    _seed(store)

    stop = threading.Event()
    write_errors: list[str] = []

    def write_events() -> None:
        writer = build_store(db_path)
        chunk = 0
        while not stop.is_set():
            try:
                writer.append_event(
                    run_id="run-1",
                    event_type=EventType.TEXT_DELTA,
                    timestamp=NOW,
                    payload={"chunk": chunk},
                )
            except sqlite3.OperationalError as exc:  # the failure we are hunting
                write_errors.append(str(exc))
                continue
            chunk += 1
            time.sleep(EVENT_INTERVAL_SECONDS)

    threads = [threading.Thread(target=write_events, daemon=True) for _ in range(2)]
    read_errors: list[str] = []
    slowest_read = 0.0

    # An open read transaction, the shape of a snapshot read: it holds SHARED for
    # as long as it is open, which is what a committing writer has to wait out.
    snapshot = database.get_readonly_connection(db_path)
    try:
        snapshot.execute("BEGIN")
        snapshot.execute("SELECT * FROM agent_runs;").fetchall()
        for thread in threads:
            thread.start()

        for _ in range(POLL_COUNT):
            time.sleep(POLL_INTERVAL_SECONDS)
            started = time.monotonic()
            try:
                assert store.get_run("run-1") is not None
            except sqlite3.OperationalError as exc:  # the failure we are hunting
                read_errors.append(str(exc))
                break
            slowest_read = max(slowest_read, time.monotonic() - started)
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=10)
        snapshot.execute("COMMIT")
        snapshot.close()

    assert read_errors == []
    assert write_errors == []
    assert slowest_read < READ_BUDGET_SECONDS
