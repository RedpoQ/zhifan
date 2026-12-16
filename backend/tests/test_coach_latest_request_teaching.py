"""#830: the current request reaches the model without a conflicting policy.

L1 checks the rendered prompt for a quoted/retracted request, double negation,
an explicit pause and an unrelated goal/current task. L2 drives the real
conversation entry against a real SQLite schema and reads the bytes the runtime
would receive; it also checks that a refusal leaves learning facts untouched.
Real model quality remains B02 and is not claimed here.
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

#: Lines that would force a teaching decision contrary to the learner's current
#: words. The current turn is always handed over in full for the model to read.
FORCED_CONFLICTING_LINES = (
    "学习者明确不做题",
    "学习者当轮明确不做题",
    "不布置练习",
    "不考查",
    "本轮暂停、结束或拒绝指导",
    "暂停期间不推断",
    "可选干预：暂不介入",
)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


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


def _false_link() -> str:
    return (
        f"围绕目标《{GOAL_NAME}》先推进一步（截止 {DEADLINE}）：{THREAD_TASK}"
    )


def _decision_block(text: str) -> str:
    return text.split(SECTION_TEACHING_DECISION, 1)[1].split("\n\n【", 2)[0]


def _assert_no_conflicting_forced_policy(block: str) -> None:
    for forbidden in FORCED_CONFLICTING_LINES:
        assert forbidden not in block, forbidden
    assert _false_link() not in block


@pytest.mark.parametrize(
    "message",
    [
        "刚才说不做题，现在考我一道",
        "之前我说过不练了，现在测我一道",
        "不是不做题，来一道",
        "我不能不暂停",
        "先暂停一下",
    ],
)
def test_l1_current_turn_is_kept_whole_without_conflicting_policy(
    message: str,
) -> None:
    rendered = render_prompt(
        user_input=message, learning_context=_learning_context()
    )
    assert rendered.count(message) == 1
    block = _decision_block(rendered)
    assert "以【本次问题】中的最新要求为准" in block
    assert "由模型根据当前原话判断" in block or "未预设" in block
    _assert_no_conflicting_forced_policy(block)


def test_l1_explicit_pause_keeps_the_read_only_permission_guard() -> None:
    block = _decision_block(
        render_prompt(
            user_input="先暂停一下", learning_context=_learning_context()
        )
    )
    assert "本轮只读" in block
    assert "本轮不写入学习记录" in block
    _assert_no_conflicting_forced_policy(block)


def test_l1_unrelated_goal_is_not_joined_to_the_current_thread_task() -> None:
    block = _decision_block(
        render_prompt(
            user_input="讲讲这个材料", learning_context=_learning_context()
        )
    )
    assert "与目标的关联未确认" in block
    assert "不假定二者互相服务" in block
    assert THREAD_TASK not in block.split("全局方向", 1)[1].split("依据：", 1)[0]
    _assert_no_conflicting_forced_policy(block)


def _seed_real_db(tmp_path: Path) -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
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


def test_l2_latest_request_reaches_model_input_without_conflicting_policy(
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
    assert GOAL_NAME in model_input
    assert THREAD_TASK in model_input
    _assert_no_conflicting_forced_policy(decision_block)
    assert "由模型根据当前原话判断" in decision_block or "未预设" in decision_block
    assert sent.context["teaching"]["route"]["selected"] == "retrieval-practice"
    system = build_system_prompt()
    assert "用户改口、撤回或引述此前要求时" in system
    assert "用户要求暂停或结束指导时" in system


def test_l2_paraphrase_keeps_original_words_and_final_guidance(
    tmp_path: Path,
) -> None:
    blocks: list[str] = []
    for index, message in enumerate(
        ("刚才说不做题，现在考我一道", "刚才说别考我，现在考我一道")
    ):
        root = tmp_path / str(index)
        root.mkdir()
        db_path, conversation_id = _seed_real_db(root)
        runtime = FakeRuntime(
            outcome=RuntimeOutcome(
                finish_reason=FinishReason.COMPLETED, final_response="好的"
            )
        )
        client = _client_for(db_path, runtime, conversation_id)
        stamp = _preview(client)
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
        model_input = prompt.build_prompt(runtime.start_requests[-1])
        assert model_input.count(message) == 1
        block = _decision_block(model_input)
        _assert_no_conflicting_forced_policy(block)
        blocks.append(block)
    assert blocks[0] == blocks[1]


def test_l2_explicit_pause_respects_permission_guard_and_writes_no_facts(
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
    model_input = prompt.build_prompt(runtime.start_requests[-1])
    decision_block = _decision_block(model_input)
    assert "本轮只读" in decision_block
    assert "本轮不写入学习记录" in decision_block
    _assert_no_conflicting_forced_policy(decision_block)
    assert _learning_counts(db_path) == before


def test_l2_two_turn_refusal_then_quiz_request_keeps_history_and_new_request(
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
    _assert_no_conflicting_forced_policy(second_decision)
    assert second_runtime.start_requests[-1].context["teaching"]["route"]["selected"] == "retrieval-practice"


def test_l2_unrelated_goal_facts_stay_unknown_without_false_link(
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
    message = "讲讲这个材料"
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
    model_input = prompt.build_prompt(runtime.start_requests[-1])
    assert model_input.count(message) == 1
    decision_block = _decision_block(model_input)
    assert GOAL_NAME in model_input
    assert THREAD_TASK in model_input
    assert "与目标的关联未确认" in decision_block
    assert "不假定二者互相服务" in decision_block
    assert "前置知识未确认" not in decision_block
    assert "个性化类比" not in decision_block
    _assert_no_conflicting_forced_policy(decision_block)
