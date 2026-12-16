"""D1: a coach suggestion returns to practice, then changes the next reading.

The complete deterministic path is one thread bound to a real unit with stored
questions: a completed coach run's practice tool result becomes one adoptable
recommendation; only an explicit acceptance opens a challenge; the submitted
answer lands as one Attempt; and the next coach context carries that new
performance. Cancellation, a refused/unaccepted suggestion, retries and a
restart all leave the same facts.
"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import (
    activity_service,
    study_thread_coach_recommendation as recommendation_service,
    study_thread_service,
)
from app.services.agent import (
    coach_review,
    global_learning_state,
    learning_context,
    prompt,
)
from app.services.agent.coach_review import practice_suggestion_ref
from app.services.agent.fake_runtime import FakeRuntime, text, tool_result
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.tools import ToolNotAllowed, build_default_catalog
from app.services.agent.usage_service import ProviderProfileRegistry
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.study_thread_service import StudyThreadError
from app.storage import database, init_database
from tests.agent_support import default_profile

DOCUMENT_ID = "doc-closure"
UNIT_ID = "doc-closure-unit-001"
QUESTION_ONE = "question-closure-one"
QUESTION_TWO = "question-closure-two"
TIMESTAMP = "2026-01-01T00:00:00+00:00"
STEM_ONE = "乙导致甲还是甲导致乙？"
STEM_TWO = "换成丙和丁，方向仍然是谁先变化？"
OPTIONS = [
    {"key": "A", "text": "甲导致乙"},
    {"key": "B", "text": "乙导致甲"},
]


@pytest.fixture(autouse=True)
def _readable_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_reading(document_id: str, unit_id: str, *, db_path: object = None):
        del db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-closure",
            "documentTitle": "因果链笔记",
            "unitTitle": "因果方向",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "甲先变化，乙随后变化。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    with database.get_connection(path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                DOCUMENT_ID,
                "因果链笔记",
                "causal.md",
                "/tmp/causal.md",
                TIMESTAMP,
                TIMESTAMP,
                "rev-closure",
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]',?,?, 'active',?,?)",
            (
                UNIT_ID,
                DOCUMENT_ID,
                "因果方向",
                "先后变化",
                json.dumps([{"chunkId": "chunk-closure"}]),
                "rev-closure",
                TIMESTAMP,
                TIMESTAMP,
            ),
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?,?,1,1,?,?,10,?)",
            (
                "chunk-closure",
                DOCUMENT_ID,
                "因果方向",
                "甲先变化，乙随后变化。",
                TIMESTAMP,
            ),
        )
        for question_id, stem in (
            (QUESTION_ONE, STEM_ONE),
            (QUESTION_TWO, STEM_TWO),
        ):
            conn.execute(
                "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
                " stem, answer, explanation, options_json, correct_answers_json,"
                " source_refs_json, difficulty, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
                (
                    question_id,
                    UNIT_ID,
                    "single_choice",
                    "single_choice",
                    stem,
                    "甲导致乙",
                    "按因果箭头判断。",
                    json.dumps(OPTIONS, ensure_ascii=False),
                    json.dumps(["A"]),
                    TIMESTAMP,
                ),
            )
        conn.commit()
    return path


def _thread(db_path: Path) -> dict:
    created = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清图 3 的因果方向",
        idempotency_key="closure-thread",
        source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
    )
    return created["bundle"]["thread"]


def _services(db_path: Path):
    profiles = ProviderProfileRegistry()
    profiles.register(default_profile())
    return build_services(
        store=build_store(db_path),
        db_path=db_path,
        profiles=profiles,
        id_factory=lambda: f"run_{uuid4().hex}",
    )


def _suggestion_event(thread_id: str, question_id: str = QUESTION_ONE) -> object:
    payload = {
        "status": "suggested",
        "threadId": thread_id,
        "learningUnitId": UNIT_ID,
        "questionId": question_id,
        "stem": STEM_ONE if question_id == QUESTION_ONE else STEM_TWO,
        "interactionMode": "single_choice",
    }
    return tool_result(
        "mcp__zhifan__study_thread_suggest_practice",
        ok=True,
        result=json.dumps(
            {"tool": "study_thread.suggest_practice", "payload": payload},
            ensure_ascii=False,
        ),
    )


def _run_coach(
    services,
    db_path: Path,
    thread_id: str,
    *,
    events: tuple = (),
    reply: str = "先做这道题，再用结果决定下一步。",
):
    learning = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id
    )
    runtime = FakeRuntime(
        mode="script",
        script=(*events, text(reply)),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response=reply
        ),
    )
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=learning.thread.conversation_id,
        user_input="给我一道本单元的练习题",
        learning=learning,
        thread=learning.thread,
    )
    settled = services.runs.get_run(record.id)
    messages = recommendation_service.attach_recommendations(
        services.conversations.list_messages(learning.thread.conversation_id)
        .to_wire()["messages"],
        db_path=db_path,
    )
    return settled, runtime, messages, learning


def _recommendations(messages: list[dict]) -> list[dict]:
    return [
        item
        for message in messages
        for item in message.get("recommendations") or ()
    ]


def _count(db_path: Path, sql: str, params: tuple = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def test_the_seven_step_loop_adopts_once_and_the_next_coach_reads_the_new_attempt(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)

    first_run, first_runtime, messages, before = _run_coach(
        services, db_path, thread["id"], events=(_suggestion_event(thread["id"]),)
    )
    assert first_run.state == "completed"
    [recommendation] = _recommendations(messages)
    assert recommendation["kind"] == "practice_question"
    assert recommendation["status"] == "available"
    assert recommendation["threadId"] == thread["id"]
    assert recommendation["threadRevision"] == thread["revision"]
    assert STEM_ONE in recommendation["reason"]
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0

    accepted = recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )
    replayed = recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )
    assert accepted["status"] == "applied"
    assert replayed["status"] == "already_applied"
    assert replayed["target"] == accepted["target"]
    assert accepted["target"]["kind"] == "challenge"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT practice_question_id FROM study_thread_challenges;"
        ).fetchone()
    assert row["practice_question_id"] == QUESTION_ONE

    prompt_id = accepted["target"]["promptId"]
    submitted = study_thread_service.submit_challenge(
        thread["id"],
        prompt_id,
        db_path=db_path,
        idempotency_key="closure-answer",
        selected_option_keys=["B"],
    )
    repeated = study_thread_service.submit_challenge(
        thread["id"],
        prompt_id,
        db_path=db_path,
        idempotency_key="closure-answer",
        selected_option_keys=["B"],
    )
    assert submitted["submission"]["formalJudgement"]["result"] == "wrong"
    assert repeated["status"] == "already_applied"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1

    after_attempt = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"]
    )
    recent = after_attempt.learning_state["observed"]["recentAttempts"]
    assert recent["state"] == "records"
    assert recent["count"] == 1
    assert recent["resultCounts"]["wrong"] == 1
    [attempt] = recent["items"]
    assert attempt["questionId"] == QUESTION_ONE
    assert attempt["userAnswer"] == "乙导致甲"
    assert attempt["result"] == "wrong"
    assert "漏选" not in attempt["verdict"]["label"]
    assert after_attempt.thread.submission.state == "ready"
    assert after_attempt.thread.submission.prompt_id == prompt_id
    assert after_attempt.thread.submission.verdict == "wrong"
    assert before.thread.submission is None

    next_run, next_runtime, next_messages, _after = _run_coach(
        services,
        db_path,
        thread["id"],
        reply="你这次选项与冻结标准不一致，先把方向重新讲清，再试同一单元的下一题。",
    )
    assert next_run.state == "completed"
    next_prompt = prompt.build_prompt(next_runtime.start_requests[0])
    first_prompt = prompt.build_prompt(first_runtime.start_requests[0])
    assert '"result":"wrong"' in next_prompt
    assert STEM_ONE in next_prompt or "甲导致乙" in next_prompt
    assert '"result":"wrong"' not in first_prompt
    assert next_prompt != first_prompt
    [next_recommendation] = _recommendations(next_messages)
    assert next_recommendation["recommendationId"] == recommendation["recommendationId"]
    assert next_recommendation["status"] == "accepted"
    assert (
        study_thread_service.get_thread_bundle(thread["id"], db_path=db_path)
        .get("acceptedExplanation")
        is None
    )
    assert _count(db_path, "SELECT COUNT(*) FROM goals;") == 0


def test_restart_continues_the_same_recommendation_and_attempt_without_duplicates(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)
    _run, _runtime, messages, _learning = _run_coach(
        services, db_path, thread["id"], events=(_suggestion_event(thread["id"]),)
    )
    [recommendation] = _recommendations(messages)
    accepted = recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        accepted["target"]["promptId"],
        db_path=db_path,
        idempotency_key="restart-answer",
        selected_option_keys=["B"],
    )

    restarted = _services(db_path)
    replayed = recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )
    assert replayed["status"] == "already_applied"
    assert replayed["target"] == accepted["target"]
    statuses = recommendation_service.attach_recommendations(
        restarted.conversations.list_messages(thread["conversationId"])
        .to_wire()["messages"],
        db_path=db_path,
    )
    [restarted_recommendation] = _recommendations(statuses)
    assert restarted_recommendation["status"] == "accepted"

    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"]
    )
    assert context.learning_state["observed"]["recentAttempts"]["items"][0][
        "questionId"
    ] == QUESTION_ONE
    runtime = FakeRuntime(mode="script", script=(text("接着这次结果继续。"),))
    record = start_conversation_run(
        services=restarted,
        adapter=runtime,
        conversation_id=context.thread.conversation_id,
        user_input="接着这次结果继续",
        learning=context,
        thread=context.thread,
    )
    assert restarted.runs.get_run(record.id).state == "completed"
    assert '"result":"wrong"' in prompt.build_prompt(runtime.start_requests[0])
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1


def test_cancelled_run_and_unaccepted_suggestion_write_no_practice_fact(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)
    learning = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread["id"]
    )
    runtime = FakeRuntime(
        mode="hang", script=(_suggestion_event(thread["id"]), text("正在组织建议"))
    )
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=learning.thread.conversation_id,
        user_input="考我一道题",
        learning=learning,
        thread=learning.thread,
    )
    services.runs.cancel(record.id, reason="test-cancel")
    messages = recommendation_service.attach_recommendations(
        services.conversations.list_messages(learning.thread.conversation_id)
        .to_wire()["messages"],
        db_path=db_path,
    )
    assert _recommendations(messages) == []
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    assert (
        practice_suggestion_ref(
            events=(_suggestion_event(thread["id"]),),
            run_id="run-cancelled",
            run_state="cancelled",
            context={"learningContext": {"thread": learning.thread.to_wire()}},
        )
        is None
    )


def test_a_refused_suggestion_and_unwired_tool_never_claim_a_write(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)
    _run, _runtime, messages, before = _run_coach(
        services, db_path, thread["id"], events=(_suggestion_event(thread["id"]),)
    )
    [recommendation] = _recommendations(messages)
    assert recommendation["status"] == "available"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0
    assert before.thread.submission is None

    stale_events = (
        tool_result(
            "study_thread.suggest_practice",
            ok=True,
            result={
                "tool": "study_thread.suggest_practice",
                "payload": {
                    "status": "suggested",
                    "threadId": "another-thread",
                    "questionId": QUESTION_TWO,
                    "stem": STEM_TWO,
                },
            },
        ),
    )
    assert (
        practice_suggestion_ref(
            events=stale_events,
            run_id="run-foreign",
            run_state="completed",
            context={"learningContext": {"thread": before.thread.to_wire()}},
        )
        is None
    )

    unavailable = json.dumps(
        {
            "tool": "study_thread.suggest_practice",
            "payload": {
                "status": "unavailable",
                "threadId": thread["id"],
                "reason": "stale_thread",
            },
        }
    )
    events = (
        tool_result(
            "study_thread.suggest_practice", ok=True, result=unavailable
        ),
    )
    assert (
        practice_suggestion_ref(
            events=events,
            run_id="run-stale",
            run_state="completed",
            context={"learningContext": {"thread": before.thread.to_wire()}},
        )
        is None
    )

    catalog = build_default_catalog()
    spec = catalog.get("review.record_attempt")
    assert spec is not None and not spec.available
    assert spec.depends_on == "W6-02"
    with pytest.raises(ToolNotAllowed) as refused:
        catalog.require("review.record_attempt")
    assert "not available" in str(refused.value)
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def test_a_moved_thread_expires_the_tool_recommendation_without_writing(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)
    _run, _runtime, messages, _learning = _run_coach(
        services, db_path, thread["id"], events=(_suggestion_event(thread["id"]),)
    )
    [recommendation] = _recommendations(messages)
    study_thread_service.update_thread(
        thread["id"],
        db_path=db_path,
        idempotency_key="closure-thread-moved",
        expected_thread_revision=thread["revision"],
        title="线程已更新",
    )
    statuses = recommendation_service.attach_recommendations(
        services.conversations.list_messages(thread["conversationId"])
        .to_wire()["messages"],
        db_path=db_path,
    )
    [expired] = _recommendations(statuses)
    assert expired["status"] == "expired"
    with pytest.raises(StudyThreadError) as refused:
        recommendation_service.accept_recommendation(
            thread["id"],
            recommendation["recommendationId"],
            expected_thread_revision=recommendation["threadRevision"],
            db_path=db_path,
        )
    assert refused.value.details.get("reason") == "recommendation_expired"
    assert _count(db_path, "SELECT COUNT(*) FROM study_thread_challenges;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def test_external_user_report_stays_separate_from_an_observed_attempt(
    db_path: Path,
) -> None:
    thread = _thread(db_path)
    services = _services(db_path)
    _run, _runtime, messages, _learning = _run_coach(
        services, db_path, thread["id"], events=(_suggestion_event(thread["id"]),)
    )
    [recommendation] = _recommendations(messages)
    started = recommendation_service.accept_recommendation(
        thread["id"],
        recommendation["recommendationId"],
        expected_thread_revision=recommendation["threadRevision"],
        db_path=db_path,
    )
    study_thread_service.submit_challenge(
        thread["id"],
        started["target"]["promptId"],
        db_path=db_path,
        idempotency_key="observed-answer",
        selected_option_keys=["A"],
    )
    written = activity_service.record_external_learning(
        raw_text="在外部网站又做了两题，自评两题都对。",
        dedupe_key="closure-external",
        occurred_on="2026-01-02",
        platform="外部练习站",
        db_path=db_path,
    )
    state = global_learning_state.resolve_global_learning_state(
        db_path=db_path, as_of="2026-01-03T00:00:00+00:00"
    )
    external = state["observed"]["externalPractice"]
    assert external["count"] == 1
    assert external["items"][0]["recordId"] == written.record["id"]
    assert external["items"][0]["sourceType"] == "user_report"
    assert external["items"][0]["verification"] == "not_verified"
    recent = state["observed"]["recentAttempts"]
    assert recent["count"] == 1
    assert recent["items"][0]["result"] == "correct"
    assert state["system_judged"]["evidenceConclusion"]["state"] == "not_provided"
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM learning_activities;") == 1


def test_practice_suggestion_ref_is_pure_and_only_reads_the_authorized_thread() -> None:
    context = {
        "learningContext": {
            "thread": {"id": "thread-a", "revision": 3},
        }
    }
    event = tool_result(
        "study_thread.suggest_practice",
        ok=True,
        result=json.dumps(
            {
                "tool": "study_thread.suggest_practice",
                "payload": {
                    "status": "suggested",
                    "threadId": "thread-a",
                    "questionId": QUESTION_ONE,
                    "stem": STEM_ONE,
                },
            },
            ensure_ascii=False,
        ),
    )
    ref = practice_suggestion_ref(
        events=(event,),
        run_id="run-1",
        run_state="completed",
        context=context,
    )
    assert ref is not None
    assert ref["kind"] == coach_review.RECOMMENDATION_REF_KIND
    assert ref["recommendationKind"] == coach_review.KIND_PRACTICE_QUESTION
    assert ref["threadId"] == "thread-a"
    assert ref["threadRevision"] == 3
    assert ref["practiceQuestionId"] == QUESTION_ONE
    assert ref["reason"].endswith("？") or STEM_ONE in ref["reason"]
    assert len(ref["reason"]) <= coach_review.MAX_REASON_LENGTH
    assert ref["title"] == coach_review.PRACTICE_SUGGESTION_TITLE
    assert (
        practice_suggestion_ref(
            events=(event,),
            run_id="run-1",
            run_state="failed",
            context=context,
        )
        is None
    )
    assert (
        practice_suggestion_ref(
            events=(event,), run_id="run-1", run_state="completed", context={}
        )
        is None
    )
