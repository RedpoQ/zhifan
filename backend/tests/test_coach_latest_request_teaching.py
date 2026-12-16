"""#830: the current request controls the teaching decision and model input.

L1 checks the pure decision contract for a quoted earlier refusal, double
negation, an explicit pause and an unrelated goal/current task. L2 drives the
real conversation entry against a real SQLite schema and reads the bytes the
runtime would receive; it also checks that a refusal leaves learning facts
untouched. Real model quality remains B02 and is not claimed here.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import goal_intent_service, study_thread_service
from app.services.agent import prompt, wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.prompt import (
    SECTION_TEACHING_DECISION,
    build_system_prompt,
    render_prompt,
)
from app.services.agent.runtime_adapter import FinishReason, RuntimeOutcome
from app.services.agent.teaching_decision import (
    GoalFact,
    ImmediateIntent,
    Intervention,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)
from app.services.agent.teaching_decision_signals import detect_learner_control
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database, init_database
from tests.agent_support import default_profile, make_services

GOAL_ID = "goal-830-english"
THREAD_ID = "thread-830-dns"
GOAL_NAME = "准备英语考试"
DEADLINE = "2026-12-31"
THREAD_TASK = "DNS 怎么工作"


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _situation(message: str) -> TeachingSituation:
    return TeachingSituation(
        learner_message=message,
        goals=(GoalFact(GOAL_NAME, DEADLINE),),
        thread_task=THREAD_TASK,
        material_topic="DNS 入门",
    )


@pytest.mark.parametrize(
    "message",
    [
        "刚才说不做题，现在考我一道",
        "之前我说过不练了，现在测我一道",
        "刚才那句“不做题”不算，现在出题考我",
        "我不是不想做题，考我一道",
        "不是不做题，来一道",
        "并不是不要出题，现在考我一道",
        "别不考我",
        "不拒绝做题，来一道",
        "不可能不做题",
        "先暂停一下，现在考我一道",
    ],
)
def test_quoted_past_and_double_negation_do_not_override_latest_request(
    message: str,
) -> None:
    control = detect_learner_control(message)
    assert control.intent is ImmediateIntent.DEFAULT
    assert control.matched == ()
    assert control.practice_allowed is True
    assert control.read_only is False

    decision = decide_teaching(_situation(message))
    assert decision.control.practice_allowed is True
    assert intervention_allows_practice(decision)
    rendered = render_teaching_decision(decision)
    assert "本轮只读" not in rendered
    assert "学习者明确不做题" not in rendered
    assert "不布置练习" not in rendered
    assert "不考查" not in rendered
    assert THREAD_TASK not in decision.direction.next_step
    assert "与目标的关联未确认" in rendered


def intervention_allows_practice(decision) -> bool:
    return (
        Intervention.INDEPENDENT_ATTEMPT in decision.intervention.allowed
        and Intervention.HINT in decision.intervention.allowed
    )


@pytest.mark.parametrize(
    "message",
    [
        "先暂停一下",
        "不能不暂停",
        "暂停，别出题了",
        "我不做题，只讲讲",
        "只要建议，别出题",
    ],
)
def test_explicit_pause_or_refusal_stays_an_explicit_control(message: str) -> None:
    control = detect_learner_control(message)
    assert control.practice_allowed is False
    assert control.read_only is True
    decision = decide_teaching(_situation(message))
    rendered = render_teaching_decision(decision)
    assert "不布置练习" in rendered
    if control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    }:
        assert decision.intervention.allowed == (Intervention.NO_INTERVENTION,)
    assert Intervention.INDEPENDENT_ATTEMPT not in decision.intervention.allowed
    assert "先做一步可验证的练习" not in decision.direction.next_step
    assert "先推进一步" not in decision.direction.next_step


def test_new_phrasing_keeps_the_same_final_decision_and_original_words() -> None:
    original = "刚才说不做题，现在考我一道"
    paraphrase = "之前我说过不练了，现在测我一道"
    context = _learning_context()
    first = decide_from_learning_context(context, learner_message=original)
    second = decide_from_learning_context(context, learner_message=paraphrase)
    assert first.control == second.control
    assert first.intervention == second.intervention
    assert first.direction == second.direction
    for message, decision in ((original, first), (paraphrase, second)):
        rendered = render_prompt(user_input=message, learning_context=context)
        assert rendered.count(message) == 1
        assert render_teaching_decision(decision) in rendered
        assert "本轮只读" not in rendered
        assert "学习者明确不做题" not in rendered


def test_unrelated_saved_goal_does_not_falsely_associate_with_current_task() -> None:
    decision = decide_teaching(_situation("讲讲这个材料"))
    assert THREAD_TASK not in decision.direction.next_step
    assert any("与目标的关联未确认" in item for item in decision.direction.basis)
    assert any("不假定二者互相服务" in item for item in decision.direction.uncertainty)
    rendered = render_teaching_decision(decision)
    false_link = (
        f"围绕目标《{GOAL_NAME}》先推进一步（截止 {DEADLINE}）：{THREAD_TASK}"
    )
    assert false_link not in rendered
    assert "局部任务：DNS 怎么工作；材料：DNS 入门" in rendered


def _learning_context() -> dict[str, object]:
    return {
        "goal": {"name": GOAL_NAME, "deadline": DEADLINE},
        "material": {
            "unitTitle": "DNS 入门",
            "excerpt": "域名通过 DNS 解析为 IP。",
            "segmentCount": 3,
            "nextSegment": 2,
        },
        "thread": {
            "title": "部署网站",
            "problemStatement": THREAD_TASK,
        },
        "learningState": {"observed": {"recentAttempts": {"items": []}}},
    }


def _seed_real_db(tmp_path: Path) -> tuple[Path, str]:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    source_path = tmp_path / "dns.md"
    source_path.write_text(
        "# DNS 入门\n\n域名通过 DNS 解析为 IP，部署网站时需要先确认解析结果。\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "doc-data"
    ingested = ingest_parsed_document(
        parse_markdown(source_path),
        source_path,
        db_path=db_path,
        data_dir=data_dir,
    )
    units = generate_learning_units_for_document(
        ingested.documentId, db_path=db_path
    )
    save_learning_units(ingested.documentId, units, db_path=db_path)
    goal = goal_intent_service.create_goal(
        db_path=db_path,
        goal_id=GOAL_ID,
        name=GOAL_NAME,
        goal_kind="open_learning",
        deadline=DEADLINE,
    )
    assert goal["id"] == GOAL_ID
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement=THREAD_TASK,
        idempotency_key="thread-830-create",
        thread_id=THREAD_ID,
        title="部署网站 DNS",
        source={
            "documentId": ingested.documentId,
            "learningUnitId": units[0].id,
        },
    )["bundle"]["thread"]
    assert thread["id"] == THREAD_ID
    return db_path, str(thread["conversationId"])


def _client_for(
    db_path: Path, runtime: FakeRuntime, thread_conversation_id: str
) -> TestClient:
    services, _store, _clock = make_services(
        runtime=runtime,
        db_path=db_path,
        profile=default_profile(),
    )
    services.conversations.create(
        title="thread-830", conversation_id=thread_conversation_id
    )
    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


def _preview(client: TestClient) -> dict[str, object]:
    response = client.get(
        "/api/agent/learning-context",
        params={"goalId": GOAL_ID, "studyThreadId": THREAD_ID},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["goal"]["name"] == GOAL_NAME
    assert body["thread"]["problemStatement"] == THREAD_TASK
    return body["stamp"]


def _decision_block(model_input: str) -> str:
    return model_input.split(SECTION_TEACHING_DECISION, 1)[1].split("\n\n【", 2)[0]


def _learning_counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "weakness_items",
        "questions",
        "learning_activities",
        "learning_observations",
        "review_sessions",
        "review_session_responses",
        "review_schedules",
        "fsrs_cards",
        "fsrs_review_history",
        "artifacts",
        "notes",
        "study_thread_receipts",
    )
    with database.get_connection(db_path) as conn:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
            if table in existing
        }


def test_real_conversation_entry_sends_latest_request_and_real_facts(
    tmp_path: Path,
) -> None:
    db_path, conversation_id = _seed_real_db(tmp_path)
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的"
        )
    )
    client = _client_for(db_path, runtime, conversation_id)
    stamp = _preview(client)
    message = "刚才说不做题，现在考我一道"
    response = client.post(
        "/api/agent/runs",
        json={
            "input": message,
            "context": {
                "goalId": GOAL_ID,
                "studyThreadId": THREAD_ID,
                **stamp,
            },
        },
    )
    assert response.status_code == 202, response.text
    sent = runtime.start_requests[-1]
    model_input = prompt.build_prompt(sent)
    decision_block = _decision_block(model_input)

    assert model_input.count(message) == 1
    assert "本轮干预：未预设" in decision_block
    assert "由模型按本轮请求与已知事实选择" in decision_block
    assert "本轮只读" not in decision_block
    assert "学习者明确不做题" not in decision_block
    assert "不布置练习" not in decision_block
    assert "不考查" not in decision_block
    assert "前置知识未确认" not in decision_block
    assert "个性化类比" not in decision_block
    assert GOAL_NAME in model_input
    assert THREAD_TASK in model_input
    false_link = (
        f"围绕目标《{GOAL_NAME}》先推进一步（截止 {DEADLINE}）：{THREAD_TASK}"
    )
    assert false_link not in model_input
    assert "与目标的关联未确认" in decision_block
    assert sent.context["teaching"]["route"]["selected"] == "retrieval-practice"


def test_real_conversation_refusal_respects_pause_and_writes_no_learning_facts(
    tmp_path: Path,
) -> None:
    db_path, conversation_id = _seed_real_db(tmp_path)
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的"
        )
    )
    client = _client_for(db_path, runtime, conversation_id)
    stamp = _preview(client)
    before = _learning_counts(db_path)
    response = client.post(
        "/api/agent/runs",
        json={
            "input": "先暂停一下",
            "context": {
                "goalId": GOAL_ID,
                "studyThreadId": THREAD_ID,
                **stamp,
            },
        },
    )
    assert response.status_code == 202, response.text
    sent = runtime.start_requests[-1]
    model_input = prompt.build_prompt(sent)
    decision_block = _decision_block(model_input)
    assert "本轮暂停、结束或拒绝指导" in decision_block
    assert "本轮只读" in decision_block
    assert "可选干预：暂不介入" in decision_block
    assert "独立尝试" not in decision_block
    assert _learning_counts(db_path) == before


def test_two_turn_refusal_then_quiz_request_keeps_history_and_new_decision(
    tmp_path: Path,
) -> None:
    db_path, conversation_id = _seed_real_db(tmp_path)
    first_runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的，只讲概念。"
        )
    )
    services, _store, _clock = make_services(
        runtime=first_runtime,
        db_path=db_path,
        profile=default_profile(),
    )
    services.conversations.create(
        title="thread-830-two-turn", conversation_id=conversation_id
    )
    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    client = TestClient(app)
    stamp = _preview(client)
    first = client.post(
        "/api/agent/runs",
        json={
            "input": "我不做题，先讲讲概念",
            "context": {
                "goalId": GOAL_ID,
                "studyThreadId": THREAD_ID,
                **stamp,
            },
        },
    )
    assert first.status_code == 202, first.text
    first_prompt = prompt.build_prompt(first_runtime.start_requests[-1])
    assert "本轮只读" in _decision_block(first_prompt)

    second_runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="好的，来一道。"
        )
    )
    services.runtimes.register(second_runtime)
    second = client.post(
        "/api/agent/runs",
        json={
            "input": "现在考我一道",
            "context": {
                "goalId": GOAL_ID,
                "studyThreadId": THREAD_ID,
                **stamp,
            },
        },
    )
    assert second.status_code == 202, second.text
    second_prompt = prompt.build_prompt(second_runtime.start_requests[-1])
    second_decision = _decision_block(second_prompt)
    assert "我不做题，先讲讲概念" in second_prompt
    assert second_prompt.count("现在考我一道") == 1
    assert "本轮干预：未预设" in second_decision
    assert "本轮只读" not in second_decision
    assert "学习者明确不做题" not in second_decision
    assert f"围绕目标《{GOAL_NAME}》先推进一步（截止 {DEADLINE}）：{THREAD_TASK}" not in second_prompt
    assert "用户改口、撤回或引述此前要求时" in build_system_prompt()
