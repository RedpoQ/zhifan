"""The fake runtime must never report a finish its owner can no longer receive.

A ``hang`` runtime runs on its own thread. Everything that thread reports goes
through the run service, which reads and writes the store. Once a test's store
is gone (its temporary database was removed, or the run was abandoned by a
starved shutdown budget), a late report is an ``OperationalError`` raised on a
daemon thread that nobody joins.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Iterator

import pytest

from app.services.agent.fake_runtime import FakeRuntime, _Callbacks
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeOutcome,
    RuntimeStartRequest,
)
from app.services.agent_store_sqlite import build_store
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

POLL_SECONDS = 2.0
POLL_INTERVAL = 0.01


def _request(run_id: str = "run-1") -> RuntimeStartRequest:
    snapshot = RuntimeConfigSnapshot(
        provider_profile_id="profile-test",
        provider="deepseek-official",
        model_id="deepseek-v4-flash",
        base_url="https://api.deepseek.com",
        credential_ref="secret://deepseek/current",
    )
    return RuntimeStartRequest(run_id=run_id, config=snapshot, user_input="ping")


def _wait_for(predicate) -> bool:  # type: ignore[no-untyped-def]
    """Give a leaked worker every chance to do the wrong thing."""

    deadline = time.monotonic() + POLL_SECONDS
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(POLL_INTERVAL)
    return predicate()


class _HandleRecordingRuntime(FakeRuntime):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.handle = None

    def start(self, request, callbacks):  # type: ignore[no-untyped-def]
        self.handle = super().start(request, callbacks)
        return self.handle


@pytest.fixture
def unhandled_thread_errors() -> Iterator[list[BaseException]]:
    """Collect what a leaked worker raises instead of letting pytest absorb it."""

    errors: list[BaseException] = []
    previous = threading.excepthook

    def record(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            errors.append(args.exc_value)

    threading.excepthook = record
    try:
        yield errors
    finally:
        threading.excepthook = previous


def test_close_does_not_leave_a_finish_the_worker_still_owes() -> None:
    runtime = FakeRuntime(mode="hang")
    finished: list[RuntimeOutcome] = []
    handle = runtime.start(
        _request(), _Callbacks(on_event=lambda draft: None, on_finished=finished.append)
    )

    # A budget-starved owner clamps the close to whatever time it has left; it
    # is not willing to wait for the worker at all.
    runtime.close(handle, timeout_seconds=0)

    assert not _wait_for(lambda: bool(finished)), (
        "close() returned while the worker was still going to call on_finished"
    )


def test_a_leaked_worker_does_not_read_a_store_that_is_gone(
    tmp_path: Path, unhandled_thread_errors: list[BaseException]
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    runtime = _HandleRecordingRuntime(mode="hang")
    services, _store, _clock = make_services(
        store=build_store(db_path), db_path=db_path, runtime=runtime,
        profile=default_profile(),
    )
    conversation = services.conversations.create(title="t562")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="ping",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=runtime)
    assert runtime.handle is not None

    # The test's temporary database is removed while the worker is still alive:
    # this is what every leaked worker eventually meets.
    shutil.rmtree(tmp_path)
    runtime.close(runtime.handle, timeout_seconds=0)

    assert not _wait_for(lambda: bool(unhandled_thread_errors)), [
        f"{type(error).__name__}: {error}" for error in unhandled_thread_errors
    ]
