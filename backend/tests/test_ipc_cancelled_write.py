"""What a cancelled, timed-out or interrupted write leaves in the database.

``test_cancel_completes_the_same_id_with_499`` in ``test_ipc_worker.py`` pins the
frame. This file pins the *effect*, and that effect changed in #510.

**Old evidence (what this file pinned before #510).** A write that had already
entered a synchronous handler when the cancel arrived settled as one complete
commit: the caller received ``status: 499``, the lock was released, and
``currentRevision`` still moved 1 → 2. The write kept going because 95 of the 98
write routes are ``sync def``: Starlette runs them in a worker thread, and
cancelling the awaiting asyncio task says nothing to a thread that is already
inside ``BEGIN IMMEDIATE``.

**Current contract** (``docs/DESKTOP_IPC_PROTOCOL.md`` §4.5,
``docs/ARCHITECTURE_CONTRACT.md`` §9.3 "不能用超时或仅丢弃结果声称完整业务取消").
"Cancelled" means the client already received 499 or ``IPC_TIMEOUT``:

1. a transaction that had COMMITted by then stands — it is never rolled back and
   nothing compensates it;
2. a transaction that had not COMMITted must not commit, and its idempotency
   receipt must not survive, so the retry is an ordinary first application.

The two subprocess drives below park the handler inside its own transaction
(before ``BEGIN IMMEDIATE``, since this process holds the write lock) and prove
point 1 and 2 for cancel and timeout. The two commit-boundary drives place the
handler deterministically on each side of COMMIT, because no database lock can
reach the window between a handler's last write and its COMMIT.
"""

from __future__ import annotations

import signal
import time
from itertools import count
from pathlib import Path

import pytest

from tests.ipc_write_support import (
    CommitBarrier,
    HeldWrite,
    InProcessWorker,
    assert_no_frame,
    booted_data_root,
    call,
    database_for,
    note_app,
    note_facts,
    open_worker,
    reopen_worker,
    watch_note,
)

BASE_KEY = "cancel-baseline"
CANCEL_KEY = "cancel-me"
TIMEOUT_KEY = "timeout-me"
LATE_CANCEL_KEY = "late-cancel"
BOUNDARY_KEY = "boundary-cancel"
COMMITTED_KEY = "boundary-committed"
KILLED_KEY = "killed-me"


def _create_baseline(worker, ids, note_id: str, key: str = BASE_KEY) -> None:
    call(
        worker,
        ids,
        "POST",
        "/api/notes",
        json={
            "noteId": note_id,
            "title": "取消前的草稿",
            "bodyMarkdown": "基线正文。",
            "idempotencyKey": key,
        },
    )


def _update_payload(key: str) -> dict:
    return {
        "expectedRevision": 1,
        "idempotencyKey": key,
        "title": "取消后的标题",
        "bodyMarkdown": "这条正文只有在事务提交后才应该出现。",
    }


def _baseline(key: str = BASE_KEY) -> dict:
    return {"currentRevision": 1, "revisions": [(1, key)]}


def test_cancelled_write_never_commits_and_the_retry_commits_once(tmp_path: Path) -> None:
    """Cancelled inside its transaction: the caller gets 499 and nothing lands.

    Reversed assertion from #510. The same drive used to prove that the cancelled
    write still committed; the contract now says a write that had not COMMITted
    when the caller was answered must not commit, and must not spend its
    idempotency key either.
    """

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

            # The caller has been answered and the write has not landed.
            assert note_facts(database, note_id) == _baseline()
            held.release()
        finally:
            held.close()

        # The released handler writes its rows and then meets the abandoned
        # commit: the ledger may never grow, so watch it instead of assuming one
        # sleep is long enough.
        facts, samples = watch_note(database, note_id, seconds=2.0)
        assert facts == _baseline(), (
            f"a cancelled write still committed after {samples} observations: {facts}"
        )

        # The caller never saw a success, so it retries. Nothing was committed,
        # so the key is free and this retry is the one and only application.
        replay = call(
            worker,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(CANCEL_KEY),
        )
        assert replay["body"].count('"applied"') == 1, replay
        assert '"already_applied"' not in replay["body"], replay
        assert note_facts(database, note_id) == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, CANCEL_KEY)],
        }
        time.sleep(0.3)
        assert note_facts(database, note_id) == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, CANCEL_KEY)],
        }, "one retry must leave exactly one new revision"
    finally:
        worker.close()


def test_timed_out_write_never_commits_and_the_retry_commits_once(tmp_path: Path) -> None:
    """Same contract for the declared budget: an answered timeout is not a write.

    The answer must not wait for the handler (the budget is a bound), so the
    handler is still inside its transaction when the caller is told the request
    timed out — and those uncommitted rows must not land afterwards.
    """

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

            # Timed out, reported, and still not written.
            assert note_facts(database, note_id) == _baseline()
            held.release()
        finally:
            held.close()

        facts, samples = watch_note(database, note_id, seconds=2.0)
        assert facts == _baseline(), (
            f"a timed-out write still committed after {samples} observations: {facts}"
        )

        replay = call(
            worker,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(TIMEOUT_KEY),
        )
        assert replay["body"].count('"applied"') == 1, replay
        assert note_facts(database, note_id) == {
            "currentRevision": 2,
            "revisions": [(1, BASE_KEY), (2, TIMEOUT_KEY)],
        }
    finally:
        worker.close()


def test_cancel_after_the_answer_is_not_a_second_write(tmp_path: Path) -> None:
    """A cancel that arrives after COMMIT is a no-op: no rollback, no second write.

    The caller never saw that answer, so it retries; the retry is a replay of the
    commit that already happened, never a second revision.
    """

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


# ---------------------------------------------------------------------------
# Boundary races: the handler parked on each side of its COMMIT
# ---------------------------------------------------------------------------

#: Each boundary drive is repeated, and every repetition records the branch it
#: observed. The signal point is deterministic (an event on the commit path), so
#: a repetition is a stability check, not a way to hit a race by luck.
BOUNDARY_REPEATS = 3


def test_cancel_between_the_last_write_and_the_commit_refuses_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel lands after the handler wrote its rows, before COMMIT: nothing lands.

    This is the window a database lock cannot construct: a transaction holds the
    write lock from ``BEGIN IMMEDIATE`` to COMMIT, so the only reachable delay
    from another process is *before* the handler starts. The barrier here parks
    the handler on the commit it is about to make, which is exactly the boundary
    the contract names.
    """

    database = booted_data_root(tmp_path)
    app = note_app(monkeypatch, database)
    barrier = CommitBarrier(monkeypatch)
    outcomes: list[str | None] = []

    with InProcessWorker(app, monkeypatch) as worker:
        ids = count()
        for attempt in range(BOUNDARY_REPEATS):
            note_id = f"note-boundary-before-{attempt}"
            baseline_key = f"{BASE_KEY}-{attempt}"
            update_key = f"{BOUNDARY_KEY}-{attempt}"
            _create_baseline(worker, ids, note_id, baseline_key)
            barrier.arm()
            worker.send(
                {
                    "op": "call",
                    "id": f"boundary-before-{attempt}",
                    "method": "PUT",
                    "path": f"/api/notes/{note_id}",
                    "json": _update_payload(update_key),
                }
            )
            assert barrier.arrived.wait(timeout=30), (
                "the handler never reached its commit; this repetition proved nothing"
            )

            worker.send({"op": "cancel", "id": f"boundary-before-{attempt}"})
            frame = worker.read(timeout=10)
            assert frame["id"] == f"boundary-before-{attempt}", frame
            assert frame["status"] == 499, frame

            # Release the parked COMMIT: it is refused, so no row lands.
            barrier.release.set()
            assert barrier.finished.wait(timeout=30), "the parked commit never settled"
            outcomes.append(barrier.outcome)
            barrier.disarm()

            assert note_facts(database, note_id) == _baseline(baseline_key), barrier.outcome
            replay = call(
                worker,
                ids,
                "PUT",
                f"/api/notes/{note_id}",
                json=_update_payload(update_key),
            )
            assert replay["body"].count('"applied"') == 1, replay
            assert note_facts(database, note_id) == {
                "currentRevision": 2,
                "revisions": [(1, baseline_key), (2, update_key)],
            }
            barrier.release.clear()
            barrier.arrived.clear()
            barrier.finished.clear()

    assert outcomes == ["WriteAbandoned"] * BOUNDARY_REPEATS, outcomes
    assert barrier.calls == BOUNDARY_REPEATS, barrier.calls


def test_cancel_after_the_commit_keeps_the_committed_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel lands after COMMIT, before the answer: the commit stands untouched.

    The opposite side of the same boundary. The aborted call already committed,
    so the contract forbids rolling it back or compensating it; the retry repeats
    the same key and is answered ``already_applied`` instead of appending.
    """

    database = booted_data_root(tmp_path)
    app = note_app(monkeypatch, database)
    barrier = CommitBarrier(monkeypatch, after_commit=True)
    committed = {
        "currentRevision": 2,
        "revisions": [(1, BASE_KEY), (2, COMMITTED_KEY)],
    }

    with InProcessWorker(app, monkeypatch) as worker:
        ids = count()
        note_id = "note-boundary-after"
        _create_baseline(worker, ids, note_id)
        barrier.arm()
        worker.send(
            {
                "op": "call",
                "id": "boundary-after",
                "method": "PUT",
                "path": f"/api/notes/{note_id}",
                "json": _update_payload(COMMITTED_KEY),
            }
        )
        assert barrier.committed.wait(timeout=30), (
            "the handler never committed; this drive proved nothing"
        )

        worker.send({"op": "cancel", "id": "boundary-after"})
        frame = worker.read(timeout=10)
        assert frame["id"] == "boundary-after", frame
        assert frame["status"] == 499, frame

        barrier.release.set()
        assert barrier.finished.wait(timeout=30), "the parked handler never settled"
        barrier.disarm()

        # Already committed when the caller was answered: it stays, exactly once.
        assert note_facts(database, note_id) == committed
        facts, samples = watch_note(database, note_id, seconds=1.0)
        assert facts == committed, f"a late cancel rewrote the note ({samples} samples)"

        replay = call(
            worker,
            ids,
            "PUT",
            f"/api/notes/{note_id}",
            json=_update_payload(COMMITTED_KEY),
        )
        assert replay["body"].count('"already_applied"') == 1, replay
        assert note_facts(database, note_id) == committed

    assert barrier.outcome == "committed", barrier.outcome


if __name__ == "__main__":  # pragma: no cover - manual drive
    raise SystemExit(pytest.main([__file__]))
