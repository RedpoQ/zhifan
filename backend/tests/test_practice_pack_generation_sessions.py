"""#1229: resumable practice-pack generation sessions.

Every guarantee here is about the row, never about a pane-local phase: a reload, a
second window and a backend restart are the failures the ticket names, and none of
them can see one React tree's state.

Covered acceptance criteria:

* two identical requests cost one model call, and a refresh joins the attempt
  instead of starting a second one;
* a rule violation still goes through the pack pipeline's own feedback retry, so
  the session route adds no second model path;
* a failure, a cancel and a restart write no Question, Attempt, weakness or FSRS
  card, and the previous pack stays readable;
* a cancel and a publish are exclusive inside one transaction, so a pack can never
  land beside a ``cancelled`` row;
* a completed session names the pack it published and a replay under the same key
  costs no model call;
* a no-model backend answers ``MODEL_NOT_CONFIGURED`` with the owner's reason.
"""

from __future__ import annotations

import json
import time
from contextlib import closing
from pathlib import Path

import pytest

from app.services import (
    model_access,
    practice_pack_session_service as sessions,
    study_thread_service,
)
from app.storage import database, practice_pack_session_repository as repository

THREAD_KEY = "thread-pack-session"

RAW_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "图 3 中两个变量同时变化。",
            "options": [
                {
                    "key": "true",
                    "label": "正确",
                    "isCorrect": False,
                    "explanation": "两个变量是先后关系。",
                },
                {
                    "key": "false",
                    "label": "错误",
                    "isCorrect": True,
                    "explanation": "图中两者确实不是同时变化。",
                },
            ],
            "noteTakeaway": "两个变量是先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "图 3 展示的因果方向是？",
            "options": [
                {
                    "key": "A",
                    "label": "甲导致乙",
                    "isCorrect": True,
                    "explanation": "箭头从甲指向乙。",
                },
                {
                    "key": "B",
                    "label": "乙导致甲",
                    "isCorrect": False,
                    "explanation": "箭头方向相反。",
                },
            ],
            "noteTakeaway": "因果方向是甲到乙。",
        },
    ],
}

#: A reply that breaks the pack's own composition rule: choice stems must not
#: carry "请选择" wording, because the options are folded away in delivery.
NON_COMPLIANT_PACK = {
    "hint": "先回想图 3 的因果链。",
    "items": [
        {
            "kind": "true_false",
            "prompt": "请选择图 3 中的因果关系。",
            "options": [
                {"key": "true", "label": "正确", "isCorrect": True,
                 "explanation": "是。"},
                {"key": "false", "label": "错误", "isCorrect": False,
                 "explanation": "否。"},
            ],
            "noteTakeaway": "有先后关系。",
        },
        {
            "kind": "single_choice",
            "prompt": "请选择图 3 展示的方向。",
            "options": [
                {"key": "A", "label": "甲导致乙", "isCorrect": True,
                 "explanation": "箭头同向。"},
                {"key": "B", "label": "乙导致甲", "isCorrect": False,
                 "explanation": "箭头反向。"},
            ],
            "noteTakeaway": "甲到乙。",
        },
    ],
}


class FakeModel:
    """Scripted model with an optional per-call latency the test can hold open."""

    def __init__(self, responses: list[object], latency: float = 0.0) -> None:
        self.responses = list(responses)
        self.latency = latency
        self.calls: list[str] = []

    def answer_with_context(self, *, question: str, **_kwargs: object) -> str:
        self.calls.append(question)
        if self.latency:
            time.sleep(self.latency)
        response = self.responses.pop(0) if self.responses else self.responses[-1]
        if isinstance(response, BaseException):
            raise response
        return json.dumps(response, ensure_ascii=False)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1','实验报告','report.md','/tmp/report.md',1,'ready',"
            "'t','t','rev-1')"
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-1','doc-1','图 3','摘要','[]','[]',"
            '\'[{"chunkId":"chunk-1"}]\',\'rev-1\',\'active\',\'t\',\'t\')'
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at)"
            " VALUES ('chunk-1','doc-1',1,1,'图 3','图 3 展示因果链',10,'t')"
        )
    return path


def _thread(db_path: Path) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果链",
        idempotency_key=THREAD_KEY,
        source={
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkId": "chunk-1",
        },
    )
    return created["bundle"]["thread"]


def _stub_model(monkeypatch: pytest.MonkeyPatch, responses: list[object],
                *, latency: float = 0.0) -> FakeModel:
    model = FakeModel(responses, latency=latency)
    monkeypatch.setattr(
        "app.services.study_thread_coaching.client_for_attempt",
        lambda **_kwargs: (model, "fake"),
    )
    return model


def _rows(db_path: Path) -> list[dict]:
    with database.readonly_connection(db_path) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM practice_pack_generation_sessions"
                " ORDER BY created_at, id"
            ).fetchall()
        ]


def _counts(db_path: Path) -> dict[str, int]:
    tables = ("questions", "answer_attempts", "weakness_items", "fsrs_cards")
    with database.readonly_connection(db_path) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }


def _wait_settled(thread_id: str, db_path: Path, *, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        latest = sessions.read_latest(thread_id, db_path=db_path)
        if latest is not None and latest["state"] != "running":
            return latest
        time.sleep(0.01)
    raise AssertionError("session did not settle before the deadline")


def _wait_calls(model: FakeModel, count: int, *, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(model.calls) >= count:
            return
        time.sleep(0.01)
    raise AssertionError(f"expected {count} model call(s), saw {len(model.calls)}")


def _drain(*, timeout: float = 30.0) -> None:
    """Block until every attempt this process started has released its slot."""
    deadline = time.monotonic() + timeout
    while sessions.in_flight_count() and time.monotonic() < deadline:
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def _clean_in_flight() -> None:
    _drain()
    yield
    _drain()


def test_start_answers_running_before_the_model_answers(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    model = _stub_model(monkeypatch, [RAW_PACK], latency=0.3)

    started = sessions.start_async(thread_id=thread["id"], db_path=db_path)

    assert started["state"] == "running"
    assert started["sessionId"]
    assert started["packId"] is None
    assert model.calls == [], "the start answer must not wait for the model"

    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "completed"
    assert settled["packId"]
    assert len(model.calls) == 1


def test_two_identical_requests_cost_one_model_call(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    model = _stub_model(monkeypatch, [RAW_PACK], latency=0.3)

    first = sessions.start_async(thread_id=thread["id"], db_path=db_path)
    second = sessions.start_async(thread_id=thread["id"], db_path=db_path)

    assert first["sessionId"] == second["sessionId"]
    assert second["state"] == "running"

    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "completed"
    _wait_calls(model, 1)
    assert len(model.calls) == 1
    assert [row["state"] for row in _rows(db_path)] == ["completed"]


def test_a_reload_reads_the_running_session_without_starting_one(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    model = _stub_model(monkeypatch, [RAW_PACK], latency=0.3)
    started = sessions.start_async(thread_id=thread["id"], db_path=db_path)

    resumed = sessions.read_latest(thread["id"], db_path=db_path)

    assert resumed is not None
    assert resumed["sessionId"] == started["sessionId"]
    assert resumed["state"] == "running"
    assert model.calls == [], "a read must never start a generation"
    _wait_settled(thread["id"], db_path)


def test_a_rule_violation_still_uses_the_pipeline_retry(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    model = _stub_model(monkeypatch, [NON_COMPLIANT_PACK, RAW_PACK])

    result = sessions.start(thread_id=thread["id"], db_path=db_path)

    assert result["status"] == "applied"
    assert len(model.calls) == 2, "the rule feedback retry is the pipeline's own"
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "completed"


def test_a_twice_broken_reply_fails_with_the_rule_reason_and_writes_nothing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    before = _counts(db_path)
    model = _stub_model(monkeypatch, [NON_COMPLIANT_PACK, NON_COMPLIANT_PACK])

    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError) as raised:
        sessions.start(thread_id=thread["id"], db_path=db_path)

    assert raised.value.details.get("reason") == "pack_rule_violation"
    assert len(model.calls) == 2
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "failed"
    assert settled["errorCode"] == "MODEL_GENERATION_FAILED"
    assert _counts(db_path) == before, "a failed generation writes no learning fact"


def test_a_model_failure_keeps_the_previous_pack_readable(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    first = study_thread_service.generate_structured_practice_pack(
        thread["id"], db_path=db_path
    )
    before = _counts(db_path)
    _stub_model(monkeypatch, [RuntimeError("provider down")])

    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError):
        sessions.start(
            thread_id=thread["id"],
            regenerate=True,
            idempotency_key="regen-1",
            db_path=db_path,
        )

    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "failed"
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["status"] == "ready"
    assert read["pack"]["packId"] == first["pack"]["packId"]
    assert _counts(db_path) == before


def test_cancel_writes_nothing_and_settles_the_session(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    before = _counts(db_path)
    _stub_model(monkeypatch, [RAW_PACK], latency=0.4)
    started = sessions.start_async(thread_id=thread["id"], db_path=db_path)

    cancelled = sessions.cancel(session_id=started["sessionId"], db_path=db_path)

    assert cancelled["state"] == "cancelled"
    assert cancelled["errorCode"] == "RUN_CANCELLED"
    assert _counts(db_path) == before
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "cancelled"


def test_a_cancel_that_lands_after_the_publish_changes_nothing(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    result = sessions.start(thread_id=thread["id"], db_path=db_path)
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "completed"

    cancelled = sessions.cancel(session_id=settled["sessionId"], db_path=db_path)

    assert cancelled["state"] == "completed", "a committed pack is not retracted"
    assert cancelled["packId"] == result["pack"]["packId"]
    read = study_thread_service.get_practice_pack(thread["id"], db_path=db_path)
    assert read["pack"]["packId"] == result["pack"]["packId"]


def test_a_cancel_and_a_publish_are_exclusive_in_one_transaction(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settle hook loses when a cancel already landed: the pack is refused."""
    thread = _thread(db_path)
    before = _counts(db_path)
    _stub_model(monkeypatch, [RAW_PACK], latency=0.4)
    started = sessions.start_async(thread_id=thread["id"], db_path=db_path)
    sessions.cancel(session_id=started["sessionId"], db_path=db_path)

    _wait_settled(thread["id"], db_path)

    assert _counts(db_path) == before, "no Question may be written for a cancelled run"
    with database.readonly_connection(db_path) as conn:
        receipts = conn.execute(
            "SELECT COUNT(*) FROM study_thread_receipts"
            " WHERE thread_id = ? AND command = 'generate_structured_practice_pack';",
            (thread["id"],),
        ).fetchone()[0]
    assert receipts == 0, "no pack receipt may land beside a cancelled row"


def test_a_restart_interrupts_an_unfinished_session_without_charging_again(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    before = _counts(db_path)
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        claimed = sessions.claim(
            thread_id=thread["id"],
            regenerate=False,
            focus_hint=None,
            db_path=db_path,
            conn=conn,
        )
    assert claimed.owned and claimed.session is not None

    ids = sessions.interrupt_unfinished_after_restart(db_path=db_path)

    assert ids == [claimed.session["id"]]
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "interrupted"
    assert settled["errorCode"] == "RUN_INTERRUPTED"
    assert _counts(db_path) == before
    model = _stub_model(monkeypatch, [RAW_PACK])
    assert sessions.interrupt_unfinished_after_restart(db_path=db_path) == []
    assert model.calls == [], "a restart must not re-run the generation"


def test_the_next_request_after_an_interrupt_runs_once(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        sessions.claim(
            thread_id=thread["id"],
            regenerate=False,
            focus_hint=None,
            db_path=db_path,
            conn=conn,
        )
    sessions.interrupt_unfinished_after_restart(db_path=db_path)
    model = _stub_model(monkeypatch, [RAW_PACK])

    result = sessions.start(thread_id=thread["id"], db_path=db_path)

    assert result["status"] == "applied"
    assert len(model.calls) == 1
    states = [row["state"] for row in _rows(db_path)]
    assert states == ["interrupted", "completed"]


def test_a_new_key_after_an_explicit_failure_runs_again(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RuntimeError("provider down")])
    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError):
        sessions.start(
            thread_id=thread["id"],
            regenerate=True,
            idempotency_key="regen-a",
            db_path=db_path,
        )
    model = _stub_model(monkeypatch, [RAW_PACK])

    result = sessions.start(
        thread_id=thread["id"],
        regenerate=True,
        idempotency_key="regen-b",
        db_path=db_path,
    )

    assert result["status"] == "applied"
    assert len(model.calls) == 1
    states = [row["state"] for row in _rows(db_path)]
    assert states == ["failed", "completed"]


def test_replaying_a_completed_key_costs_no_model_call(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    first = sessions.start(
        thread_id=thread["id"],
        regenerate=True,
        idempotency_key="regen-replay",
        db_path=db_path,
    )
    model = _stub_model(monkeypatch, [RAW_PACK])

    replayed = sessions.start(
        thread_id=thread["id"],
        regenerate=True,
        idempotency_key="regen-replay",
        db_path=db_path,
    )

    assert replayed["pack"]["packId"] == first["pack"]["packId"]
    assert model.calls == []
    states = [row["state"] for row in _rows(db_path)]
    assert states == ["completed"]


def test_the_same_key_with_another_hint_conflicts(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    sessions.start(
        thread_id=thread["id"],
        regenerate=True,
        focus_hint="先看箭头",
        idempotency_key="regen-conflict",
        db_path=db_path,
    )

    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError) as raised:
        sessions.start(
            thread_id=thread["id"],
            regenerate=True,
            focus_hint="换个方向",
            idempotency_key="regen-conflict",
            db_path=db_path,
        )

    assert raised.value.code == "IDEMPOTENCY_CONFLICT"


def test_a_no_model_backend_answers_the_owner_reason(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    before = _counts(db_path)

    def unavailable(**_kwargs):
        raise model_access.ModelUnavailable(
            "no_credential", "还没有可用的模型。"
        )

    monkeypatch.setattr(
        "app.services.study_thread_coaching.client_for_attempt", unavailable
    )

    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError) as raised:
        sessions.start(thread_id=thread["id"], db_path=db_path)

    assert raised.value.code == "MODEL_NOT_CONFIGURED"
    assert raised.value.status == 503
    assert raised.value.details.get("reason") == "no_credential"
    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "failed"
    assert settled["errorCode"] == "MODEL_NOT_CONFIGURED"
    assert settled["errorReason"] == "no_credential"
    assert _counts(db_path) == before


def test_an_unknown_session_is_the_frozen_not_found(db_path: Path) -> None:
    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError) as raised:
        sessions.read_session("pps_missing", db_path=db_path)

    assert raised.value.code == "RESOURCE_NOT_FOUND"


def test_a_session_belongs_to_exactly_one_thread(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK], latency=0.02)
    started = sessions.start_async(thread_id=thread["id"], db_path=db_path)
    _wait_settled(thread["id"], db_path)

    from app.services.study_thread_common import StudyThreadError

    with pytest.raises(StudyThreadError) as raised:
        sessions.read_session(
            started["sessionId"], thread_id="another-thread", db_path=db_path
        )

    assert raised.value.code == "RESOURCE_NOT_FOUND"


def test_the_session_routes_are_wired_into_the_api(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.study_threads import router

    monkeypatch.setattr(
        database, "get_default_database_path", lambda: db_path
    )
    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK], latency=0.3)

    started = api.post(
        f"/api/study-threads/{thread['id']}/practice-pack/sessions", json={}
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["state"] == "running"

    read = api.get(f"/api/study-threads/{thread['id']}/practice-pack/sessions")
    assert read.status_code == 200, read.text
    assert read.json()["sessionId"] == body["sessionId"]

    settled = _wait_settled(thread["id"], db_path)
    assert settled["state"] == "completed"


def test_the_idle_projection_says_no_attempt_exists(
    db_path: Path,
) -> None:
    thread = _thread(db_path)

    assert sessions.read_latest(thread["id"], db_path=db_path) is None


def test_a_running_row_holds_its_slot_only_while_it_runs(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK], latency=0.2)
    sessions.start_async(thread_id=thread["id"], db_path=db_path)
    assert sessions.in_flight_count() >= 1
    _wait_settled(thread["id"], db_path)
    _drain()
    assert sessions.in_flight_count() == 0


def test_the_pack_row_names_what_it_published(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    result = sessions.start(thread_id=thread["id"], db_path=db_path)
    settled = _wait_settled(thread["id"], db_path)

    assert settled["packId"] == result["pack"]["packId"]
    with closing(database.get_connection(db_path)) as conn:
        row = repository.get_session(conn, settled["sessionId"])
    assert row is not None
    assert row["state"] == "completed"
    assert row["thread_id"] == thread["id"]


def test_an_answer_from_the_cache_still_settles_the_attempt(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hit publishes nothing, so nothing would settle the row but this.

    The second request for the same content is free - there is an active pack - and
    that is the point of content addressing. But the attempt that established it
    did finish, and a ``running`` row left behind tells the next reload that a
    generation is in flight and keeps the thread's key held against it.
    """
    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])
    first = sessions.start(thread_id=thread["id"], db_path=db_path)

    cached = sessions.start(thread_id=thread["id"], db_path=db_path)

    assert cached["pack"]["packId"] == first["pack"]["packId"]
    states = [row["state"] for row in _rows(db_path)]
    assert states == ["completed", "completed"]


def test_a_thread_that_cannot_start_releases_its_slot_and_settles(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start that never reached the thread must not hold the pool forever.

    ``start_async`` answers with a running row as soon as the worker exists. If the
    worker cannot be created, nobody is left to release the slot or settle that row -
    the process would leak one of its four provider slots per failure and keep
    answering "in flight" for an attempt that never runs.
    """
    import threading

    thread = _thread(db_path)
    _stub_model(monkeypatch, [RAW_PACK])

    class _RefusesToStart:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def start(self) -> None:
            raise RuntimeError("cannot start new thread")

    monkeypatch.setattr(threading, "Thread", _RefusesToStart)
    before = sessions.in_flight_count()

    with pytest.raises(RuntimeError):
        sessions.start_async(thread_id=thread["id"], db_path=db_path)

    assert sessions.in_flight_count() == before
    assert [row["state"] for row in _rows(db_path)] == ["failed"]
