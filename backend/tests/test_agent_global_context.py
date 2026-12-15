"""Global (unbound) learning context: preview, frozen send and prompt input.

Today's coach has no study thread binding. It must still see the learner's
existing record (goals, recent threads, notes, weaknesses) without restoring any
left-behind thread binding or that thread's conversation history.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.models.choice_criterion import (
    MISSING_AND_EXTRA_POINT,
    MISSING_AND_EXTRA_REASON,
    MISSING_ONLY_POINT,
    MISSING_ONLY_REASON,
    OPTION_MISMATCH_POINT,
)
from app.services import goal_intent_service, note_service, study_thread_service
from app.services.agent import learning_context, prompt, wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import ContextScopeMismatch
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services
from tests.support import memory_recall_fixtures as recall_fixtures
from tests.support.database_bytes import checkpointed_bytes


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


def _wire(*, db_path: Path, runtime: FakeRuntime | None = None):
    services, store, clock = make_services(
        runtime=runtime,
        profile=default_profile(),
        db_path=db_path,
    )
    wiring.configure(services)
    return services, store, clock


def _seed(db_path: Path) -> None:
    init_database(db_path)
    goal_intent_service.create_goal(
        db_path=db_path,
        goal_id="goal-global",
        name="准备网络期中",
        goal_kind="open_learning",
        deadline="2026-12-31",
        completion_criteria="能解释 TCP 握手与挥手",
    )
    created = study_thread_service.create_thread(
        problem_statement="讲清 5.2 TCP 握手与挥手",
        db_path=db_path,
        idempotency_key="create-thread-52",
        title="5.2 TCP 连接管理",
        thread_id="th-52",
    )
    study_thread_service.update_thread(
        created["bundle"]["thread"]["id"],
        db_path=db_path,
        expected_thread_revision=created["bundle"]["thread"]["revision"],
        idempotency_key="next-52",
        next_action="继续 5.2",
    )
    note_service.create_note(
        db_path=db_path,
        title="5.2 复盘笔记",
        body_markdown="握手三步，挥手四步。",
    )


def test_global_preview_carries_learning_facts_without_a_thread_binding(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    _wire(db_path=db_path)
    client = _client()

    response = client.get("/api/agent/learning-context", params={"scope": "global"})

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["goal"] is None
    assert preview["material"] is None
    assert preview["thread"] is None
    state = preview["learningState"]
    assert state["observed"]["scope"] == {
        "kind": "global",
        "binding": "none",
        "label": "全局学习导航",
    }
    assert state["observed"]["activeChallenge"] == {
        "state": "not_provided",
        "reason": "requires_study_thread",
    }
    assert state["observed"]["threads"]["items"][0]["id"] == "th-52"
    assert state["observed"]["threads"]["items"][0]["title"] == "5.2 TCP 连接管理"
    assert state["observed"]["threads"]["items"][0]["nextAction"] == "继续 5.2"
    assert "conversationId" not in json.dumps(state["observed"]["threads"])
    assert state["user_reported"]["goals"]["items"][0]["name"] == "准备网络期中"
    assert state["observed"]["relatedNotes"]["items"][0]["title"] == "5.2 复盘笔记"
    assert preview["stamp"]["snapshotAt"]
    assert preview["stamp"]["contextFingerprint"]


def test_global_preview_is_read_only(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    before = checkpointed_bytes(db_path)
    _wire(db_path=db_path)
    client = _client()

    response = client.get("/api/agent/learning-context", params={"scope": "global"})

    assert response.status_code == 200
    assert checkpointed_bytes(db_path) == before


def test_global_run_freezes_preview_and_feeds_the_model(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    runtime = FakeRuntime()
    _wire(db_path=db_path, runtime=runtime)
    client = _client()
    preview = client.get(
        "/api/agent/learning-context", params={"scope": "global"}
    ).json()

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "下一步学什么",
            "runtimeKind": "fake",
            "context": {"scope": "global", **preview["stamp"]},
        },
    )

    assert created.status_code == 202, created.text
    sent = created.json()["learningContext"]
    assert sent["learningState"] == preview["learningState"]
    assert sent["stamp"] == preview["stamp"]
    assert sent["thread"] is None
    request = runtime.start_requests[0]
    assert request.context["learningContext"] == sent
    model_input = prompt.build_prompt(request)
    assert prompt.SECTION_STATE in model_input
    assert prompt.NO_CONTEXT_NOTE not in model_input
    assert "5.2 TCP 连接管理" in model_input
    assert "5.2 复盘笔记" in model_input


def test_global_run_without_a_stamp_resolves_the_same_projection(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    runtime = FakeRuntime()
    _wire(db_path=db_path, runtime=runtime)
    client = _client()

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "我该练什么",
            "runtimeKind": "fake",
            "context": {"scope": "global"},
        },
    )

    assert created.status_code == 202, created.text
    sent = created.json()["learningContext"]
    assert sent["learningState"]["observed"]["scope"]["kind"] == "global"
    assert sent["learningState"]["observed"]["threads"]["items"][0]["id"] == "th-52"


def test_global_run_refuses_a_stale_preview(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    runtime = FakeRuntime()
    _wire(db_path=db_path, runtime=runtime)
    client = _client()
    preview = client.get(
        "/api/agent/learning-context", params={"scope": "global"}
    ).json()
    study_thread_service.create_thread(
        problem_statement="新线程改变全局事实",
        db_path=db_path,
        idempotency_key="create-thread-53",
        title="5.3 新线程",
        thread_id="th-53",
    )

    refused = client.post(
        "/api/agent/runs",
        json={
            "input": "下一步学什么",
            "runtimeKind": "fake",
            "context": {"scope": "global", **preview["stamp"]},
        },
    )

    assert refused.status_code == 409, refused.text
    assert "contextFingerprint" in refused.json()["detail"]["staleFields"]
    assert runtime.start_requests == []


def test_global_scope_cannot_be_combined_with_a_selection(tmp_path: Path) -> None:
    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    _wire(db_path=db_path, runtime=FakeRuntime())
    client = _client()

    mixed = client.get(
        "/api/agent/learning-context",
        params={"scope": "global", "studyThreadId": "th-52"},
    )
    unknown = client.get("/api/agent/learning-context", params={"scope": "thread"})
    run = client.post(
        "/api/agent/runs",
        json={
            "input": "混用",
            "runtimeKind": "fake",
            "context": {"scope": "global", "studyThreadId": "th-52"},
        },
    )

    assert mixed.status_code == 422
    assert unknown.status_code == 422
    assert run.status_code == 422
    with pytest.raises(ContextScopeMismatch):
        learning_context.resolve_learning_context(
            db_path=db_path, study_thread_id="th-52", global_scope=True
        )


def test_global_run_grants_no_thread_or_material_read_scope(tmp_path: Path) -> None:
    class DshFake(FakeRuntime):
        kind = "dsh"

        @property
        def supports_native_skills(self):
            return True

    db_path = tmp_path / "learning.sqlite3"
    _seed(db_path)
    runtime = DshFake()
    _wire(db_path=db_path, runtime=runtime)
    client = _client()

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "今天先学什么",
            "runtimeKind": "dsh",
            "context": {"scope": "global"},
        },
    )

    assert created.status_code == 202, created.text
    policy = runtime.start_requests[0].tool_policy
    assert policy is not None
    assert policy.authorized_material is None
    assert policy.authorized_thread_id is None
    assert "document.read_unit" not in policy.allowed_tools
    assert "study_thread.suggest_practice" not in policy.allowed_tools



def _seed_weakness(db_path: Path, question_type: str) -> str:
    units = recall_fixtures.seed_document(db_path, unit_count=1)
    question_id = f"q-{question_type}"
    recall_fixtures.add_judgment_questions(
        db_path, units[0], (question_id,)
    )
    seeded = recall_fixtures.Seeded(
        db_path=db_path, document_id="doc-1", unit_ids=units
    )
    recall_fixtures.answer_wrong(seeded, (question_id,))
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE questions SET type = ?, interaction_mode = ? WHERE id = ?",
            (question_type, question_type, question_id),
        )
        conn.commit()
    return question_id


def test_global_weakness_summary_projects_single_choice_mismatch(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "learning.sqlite3"
    init_database(db_path)
    question_id = _seed_weakness(db_path, "judgment")
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE weakness_items SET missing_point = ?, error_reason = ?"
            " WHERE question_id = ?",
            (MISSING_AND_EXTRA_POINT, MISSING_AND_EXTRA_REASON, question_id),
        )
        conn.commit()
        before = dict(
            conn.execute(
                "SELECT * FROM weakness_items WHERE question_id = ?",
                (question_id,),
            ).fetchone()
        )
    runtime = FakeRuntime()
    _wire(db_path=db_path, runtime=runtime)
    client = _client()

    preview = client.get(
        "/api/agent/learning-context", params={"scope": "global"}
    ).json()
    weakness = preview["learningState"]["observed"]["weaknesses"]["items"][0]
    assert weakness["summary"] == OPTION_MISMATCH_POINT
    assert "漏选" not in json.dumps(preview, ensure_ascii=False)

    created = client.post(
        "/api/agent/runs",
        json={
            "input": "下一步练什么",
            "runtimeKind": "fake",
            "context": {"scope": "global", **preview["stamp"]},
        },
    )
    assert created.status_code == 202, created.text
    model_input = prompt.build_prompt(runtime.start_requests[0])
    assert OPTION_MISMATCH_POINT in model_input
    assert "漏选" not in model_input

    with database.get_connection(db_path) as conn:
        after = dict(
            conn.execute(
                "SELECT * FROM weakness_items WHERE question_id = ?",
                (question_id,),
            ).fetchone()
        )
    assert after == before


def test_global_weakness_summary_keeps_multiple_choice_wording(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "learning.sqlite3"
    init_database(db_path)
    question_id = _seed_weakness(db_path, "multiple_choice")
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE weakness_items SET missing_point = ?, error_reason = ?"
            " WHERE question_id = ?",
            (MISSING_ONLY_POINT, MISSING_ONLY_REASON, question_id),
        )
        conn.commit()
    _wire(db_path=db_path)
    client = _client()

    preview = client.get(
        "/api/agent/learning-context", params={"scope": "global"}
    ).json()

    weakness = preview["learningState"]["observed"]["weaknesses"]["items"][0]
    assert weakness["summary"] == MISSING_ONLY_POINT
    assert "漏选" in weakness["summary"]
