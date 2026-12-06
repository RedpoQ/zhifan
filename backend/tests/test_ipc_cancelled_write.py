"""What a cancelled, timed-out or interrupted write leaves in the database.

``test_cancel_completes_the_same_id_with_499`` in ``test_ipc_worker.py`` pins the
frame. This file pins the *effect*. A write that had already entered a
synchronous handler when the signal arrived must settle as one complete commit,
or as nothing at all: never a half-written note, and never a second revision
after the caller was told the call was cancelled or timed out
(``docs/ARCHITECTURE_CONTRACT.md`` §9.3: "不能用超时或仅丢弃结果声称完整业务取消";
``docs/DESKTOP_IPC_PROTOCOL.md`` §4.5: cancel is best effort).

The handler is *inside* its transaction when the signal arrives, because this
process holds ``BEGIN IMMEDIATE`` on the same database file: the worker's sync
handler is blocked in its own ``BEGIN IMMEDIATE`` until the lock is released.
Every read of the database below while the lock is held is therefore "the caller
was answered and the write had not landed", not a race.
"""

from __future__ import annotations

import signal
import time
from itertools import count
from pathlib import Path

import pytest

from tests.ipc_write_support import (
    HeldWrite,
    assert_no_frame,
    call,
    database_for,
    note_facts,
    open_worker,
    reopen_worker,
    wait_for_revision,
)

BASE_KEY = "cancel-baseline"
CANCEL_KEY = "cancel-me"
TIMEOUT_KEY = "timeout-me"
LATE_CANCEL_KEY = "late-cancel"
KILLED_KEY = "killed-me"


def _create_baseline(worker, ids, note_id: str) -> None:
    call(
        worker,
        ids,
        "POST",
        "/api/notes",
        json={
            "noteId": note_id,
            "title": "取消前的草稿",
            "bodyMarkdown": "基线正文。",
            "idempotencyKey": BASE_KEY,
        },
    )


def _update_payload(key: str) -> dict:
    return {
        "expectedRevision": 1,
        "idempotencyKey": key,
        "title": "取消后的标题",
        "bodyMarkdown": "这条正文只有在事务提交后才应该出现。",
    }


def _baseline(note_id: str) -> dict:
    return {"currentRevision": 1, "revisions": [(1, BASE_KEY)]}


def test_cancelled_write_still_settles_as_one_complete_commit(tmp_path: Path) -> None:
    worker = open_worker(tmp_path)
    try:
        ids = count()
        note_id = "note-under-cancel"
        database = database_for(tmp_path)
        _create_baseline(worker, ids, note_id)

        held = HeldWrite(database)
        try:
            worker.send(
                {
                    "op": "call",
                    "id": "cancelled-write",
                    "method": "PUT",
                    "path": f"/api/notes/{note_id}",
                    "json": _update_payload(CANCEL_KEY),
                }
            )
            # Dispatch into the handler's own transaction takes a few ms; 250 ms
            # is far past it, so the cancel below meets a half-open write rather
            # than a request that never started.
            time.sleep(0.25)
            worker.send({"op": "cancel", "id": "cancelled-write"})
            frame = worker.read(timeout=5)

            assert frame["id"] == "cancelled-write", frame
            assert frame["op"] == "result", frame
            assert frame["status"] == 499, frame

            # The caller has been answered and the write has not landed: the
            # reply is not evidence that the note was not saved, and nothing
            # partial is visible either.
            assert note_facts(database, note_id) == _baseline(note_id)
            held.release()
        finally:
            held.close()

        # One complete commit: the pointer moved once, the ledger has exactly one
        # new revision, and that revision carries this request's key.
        facts = wait_for_revision(database, note_id, 2)
        assert facts == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, CANCEL_KEY)],
        }, facts
        time.sleep(0.3)
        assert note_facts(database, note_id) == facts, "a cancelled call must not append a second write"

        # The caller never saw the success, so it retries: the same key is a
        # replay of that one commit, not a second revision.
        replay = call(
            worker,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(CANCEL_KEY),
        )
        assert replay["body"].count('"already_applied"') == 1, replay
        assert note_facts(database, note_id) == facts
    finally:
        worker.close()


def test_declared_timeout_bounds_the_answer_and_leaves_one_commit(tmp_path: Path) -> None:
    worker = open_worker(tmp_path)
    try:
        ids = count()
        note_id = "note-under-timeout"
        database = database_for(tmp_path)
        _create_baseline(worker, ids, note_id)

        held = HeldWrite(database)
        try:
            started = time.monotonic()
            worker.send(
                {
                    "op": "call",
                    "id": "timed-out-write",
                    "method": "PUT",
                    "path": f"/api/notes/{note_id}",
                    "json": _update_payload(TIMEOUT_KEY),
                    "timeoutMs": 200,
                }
            )
            # Read while the lock is still held: a bounded budget must answer
            # without waiting for the handler, or the budget is not a bound.
            frame = worker.read(timeout=5)
            elapsed_ms = (time.monotonic() - started) * 1000

            assert frame["id"] == "timed-out-write", frame
            assert frame["op"] == "error", frame
            assert frame["error"]["code"] == "IPC_TIMEOUT", frame
            assert elapsed_ms < 1500, f"the 200 ms budget answered after {elapsed_ms:.0f} ms"

            # Timed out, reported, and still not written: the timeout is not a
            # claim about the note.
            assert note_facts(database, note_id) == {
                "currentRevision": 1,
                "revisions": [(1, BASE_KEY)],
            }
            held.release()
        finally:
            held.close()

        facts = wait_for_revision(database, note_id, 2)
        assert facts == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, TIMEOUT_KEY)],
        }, facts
        time.sleep(0.3)
        assert note_facts(database, note_id) == facts

        replay = call(
            worker,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(TIMEOUT_KEY),
        )
        assert replay["body"].count('"already_applied"') == 1, replay
        assert note_facts(database, note_id) == facts
    finally:
        worker.close()


def test_cancel_after_the_write_finished_is_not_a_second_write(tmp_path: Path) -> None:
    """A late cancel is a no-op: no extra frame, no extra revision."""

    worker = open_worker(tmp_path)
    try:
        ids = count()
        note_id = "note-late-cancel"
        database = database_for(tmp_path)
        _create_baseline(worker, ids, note_id)

        worker.send(
            {
                "op": "call",
                "id": "finished-write",
                "method": "PUT",
                "path": f"/api/notes/{note_id}",
                "json": _update_payload(LATE_CANCEL_KEY),
            }
        )
        completed = worker.read()
        assert completed["id"] == "finished-write", completed
        assert completed["status"] == 200, completed
        facts = note_facts(database, note_id)
        assert facts == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, LATE_CANCEL_KEY)],
        }, facts

        worker.send({"op": "cancel", "id": "finished-write"})
        assert_no_frame(worker, 0.5, "a cancel for a finished call must not answer again")
        assert note_facts(database, note_id) == facts

        # The worker still serves: the late cancel did not wedge the channel.
        call(worker, ids, "GET", "/health")
    finally:
        worker.close()


def test_killed_worker_leaves_no_partial_write(tmp_path: Path) -> None:
    """A write interrupted by process death is nothing at all, not half of one.

    Same fixture, harshest interruption: the handler is inside its transaction
    when the process dies, so the read below also proves the database file is
    still usable by the next worker.
    """

    worker = open_worker(tmp_path)
    ids = count()
    note_id = "note-under-kill"
    database = database_for(tmp_path)
    try:
        _create_baseline(worker, ids, note_id)

        held = HeldWrite(database)
        try:
            worker.send(
                {
                    "op": "call",
                    "id": "killed-write",
                    "method": "PUT",
                    "path": f"/api/notes/{note_id}",
                    "json": _update_payload(KILLED_KEY),
                }
            )
            time.sleep(0.25)
            worker.proc.send_signal(signal.SIGKILL)
            assert worker.proc.wait(timeout=10) == -signal.SIGKILL
            held.release()
        finally:
            held.close()

        time.sleep(0.2)
        assert note_facts(database, note_id) == {
            "currentRevision": 1,
            "revisions": [(1, BASE_KEY)],
        }
    finally:
        worker.close()

    # The same data root still works, and the key nobody committed is still free.
    restarted = reopen_worker(tmp_path)
    try:
        replay = call(
            restarted,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(KILLED_KEY),
        )
        assert replay["body"].count('"applied"') == 1, replay
        assert note_facts(database, note_id) == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, KILLED_KEY)],
        }
    finally:
        restarted.close()


if __name__ == "__main__":  # pragma: no cover - manual drive
    raise SystemExit(pytest.main([__file__]))
