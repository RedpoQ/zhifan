"""The formal challenge slot survives the review session that ends under it.

D-10: a challenge is bound to one review session. Closing that session by any
other entry point (the workspace "end activity" button, ``ReviewView``'s
``abandoned``) used to leave the thread's single formal slot occupied forever:
``submit_challenge`` answered ``INVALID_SESSION_TRANSITION``, ``start_challenge``
handed the dead challenge back as ``reused`` and the coach recommendation was a
permanent ``active_challenge_conflict``. ``abandoned`` is a terminal state the
challenge state machine already has, so a challenge whose session ended moves
there and the next ``start_challenge`` opens a fresh one.

D-11: two concurrent ``record_challenge_feedback`` calls on one saved answer must
cost one model call, and the loser gets an explicit ``409`` - never an unmapped
server error, and never a second generation.

Both are asserted on the real migrated database, and D-11 also through the real
HTTP surface so the status code, not just the exception type, is evidence.
"""
from __future__ import annotations

import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study_threads import router
from app.services import review_session_service, study_thread_service
from app.services.study_thread_service import StudyThreadError
from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


def _create(db_path: Path) -> dict:
    return study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="准备实验报告汇报",
        idempotency_key="create-1",
    )["bundle"]["thread"]


def _start(db_path: Path, thread: dict, *, key: str, revision: int, **kwargs) -> dict:
    kwargs.setdefault("prompt_body", "解释图 3 展示的因果链。")
    return study_thread_service.start_challenge(
        thread["id"],
        db_path=db_path,
        idempotency_key=key,
        expected_thread_revision=revision,
        mode="manual",
        **kwargs,
    )


def _thread(db_path: Path, thread_id: str) -> dict:
    return study_thread_service.get_thread_bundle(
        thread_id, db_path=db_path
    )["thread"]


def _challenge_state(db_path: Path, prompt_id: str) -> str:
    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT state FROM study_thread_challenges WHERE prompt_id = ?;",
            (prompt_id,),
        ).fetchone()
    assert row is not None
    return str(row["state"])


def _submit(db_path: Path, thread: dict, prompt_id: str, *, key: str) -> dict:
    return study_thread_service.submit_challenge(
        thread["id"],
        prompt_id,
        db_path=db_path,
        idempotency_key=key,
        answer_text="图 3 有两个变量，因果链从中断处开始。",
    )


def _close_bound_session(db_path: Path, review_session_id: str) -> None:
    """End the activity the way the workspace does, from the Review owner."""
    session = review_session_service.get_session(
        review_session_id, db_path=db_path, include_records=False
    )
    review_session_service.close_session(
        review_session_id,
        db_path=db_path,
        expected_revision=int(session["revision"]),
        state="completed",
    )


# --- D-10: the session ends, the formal slot reopens -----------------------


def test_closing_the_bound_session_retires_the_challenge_and_reopens_the_slot(
    db_path: Path,
) -> None:
    thread = _create(db_path)
    first = _start(db_path, thread, key="challenge-1", revision=1)["challenge"]

    _close_bound_session(db_path, first["reviewSessionId"])

    # The submission is still refused: the activity it belonged to ended. What
    # changed is that the refusal is no longer the end of the story.
    with pytest.raises(StudyThreadError) as excinfo:
        _submit(db_path, thread, first["promptId"], key="submit-dead")
    assert excinfo.value.status == 409

    # The learner's next "start a challenge" opens a real one instead of being
    # handed the dead challenge back as a reuse.
    current = _thread(db_path, thread["id"])
    second = _start(db_path, current, key="challenge-2", revision=current["revision"])

    assert second["status"] == "applied"
    assert second["challenge"]["promptId"] != first["promptId"]
    assert second["challenge"]["reviewSessionId"] != first["reviewSessionId"]
    assert second["challenge"]["state"] == "active"
    # No new state was invented: the dead challenge reached the terminal state the
    # state machine already declared.
    assert _challenge_state(db_path, first["promptId"]) == "abandoned"

    # And the fresh challenge is a working formal slot again.
    submitted = _submit(db_path, second["thread"], second["challenge"]["promptId"], key="submit-2")
    assert submitted["status"] == "applied"
    assert _challenge_state(db_path, second["challenge"]["promptId"]) == "submitted"


def test_submitting_into_an_ended_session_also_retires_the_challenge(
    db_path: Path,
) -> None:
    """Whoever notices the ended session retires the slot, not just ``start``.

    The open card in the thread only offers a submit. If submitting is the only
    command that ever notices the ended session, the slot stays occupied and the
    next page load hands the learner the same dead card again - the deadlock the
    issue reports, one reload later.
    """
    thread = _create(db_path)
    first = _start(db_path, thread, key="challenge-1", revision=1)["challenge"]
    _close_bound_session(db_path, first["reviewSessionId"])

    with pytest.raises(StudyThreadError) as excinfo:
        _submit(db_path, thread, first["promptId"], key="submit-dead")
    assert excinfo.value.status == 409
    assert _challenge_state(db_path, first["promptId"]) == "abandoned"

    # The bundle the page loads from no longer offers the dead challenge, so the
    # "start a challenge" controls are reachable again.
    bundle = study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
    assert bundle["activeChallenge"] is None

    # A second submit (the learner's retry) is still a stated 409, not a server
    # error, and does not move the retired challenge again.
    with pytest.raises(StudyThreadError) as retried:
        _submit(db_path, thread, first["promptId"], key="submit-dead-2")
    assert retried.value.status == 409
    assert "请开始一次新的正式练习" in str(retried.value)
    assert _challenge_state(db_path, first["promptId"]) == "abandoned"


def test_accepted_coach_recommendation_is_not_blocked_by_a_dead_challenge(
    db_path: Path,
) -> None:
    """The ``allow_active_reuse=False`` path (accepting a coach recommendation).

    It refuses *any* open challenge that is not its own receipt, so a challenge
    whose session ended used to block adoption permanently
    (``409 active_challenge_conflict``).
    """
    thread = _create(db_path)
    first = _start(db_path, thread, key="challenge-1", revision=1)["challenge"]
    _close_bound_session(db_path, first["reviewSessionId"])

    current = _thread(db_path, thread["id"])
    adopted = _start(
        db_path,
        current,
        key="recommendation-1",
        revision=current["revision"],
        allow_active_reuse=False,
        prompt_body="换一个角度：这条因果链的第二个变量是什么？",
    )

    assert adopted["status"] == "applied"
    assert adopted["challenge"]["promptId"] != first["promptId"]
    assert _challenge_state(db_path, first["promptId"]) == "abandoned"


def test_an_open_challenge_on_a_live_session_is_still_reused(db_path: Path) -> None:
    """The exit path must not make a live challenge look abandoned."""
    thread = _create(db_path)
    first = _start(db_path, thread, key="challenge-1", revision=1)["challenge"]

    current = _thread(db_path, thread["id"])
    reused = _start(db_path, current, key="challenge-2", revision=current["revision"])

    assert reused["status"] == "reused"
    assert reused["challenge"]["promptId"] == first["promptId"]
    assert _challenge_state(db_path, first["promptId"]) == "active"


# --- D-11: two clicks, one generation, one explicit conflict ---------------


@pytest.fixture()
def app(db_path: Path) -> FastAPI:
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return application


def _answered_thread(db_path: Path) -> tuple[dict, dict]:
    thread = _create(db_path)
    challenge = _start(db_path, thread, key="challenge-1", revision=1)["challenge"]
    _submit(db_path, thread, challenge["promptId"], key="submit-1")
    return thread, challenge


def test_concurrent_feedback_generates_once_and_refuses_the_second(
    app: FastAPI,
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread, challenge = _answered_thread(db_path)
    calls: list[int] = []

    def slow_comment(
        *, prompt_body: str, answer_text: str, hint_used: bool, conversation_id=None
    ):
        # The counter is taken before the sleep: two overlapping callers must get
        # two *different* texts, which is what makes the second write a conflict.
        call = len(calls) + 1
        calls.append(call)
        # Long enough that the two requests really overlap.
        time.sleep(0.3)
        return f"第 {call} 次生成的点评", f"model-ref-{call}"

    monkeypatch.setattr(
        "app.services.study_thread_coaching.comment_on_response", slow_comment
    )

    url = f"/api/study-threads/{thread['id']}/challenges/{challenge['promptId']}/feedback"
    ready = threading.Barrier(2, timeout=15)

    def click() -> object:
        # ``raise_server_exceptions=False``: an unmapped exception is observed as
        # the 500 the learner would see, not as a test-time traceback.
        with closing(TestClient(app, raise_server_exceptions=False)) as client:
            ready.wait()
            return client.post(url)

    results: list[object] = []
    threads = [threading.Thread(target=lambda: results.append(click())) for _ in range(2)]
    for worker in threads:
        worker.start()
    for worker in threads:
        worker.join(timeout=30)

    codes = sorted(
        getattr(result, "status_code", 0) for result in results
    )
    assert codes == [200, 409], [
        f"model_calls={len(calls)}",
        *(
            (getattr(r, "status_code", None), getattr(r, "text", repr(r)))
            for r in results
        ),
    ]
    assert len(calls) == 1

    conflict = next(r for r in results if getattr(r, "status_code", 0) == 409)
    detail = conflict.json()["detail"]
    # The same code the feedback row's own unique dedupe key already produces for
    # "one commentary per answer" - the loser is not told something new.
    assert detail["code"] == "IDEMPOTENCY_CONFLICT"
    assert detail["details"]["reason"] == "feedback_in_flight"


def test_a_commentary_written_elsewhere_is_a_409_not_a_server_error(
    app: FastAPI, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write, not just the pre-check, must refuse a duplicate as a stated 409.

    Another process (another worker, a second click before the in-process claim
    existed) can commit this answer's commentary between this request's snapshot
    read and its write. The row's own unique ``dedupe_key`` then refuses the
    write, and that refusal used to leave the command as an unmapped exception -
    the 500 in the issue, one layer below the model call.
    """
    thread, challenge = _answered_thread(db_path)
    submission = study_thread_service.get_challenge_submission(
        thread["id"], challenge["promptId"], db_path=db_path
    )
    response_id = submission["responseId"]
    assert response_id

    # The other writer got there first, with its own text.
    review_session_service.record_feedback(
        response_id,
        db_path=db_path,
        session_id=submission["reviewSessionId"],
        body="另一个写者已经记录的点评",
        source_type="model_inference",
        verdict=None,
        model_ref="model-ref-other",
        dedupe_key=f"study-thread-feedback-{response_id}",
    )

    # This request read its snapshot before that commit, so its pre-check is
    # empty - exactly the window the pre-check cannot close on its own.
    real_snapshot = study_thread_service.get_challenge_submission

    def stale_snapshot(thread_id: str, prompt_id: str, *, db_path):
        snapshot = real_snapshot(thread_id, prompt_id, db_path=db_path)
        snapshot["feedbacks"] = []
        return snapshot

    monkeypatch.setattr(
        "app.services.study_thread_challenge_feedback.get_challenge_submission",
        stale_snapshot,
    )
    monkeypatch.setattr(
        "app.services.study_thread_coaching.comment_on_response",
        lambda **kwargs: ("这次请求自己生成的点评", "model-ref-mine"),
    )

    url = f"/api/study-threads/{thread['id']}/challenges/{challenge['promptId']}/feedback"
    with closing(TestClient(app, raise_server_exceptions=False)) as client:
        response = client.post(url)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_a_sequential_feedback_retry_still_replays_the_recorded_one(
    app: FastAPI, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The conflict above is for concurrent duplicates only, not for every retry."""
    thread, challenge = _answered_thread(db_path)
    calls: list[int] = []

    def comment(
        *, prompt_body: str, answer_text: str, hint_used: bool, conversation_id=None
    ):
        calls.append(1)
        return "因果链表述已改善，下次补数据来源。", "model-ref-1"

    monkeypatch.setattr(
        "app.services.study_thread_coaching.comment_on_response", comment
    )

    url = f"/api/study-threads/{thread['id']}/challenges/{challenge['promptId']}/feedback"
    with closing(TestClient(app)) as client:
        first = client.post(url)
        second = client.post(url)

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "applied"
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "already_applied"
    assert second.json()["feedback"]["id"] == first.json()["feedback"]["id"]
    assert len(calls) == 1
