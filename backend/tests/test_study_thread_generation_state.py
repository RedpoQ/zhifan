"""#1228: the thread bundle reports an in-flight explainer generation, and nothing else.

A refresh throws away the panel's local knowledge but not the attempt. The row keeps
saying ``running`` until its own thread settles it, so the bundle is the one read a
re-mounted panel already makes - publishing the in-flight attempt there means
resuming the *observation* of somebody else's generation costs no extra request.

Three properties are pinned here because each one is a mistake that reads as a
feature:

* the bundle reports a running attempt (so a mounted panel can resume);
* the bundle reports **nothing else** - a settled attempt is the normal explanation
  read's business, and repeating it would make every mount re-read a body nobody
  changed;
* reading the bundle never starts, settles or cancels a generation. A read that
  creates work is the defect this ticket exists to remove (DEF-07).
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app.services import study_thread_service
from app.storage import database, explainer_session_repository

THREAD_KEY = "thread-generation-in-flight"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _conn(db_path: Path):
    return closing(database.get_connection(db_path))


def _write(db_path: Path, run) -> None:
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run(conn)


def _create_thread(db_path: Path) -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="相关系数能推出因果吗？",
        idempotency_key=THREAD_KEY,
    )["bundle"]["thread"]


def _claim_running(db_path: Path, thread_id: str) -> str:
    """Insert the running row a real request would have inserted, without a thread.

    The row alone is the whole state: whatever produced it, an attempt that is
    ``running`` is one whose thread has not settled it yet, which is exactly what a
    re-mounted panel needs to know.
    """
    held: list[dict] = []

    def _insert(conn) -> None:
        row = explainer_session_repository.insert_running(
            conn,
            session_id="exs_bundle_running",
            request_key=f"thread:{thread_id}|False|False",
            learning_unit_id=None,
            study_thread_id=thread_id,
            force_interactive=False,
            regenerate=False,
            created_at="2026-12-24T00:00:00.000000+00:00",
        )
        assert row is not None
        held.append(row)

    _write(db_path, _insert)
    return str(held[0]["id"])


def _bundle(db_path: Path, thread_id: str) -> dict:
    return study_thread_service.get_thread_bundle(thread_id, db_path=db_path)


def test_a_running_attempt_is_reported_with_the_identity_a_resume_needs(
    db_path: Path,
) -> None:
    thread = _create_thread(db_path)
    session_id = _claim_running(db_path, thread["id"])

    generation = _bundle(db_path, thread["id"])["explainerGeneration"]

    assert generation["sessionId"] == session_id
    assert generation["state"] == "running"
    assert generation["forceInteractive"] is False
    assert generation["regenerate"] is False
    assert generation["startedAt"] == "2026-12-24T00:00:00.000000+00:00"


def test_a_thread_with_no_attempt_reports_no_generation(db_path: Path) -> None:
    thread = _create_thread(db_path)

    assert _bundle(db_path, thread["id"])["explainerGeneration"] is None


def test_a_settled_attempt_is_not_reported_by_the_bundle(db_path: Path) -> None:
    """A finished generation is the normal explanation read's business.

    Reporting it here would make every mount re-read a body nobody changed, and a
    panel that reads the same fact twice has to decide which copy wins - a decision
    this bundle does not need to create.
    """
    thread = _create_thread(db_path)
    session_id = _claim_running(db_path, thread["id"])
    settled: list[bool] = []

    def _finish(conn) -> None:
        settled.append(
            explainer_session_repository.finish(
                conn,
                session_id=session_id,
                state="cancelled",
                finished_at="2026-12-24T00:00:01.000000+00:00",
                error_code="RUN_CANCELLED",
                error_message="用户取消了这次讲解生成。",
            )
        )

    _write(db_path, _finish)
    assert settled == [True]

    assert _bundle(db_path, thread["id"])["explainerGeneration"] is None


def test_reading_the_bundle_writes_nothing_and_starts_nothing(db_path: Path) -> None:
    thread = _create_thread(db_path)

    before = _session_rows(db_path)
    _bundle(db_path, thread["id"])
    _bundle(db_path, thread["id"])

    assert _session_rows(db_path) == before == []


def test_a_running_attempt_for_another_thread_is_not_reported(db_path: Path) -> None:
    """The projection is per thread: another thread's work is not this panel's.

    A resume driven by the wrong row would poll a session the learner never sees,
    and would keep the panel "generating" for a thread that is idle.
    """
    busy = _create_thread(db_path)
    other = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="另一个线程的问题。",
        idempotency_key="thread-generation-other",
    )["bundle"]["thread"]
    _claim_running(db_path, busy["id"])

    assert _bundle(db_path, busy["id"])["explainerGeneration"] is not None
    assert _bundle(db_path, other["id"])["explainerGeneration"] is None


def _session_rows(db_path: Path) -> list[tuple]:
    with database.readonly_connection(db_path) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id, state FROM explainer_generation_sessions ORDER BY id"
            ).fetchall()
        ]


# ---------------------------------------------------------------------------
# #1229: the same read reports an in-flight practice-pack generation
# ---------------------------------------------------------------------------


def _claim_pack_running(db_path: Path, thread_id: str) -> str:
    """Insert the running pack row a real request would insert, without a thread.

    The row alone is the whole state: whatever produced it, an attempt that is
    ``running`` is one whose request has not settled yet - exactly what a re-mounted
    pane has to resume instead of starting a second generation.
    """
    from app.services import practice_pack_session_service as pack_sessions

    held: list[dict] = []

    def _insert(conn) -> None:
        claimed = pack_sessions.claim(
            thread_id=thread_id,
            regenerate=False,
            focus_hint=None,
            db_path=db_path,
            conn=conn,
        )
        assert claimed.owned and claimed.session is not None
        held.append(claimed.session)

    _write(db_path, _insert)
    return str(held[0]["id"])


def test_the_bundle_reports_an_in_flight_pack_generation(db_path: Path) -> None:
    thread = _create_thread(db_path)
    session_id = _claim_pack_running(db_path, thread["id"])

    generation = _bundle(db_path, thread["id"])["practicePackGeneration"]

    assert generation is not None
    assert generation["sessionId"] == session_id
    assert generation["state"] == "running"
    assert generation["regenerate"] is False


def test_the_bundle_reports_no_pack_generation_when_none_runs(db_path: Path) -> None:
    thread = _create_thread(db_path)

    assert _bundle(db_path, thread["id"])["practicePackGeneration"] is None


def test_a_settled_pack_generation_is_not_reported_by_the_bundle(db_path: Path) -> None:
    from app.services import practice_pack_session_service as pack_sessions

    thread = _create_thread(db_path)
    session_id = _claim_pack_running(db_path, thread["id"])
    pack_sessions.settle_failed(
        session_id=session_id,
        error_code="MODEL_GENERATION_FAILED",
        error_message="这次出题失败。",
        db_path=db_path,
    )

    assert _bundle(db_path, thread["id"])["practicePackGeneration"] is None


def test_reading_the_bundle_never_starts_a_pack_generation(db_path: Path) -> None:
    from app.storage import practice_pack_session_repository

    thread = _create_thread(db_path)

    _bundle(db_path, thread["id"])

    with _conn(db_path) as conn:
        assert (
            practice_pack_session_repository.latest_for_thread(conn, thread["id"])
            is None
        )
