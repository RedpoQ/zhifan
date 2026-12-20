"""#1027 offline tests for the switchable Adaptive teaching turn and Legacy fallback."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.adaptive_harness_contract import (
    AdaptiveHarnessContractError,
    require_no_permission_widening,
)
from app.services.agent.adaptive_teaching import (
    CAPABILITY_KEYS,
    HARNESS_ENV,
    SECTION_ADAPTIVE_CAPABILITIES,
    SECTION_FACT_PROVENANCE,
    SECTION_VISUALIZATION_CONTRACT,
    TRACE_SCHEMA,
    TeachingHarness,
    build_adaptive_turn,
    render_adaptive_prompt,
    resolve_teaching_harness,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import (
    GoalContext,
    LearningContext,
    ThreadContext,
)
from app.services.agent.learning_profile import published_run_skill_ids
from app.services.agent.material_context import MaterialContext
from app.services.agent.prompt import (
    NO_CONTEXT_NOTE,
    PROCEDURE_DIRECTORY_HEADER,
    SECTION_QUESTION,
    SECTION_SUBMISSION,
    SECTION_TEACHING_DECISION,
    build_prompt,
    render_prompt,
)
from app.services.agent.run_command import start_conversation_run
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.agent.teaching import (
    BUILTIN_SKILLS,
    TeachingMode,
    effective_teaching_mode,
)
from app.services.agent.tools import build_default_catalog
from app.services.explainer_visualization_plan import VISUALIZATION_PROMPT
from app.storage import database
from app.storage.database import init_database
from tests.agent_support import default_profile, make_services

TIMESTAMP = "2026-01-02T03:04:05+00:00"
DOCUMENT_ID = "doc-adaptive"
UNIT_ID = "unit-adaptive-1"
REVISION = "rev-adaptive-1"


@pytest.fixture(autouse=True)
def _clear_harness_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(HARNESS_ENV, raising=False)


def _material(unit_title: str = "域名解析", excerpt: str | None = None) -> MaterialContext:
    text = excerpt if excerpt is not None else "域名通过 DNS 解析为 IP。"
    return MaterialContext(
        document_id=DOCUMENT_ID,
        learning_unit_id=UNIT_ID,
        content_revision_id=REVISION,
        document_title="DNS 入门",
        unit_title=unit_title,
        excerpt=text,
        char_count=len(text),
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="fp-adaptive",
    )


def _learning() -> LearningContext:
    return LearningContext(
        goal=GoalContext(
            id="goal-adaptive",
            name="读懂 DNS",
            intent_version_no=2,
            goal_kind="open_learning",
            deadline="2026-12-31",
            lifecycle_status="active",
        ),
        material=_material(),
        thread=ThreadContext(
            id="thread-adaptive",
            revision=2,
            updated_at=TIMESTAMP,
            conversation_id=None,
            title="DNS 线程",
            problem_statement="DNS 递归解析怎么走？",
            checkpoint_summary=None,
            next_action=None,
            source_state="ready",
            source={"documentId": DOCUMENT_ID, "learningUnitId": UNIT_ID},
            note_id=None,
            note_state="none",
            note=None,
            checkpoints=(),
            omitted_checkpoints=0,
        ),
        learning_state={
            "user_reported": {
                "state": "not_provided",
                "source": "learning_state_projection.user_reported",
            },
            "system_judged": {
                "state": "not_provided",
                "source": "learning_state_projection.system_judged",
            },
            "observed": {
                "state": "not_provided",
                "source": "learning_state_projection.observed",
            },
        },
        snapshot_at=TIMESTAMP,
    )


def _run(
    tmp_path: Path,
    *,
    user_input: str,
    teaching_mode: str | None = None,
    teaching_harness: str | TeachingHarness | None = None,
    learning: LearningContext | None = None,
    history: tuple[tuple[str, str], ...] = (),
    global_scope: bool = False,
    conversation_id: str | None = None,
    runtime: FakeRuntime | None = None,
    extra_context: dict[str, object] | None = None,
):
    runtime = runtime or FakeRuntime()
    db_path = tmp_path / "agent.sqlite3"
    services, store, _clock = make_services(
        runtime=runtime,
        db_path=db_path,
        profile=default_profile(),
    )
    if conversation_id:
        services.conversations.create(title="adaptive-test", conversation_id=conversation_id)
        for role, content in history:
            services.conversations.append(
                conversation_id, role=role, content=content
            )
    thread = None if learning is None else learning.thread
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=conversation_id,
        user_input=user_input,
        teaching_mode=teaching_mode,
        teaching_harness=teaching_harness,
        learning=learning,
        thread=thread,
        global_scope=global_scope,
        extra_context=extra_context,
    )
    return record, runtime.start_requests[-1], runtime, services, store


def test_legacy_is_default_and_keeps_its_original_context_and_prompt(tmp_path: Path) -> None:
    learning = _learning()
    history = (("user", "先讲讲概念。"),)
    record, request, _runtime, _services, _store = _run(
        tmp_path,
        user_input="考我一道",
        teaching_mode=TeachingMode.INDEPENDENT_PRACTICE.value,
        learning=learning,
        history=history,
        conversation_id="conv-legacy",
    )
    assert record.id
    assert "adaptiveTrace" not in request.context
    teaching = request.context["teaching"]
    assert "harness" not in teaching
    assert teaching["mode"] == TeachingMode.INDEPENDENT_PRACTICE.value
    expected = render_prompt(
        user_input="考我一道",
        history=({"role": "user", "content": "先讲讲概念。"},),
        learning_context=learning.to_wire(),
    )
    prompt = build_prompt(request)
    assert prompt == expected
    assert SECTION_TEACHING_DECISION in prompt
    assert SECTION_ADAPTIVE_CAPABILITIES not in prompt
    assert SECTION_VISUALIZATION_CONTRACT not in prompt


def test_legacy_keeps_regex_mode_override_but_adaptive_does_not(tmp_path: Path) -> None:
    message = "算了，别考了，直接告诉我答案。"
    legacy_record, legacy_request, _lr, _ls, _lst = _run(
        tmp_path / "legacy",
        user_input=message,
        teaching_mode=TeachingMode.INDEPENDENT_PRACTICE.value,
        learning=_learning(),
    )
    adaptive_record, adaptive_request, _ar, _as, _ast = _run(
        tmp_path / "adaptive",
        user_input=message,
        teaching_mode=TeachingMode.INDEPENDENT_PRACTICE.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=_learning(),
    )
    assert legacy_record.id and adaptive_record.id
    assert legacy_request.context["teaching"]["mode"] == TeachingMode.DIRECT_ANSWER.value
    assert effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, message
    ) is TeachingMode.DIRECT_ANSWER
    teaching = adaptive_request.context["teaching"]
    assert teaching["mode"] == TeachingMode.INDEPENDENT_PRACTICE.value
    assert teaching["requestedMode"] == TeachingMode.INDEPENDENT_PRACTICE.value
    assert teaching["modeSelection"] == "model_autonomous"
    assert teaching["mode"] != TeachingMode.DIRECT_ANSWER.value
    adaptive_prompt = build_prompt(adaptive_request)
    assert "直接告诉我答案" in adaptive_prompt
    assert adaptive_prompt.count(message) == 1
    assert adaptive_prompt.endswith(f"{SECTION_QUESTION}\n{message}")
    assert SECTION_TEACHING_DECISION not in adaptive_prompt
    assert "独立练习（independent_practice）" in adaptive_prompt
    assert "弱默认倾向" in adaptive_prompt



def test_resolve_harness_defaults_to_legacy_and_supports_explicit_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert resolve_teaching_harness() is TeachingHarness.LEGACY
    monkeypatch.setenv(HARNESS_ENV, "adaptive")
    assert resolve_teaching_harness() is TeachingHarness.ADAPTIVE
    assert resolve_teaching_harness("legacy") is TeachingHarness.LEGACY
    assert resolve_teaching_harness("unknown-value") is TeachingHarness.LEGACY
    monkeypatch.setenv(HARNESS_ENV, "legacy")
    assert resolve_teaching_harness() is TeachingHarness.LEGACY


def test_adaptive_runs_through_the_entry_with_full_auditable_trace(tmp_path: Path) -> None:
    history = (("user", "先讲讲概念。"), ("assistant", "好，先看 DNS 的作用。"))
    record, request, _runtime, _services, _store = _run(
        tmp_path,
        user_input="请按材料回答，并说明依据。",
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=_learning(),
        history=history,
        conversation_id="conv-adaptive",
    )
    assert record.id
    teaching = request.context["teaching"]
    assert teaching["harness"] == "adaptive"
    assert teaching["route"]["semanticSelection"] == IN_RUN_SELECTION
    assert teaching["route"]["selected"] is None
    assert set(teaching["route"]["candidates"]) == {
        skill.value for skill in BUILTIN_SKILLS
    }
    trace = request.context["adaptiveTrace"]
    assert trace["schema"] == TRACE_SCHEMA
    assert trace["harness"] == "adaptive"
    assert trace["legacyFallback"]["harness"] == "legacy"
    assert trace["legacyFallback"]["default"] is True
    assert trace["requestedMode"] == TeachingMode.GUIDED.value
    assert trace["modeSelection"] == "model_autonomous"
    assert trace["capabilities"] == list(CAPABILITY_KEYS)
    assert set(trace["capabilities"]) == {
        "answer", "explain", "hint", "question", "practice", "diagram", "pause"
    }
    assert trace["policySource"] == "run_creation"
    assert trace["toolPolicy"]["source"] == "run_creation"
    assert trace["toolPolicy"]["owner"] == "app.services.agent.policy_snapshot"
    assert trace["visualization"]["owner"] == "app.services.explainer_visualization_plan"
    assert trace["inputSources"]["currentRequest"] == "run.user_input"

    fact_summary = trace["factSummary"]
    assert fact_summary["contractOwner"] == "app.services.agent.adaptive_harness_contract"
    assert fact_summary["byLayer"]["user_request"] >= 2
    assert fact_summary["byLayer"]["model_history_output"] == 1
    assert fact_summary["byLayer"]["context_reference"] >= 1
    assert fact_summary["byLayer"]["program_evidence"] >= 1
    assert fact_summary["byLayer"]["execution_permission"] == 1
    assert "current_request" in fact_summary["domains"]
    assert "material" in fact_summary["domains"]
    assert "goal" in fact_summary["domains"]
    assert "tool_policy" in fact_summary["domains"]
    assert "not_provided" in fact_summary["byState"]
    assert any(
        item["domain"] == "answer" and item["state"] == "not_provided"
        for item in fact_summary["unknownOrMissing"]
    )
    facts = trace["facts"]
    by_domain = {item["domain"]: item for item in facts}
    assert by_domain["current_request"]["source"] == "run.user_input"
    assert by_domain["history_user"]["source"] == "conversation.history.user"
    assert by_domain["history_assistant"]["source"] == "conversation.history.assistant"
    assert by_domain["material"]["source"] == "learningContext.material"
    assert by_domain["tool_policy"]["limitations"] == [
        "program_enforced", "frozen_for_run"
    ]

    digests = trace["digests"]
    for key in (
        "systemPromptSha256",
        "adaptivePromptCoreSha256",
        "historySha256",
        "learningContextSha256",
        "factsSha256",
        "teachingRouteSha256",
        "toolPolicySha256",
        "procedureDirectorySha256",
        "coachSubmissionSha256",
        "modelInputSha256",
    ):
        value = digests[key]
        assert isinstance(value, str) and len(value) == 64, key
        int(value, 16)

    serialized = json.dumps(trace, ensure_ascii=False)
    assert "secret://deepseek/current" not in serialized
    assert "credential_ref" not in serialized
    assert "api.deepseek.com" not in serialized

    published = published_run_skill_ids(request)
    prompt = build_prompt(request, published_skills=published)
    assert trace["publishedSkills"] == list(published)
    assert hashlib.sha256(prompt.encode("utf-8")).hexdigest() == (
        trace["digests"]["adaptivePromptCoreSha256"]
    )
    assert SECTION_ADAPTIVE_CAPABILITIES in prompt
    assert SECTION_VISUALIZATION_CONTRACT in prompt
    assert VISUALIZATION_PROMPT in prompt
    assert PROCEDURE_DIRECTORY_HEADER in prompt
    for skill in BUILTIN_SKILLS:
        assert f"`{skill.value}`" in prompt
    assert SECTION_FACT_PROVENANCE in prompt
    assert "source=run.user_input" in prompt
    assert "state=not_provided" in prompt
    assert "先讲讲概念。" in prompt
    assert "好，先看 DNS 的作用。" in prompt
    assert "请按材料回答，并说明依据。" in prompt
    assert prompt.count("请按材料回答，并说明依据。") == 1
    assert prompt.endswith(f"{SECTION_QUESTION}\n请按材料回答，并说明依据。")
    assert SECTION_TEACHING_DECISION not in prompt


def test_adaptive_coach_review_prompt_keeps_saved_submission_and_digests(
    tmp_path: Path,
) -> None:
    evidence = "SECRET-ANSWER-TEXT"
    _record, request, _runtime, _services, _store = _run(
        tmp_path,
        user_input="请点评这次作答。",
        teaching_harness=TeachingHarness.ADAPTIVE,
        extra_context={"coachReview": {"submissionText": evidence}},
    )
    published = published_run_skill_ids(request)
    prompt = build_prompt(request, published_skills=published)
    assert SECTION_SUBMISSION in prompt
    assert evidence in prompt
    assert prompt.count(evidence) == 1
    assert prompt.endswith(f"{SECTION_QUESTION}\n请点评这次作答。")
    trace = request.context["adaptiveTrace"]
    assert trace["inputSources"]["coachReview"] == (
        "run.context.coachReview.submissionText"
    )
    assert trace["digests"]["coachSubmissionSha256"] == hashlib.sha256(
        evidence.encode("utf-8")
    ).hexdigest()
    assert hashlib.sha256(prompt.encode("utf-8")).hexdigest() == (
        trace["digests"]["adaptivePromptCoreSha256"]
    )


def test_adaptive_plain_qa_is_not_forced_into_a_full_lesson(tmp_path: Path) -> None:
    _record, request, _runtime, _services, _store = _run(
        tmp_path,
        user_input="闭包到底解决了什么问题？",
        teaching_harness=TeachingHarness.ADAPTIVE,
    )
    prompt = build_prompt(request)
    assert NO_CONTEXT_NOTE in prompt
    assert "普通问答直接回应" in prompt
    assert "不强制转成整课教学" in prompt
    assert SECTION_TEACHING_DECISION not in prompt
    assert "只问这一个问题" not in prompt
    assert prompt.count("闭包到底解决了什么问题？") == 1
    assert prompt.endswith(f"{SECTION_QUESTION}\n闭包到底解决了什么问题？")


def test_adaptive_keeps_legacy_tools_and_write_authorization_without_widening(
    tmp_path: Path,
) -> None:
    learning = _learning()
    message = "请按材料回答"
    _legacy_record, legacy_request, _lr, _ls, _lst = _run(
        tmp_path / "legacy",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
    )
    _adaptive_record, adaptive_request, _ar, _as, _ast = _run(
        tmp_path / "adaptive",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=learning,
    )
    legacy_policy = legacy_request.tool_policy
    adaptive_policy = adaptive_request.tool_policy
    assert legacy_policy is not None and adaptive_policy is not None
    assert adaptive_policy.to_wire() == legacy_policy.to_wire()
    require_no_permission_widening(legacy_policy, adaptive_policy)
    require_no_permission_widening(adaptive_policy, legacy_policy)

    trace_policy = adaptive_request.context["adaptiveTrace"]["toolPolicy"]
    assert trace_policy["allowedTools"] == sorted(adaptive_policy.allowed_tools)
    assert trace_policy["authorizedLearningScope"] == (
        adaptive_policy.authorized_learning_scope.value
    )
    assert trace_policy["hasAuthorizedMaterial"] is (
        adaptive_policy.authorized_material is not None
    )
    assert adaptive_policy.authorized_material is legacy_policy.authorized_material
    write_rows = {row["tool"]: row for row in trace_policy["writeAuthorization"]}
    assert "artifact.create" in write_rows
    for row in write_rows.values():
        decision = adaptive_policy.decision_for(row["tool"])
        assert row["allowed"] is decision.allowed
        assert row["reason"] == decision.reason.value


def test_adaptive_dsh_keeps_material_thread_and_write_permissions(tmp_path: Path) -> None:
    class DshFake(FakeRuntime):
        kind = "dsh"

        @property
        def supports_native_skills(self):
            return True

    learning = _learning()
    message = "请按材料回答"
    _legacy_record, legacy_request, _lr, _ls, _lst = _run(
        tmp_path / "legacy-dsh",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        learning=learning,
        runtime=DshFake(),
    )
    _adaptive_record, adaptive_request, _ar, _as, _ast = _run(
        tmp_path / "adaptive-dsh",
        user_input=message,
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
        learning=learning,
        runtime=DshFake(),
    )
    legacy_policy = legacy_request.tool_policy
    adaptive_policy = adaptive_request.tool_policy
    assert legacy_policy is not None and adaptive_policy is not None
    assert adaptive_policy.to_wire() == legacy_policy.to_wire()
    require_no_permission_widening(legacy_policy, adaptive_policy)
    require_no_permission_widening(adaptive_policy, legacy_policy)
    assert adaptive_policy.authorized_material is not None
    assert adaptive_policy.authorized_learning_scope.value == "local"
    assert "artifact.create" in adaptive_policy.allowed_tools
    assert "document.read_unit" in adaptive_policy.allowed_tools
    trace_policy = adaptive_request.context["adaptiveTrace"]["toolPolicy"]
    assert trace_policy["hasAuthorizedMaterial"] is True
    assert trace_policy["authorizedLearningScope"] == "local"
    assert trace_policy["allowedTools"] == sorted(adaptive_policy.allowed_tools)
    adaptive_published = published_run_skill_ids(adaptive_request)
    assert set(adaptive_published) >= {skill.value for skill in BUILTIN_SKILLS}



def test_adaptive_trace_does_not_write_formal_learning_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "wedge" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    tables = (
        "answer_attempts",
        "weakness_items",
        "review_sessions",
        "review_schedules",
        "fsrs_cards",
        "fsrs_review_history",
        "artifacts",
        "learning_activities",
        "learning_observations",
    )
    with database.get_connection(db_path) as conn:
        before = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }
    runtime = FakeRuntime()
    services, _store, _clock = make_services(
        runtime=runtime,
        db_path=db_path,
        profile=default_profile(),
    )
    record = start_conversation_run(
        services=services,
        adapter=runtime,
        conversation_id=None,
        user_input="只讲讲思路",
        teaching_mode=TeachingMode.GUIDED.value,
        teaching_harness=TeachingHarness.ADAPTIVE,
    )
    assert record.id
    with database.get_connection(db_path) as conn:
        after = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }
    assert after == before


def test_adaptive_env_switch_works_through_the_api_and_legacy_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wiring.reset()
    try:
        runtime = FakeRuntime()
        db_path = tmp_path / "api.sqlite3"
        services, _store, _clock = make_services(
            runtime=runtime,
            db_path=db_path,
            profile=default_profile(),
        )
        wiring.configure(services)
        app = FastAPI()
        app.include_router(agent_api.router, prefix="/api")
        client = TestClient(app)

        monkeypatch.setenv(HARNESS_ENV, "adaptive")
        adaptive_response = client.post(
            "/api/agent/runs",
            json={"input": "什么是闭包？", "teachingMode": "guided"},
        )
        assert adaptive_response.status_code == 202, adaptive_response.text
        adaptive_request = runtime.start_requests[-1]
        assert adaptive_request.context["teaching"]["harness"] == "adaptive"
        assert "adaptiveTrace" in adaptive_request.context
        adaptive_record = services.runs.get_run(adaptive_response.json()["runId"])
        assert adaptive_record.context["adaptiveTrace"] == (
            adaptive_request.context["adaptiveTrace"]
        )

        monkeypatch.setenv(HARNESS_ENV, "legacy")
        legacy_runtime = FakeRuntime()
        services.runtimes.register(legacy_runtime)
        legacy_response = client.post(
            "/api/agent/runs",
            json={"input": "什么是闭包？", "teachingMode": "guided"},
        )
        assert legacy_response.status_code == 202, legacy_response.text
        legacy_request = legacy_runtime.start_requests[-1]
        assert "harness" not in legacy_request.context["teaching"]
        assert "adaptiveTrace" not in legacy_request.context
        legacy_record = services.runs.get_run(legacy_response.json()["runId"])
        assert "adaptiveTrace" not in legacy_record.context
        assert SECTION_TEACHING_DECISION in build_prompt(legacy_request)
    finally:
        wiring.reset()


def test_adaptive_prompt_renderer_is_pure_and_deterministic() -> None:
    first = render_adaptive_prompt(
        user_input="解释一下",
        history=({"role": "user", "content": "继续"},),
        teaching_context={"requestedMode": "guided"},
        learning_context={"goal": {"name": "理解"}},
        fact_wires=({"domain": "current_request"},),
    )
    second = render_adaptive_prompt(
        user_input="解释一下",
        history=({"role": "user", "content": "继续"},),
        teaching_context={"requestedMode": "guided"},
        learning_context={"goal": {"name": "理解"}},
        fact_wires=({"domain": "current_request"},),
    )
    assert first == second
    assert first.endswith(f"{SECTION_QUESTION}\n解释一下")


def test_adaptive_doc_is_indexed_and_contract_preserved() -> None:
    root = Path(__file__).resolve().parents[2]
    doc = root / "docs" / "architecture" / "ADAPTIVE_TEACHING_TURN.md"
    assert doc.is_file()
    text = doc.read_text(encoding="utf-8")
    for marker in (
        "`ACTIVE`",
        "#1027",
        "Legacy",
        "Adaptive",
        "ZHIFAN_TEACHING_HARNESS",
        "adaptiveTrace",
        "NOT RUN",
        "VISUALIZATION_PROMPT",
        "adaptive_harness_contract",
    ):
        assert marker in text, marker
    readme = (root / "docs" / "README.md").read_text(encoding="utf-8")
    assert "architecture/ADAPTIVE_TEACHING_TURN.md" in readme
    contract_doc = (
        root
        / "docs"
        / "architecture"
        / "ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md"
    ).read_text(encoding="utf-8")
    assert "(ADAPTIVE_TEACHING_TURN.md)" in contract_doc
    arch = (root / "docs" / "ARCHITECTURE_CONTRACT.md").read_text(encoding="utf-8")
    assert "(architecture/ADAPTIVE_TEACHING_TURN.md)" in arch


def test_adaptive_entry_reuses_contract_owner_for_fact_and_permission_shape() -> None:
    turn = build_adaptive_turn(
        requested_mode=TeachingMode.GUIDED,
        user_input="解释 DNS",
        history=({"role": "user", "content": "你好"},),
        history_meta={"omitted": 1, "truncated": False, "hasOlder": True},
        learning_context_wire=_learning().to_wire(),
        catalog=build_default_catalog(),
        runtime_kind="dsh",
        selected_tools=("artifact.create", "document.read_unit"),
        authorized_material=_material(),
        authorized_thread_id=None,
        authorized_thread_revision=None,
        authorized_global_scope=False,
    )
    assert turn.route.selected is None
    facts = turn.trace["facts"]
    history_user = next(item for item in facts if item["domain"] == "history_user")
    assert "history_omitted:1" in history_user["limitations"]
    assert "history_has_older" in history_user["limitations"]
    assert turn.policy.allowed_tools == frozenset(
        {"artifact.create", "document.read_unit"}
    )
    assert turn.trace["toolPolicy"]["allowedTools"] == [
        "artifact.create", "document.read_unit"
    ]
    assert turn.teaching_context["requestedMode"] == "guided"
    assert turn.trace["digests"]["factsSha256"] == hashlib.sha256(
        json.dumps(
            facts,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    with pytest.raises(AdaptiveHarnessContractError):
        require_no_permission_widening(
            turn.policy,
            turn.policy.__class__(
                frozenset(turn.policy.allowed_tools | {"note.create"}),
                turn.policy.decisions,
                turn.policy.source,
            ),
        )
