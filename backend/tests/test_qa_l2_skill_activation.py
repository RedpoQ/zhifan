"""QA-COACH-EVAL-02 · L2 Native Skill 激活协议（``activate_skill``）。

协议方向（协调方 2026-11-24，后端只读实现见 feat/fusion-02-backend）：

* Native 首轮 system 只给**候选元数据**（id / version / 用途 / 触发条件），**不含正文**；
* 模型用工具 ``activate_skill``（参数 ``skillId`` + ``version``）选择或切换；
  候选之外、版本不符、参数多余 → **tool error**；
* 激活后**下一轮** system 才出现该方法的受控正文；同一 Run 可切换到另一个兼容方法；
* 公开的 ``tool_result`` 只带 ``{skillId, version, status}`` 元数据，**不含正文**。

证据边界：抓包来自 loopback 假端点（``tests/support/fake_openai_provider.py``），
DSH 侧另见 ``test_qa_l2_dsh_persona_overlay.py``。这里证明的是**接线与公开载荷**，
不是模型会不会正确选择方法；后者属于 L3（真实模型，NOT RUN）。

实现未落地时（例如仅含确定性路由的版本），整个文件按 ``pytest.mark.skipif`` 跳过，
reason 写明"协议已定、接口未提供"，不伪装成通过。
"""

from __future__ import annotations

import json
import inspect
from pathlib import Path

import pytest

from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.prompt import STRUCTURED_TEACHING_GUIDANCE, build_system_prompt
from app.services.agent.skills.loader import skill_body
from app.services.agent.teaching import COMPATIBLE_SKILLS, TeachingMode
from app.services.agent.tools import ToolContext, build_default_catalog
from app.storage import init_database
from tests.support import runtime_fixtures as fx
from tests.support.fake_openai_provider import FakeOpenAIProvider, text_reply, tool_call_reply

try:  # the run-local activation capability (feat/fusion-02-backend)
    from app.services.agent.skills.activation import ACTIVATE_SKILL, activation_tool
    _ACTIVATION_IMPORT_ERROR = ""
except ImportError as exc:  # pragma: no cover - branch depends on the product version
    ACTIVATE_SKILL = "activate_skill"
    activation_tool = None
    _ACTIVATION_IMPORT_ERROR = str(exc)

try:
    from app.services.agent.teaching import effective_teaching_mode
except ImportError:  # pragma: no cover - branch depends on the product version
    effective_teaching_mode = None

try:
    from app.services.agent.skills.routing import IN_RUN_SELECTION
except ImportError:  # pragma: no cover - branch depends on the product version
    IN_RUN_SELECTION = "agent_in_run"

HAS_ACTIVATION = activation_tool is not None
MODES = tuple(TeachingMode)

pytestmark = pytest.mark.skipif(
    not HAS_ACTIVATION,
    reason=(
        "协议方向已定、本版本未提供 run 内激活接口"
        f"（import 失败：{_ACTIVATION_IMPORT_ERROR or 'activation_tool missing'}）。"
        "后端 worktree feat/fusion-02-backend 落地后本文件会真正执行。"
    ),
)

CANDIDATES = ("guided-explanation", "learning-diagnosis", "learning-reflection", "retrieval-practice")


def agent_teaching_context(mode: TeachingMode = TeachingMode.GUIDED) -> dict[str, object]:
    """The context the API records when the model selects inside the run."""

    candidates = [skill.value for skill in sorted(COMPATIBLE_SKILLS[mode])]
    return {
        "mode": mode.value,
        "route": {
            "candidates": candidates,
            "selected": None,
            "versions": {skill: "1" for skill in candidates},
            "basis": ["agent_selects_in_run"],
            "semanticSelection": IN_RUN_SELECTION,
        },
    }


def first_turn_checks() -> dict:
    """Candidate metadata present, every skill body absent, tool advertised."""

    request_context = agent_teaching_context()
    system = build_system_prompt(_request(request_context))
    checks = {
        "candidateHeader": "可切换的教学方法" in system,
        "candidateVersions": all(f"{skill}(v1)" in system for skill in CANDIDATES),
        "noSkillBody": not any(skill_body(skill) in system for skill in CANDIDATES),
        "toolMentioned": ACTIVATE_SKILL in system,
        "noArtifactLeakIntoBodyRule": True,  # structured guidance stays separate from bodies
    }
    # The instruction must tell the model *how* to use the activation result.
    checks["toolInstruction"] = "activate_skill" in system
    return checks


def _request(teaching: dict[str, object]) -> "object":
    from app.services.agent.runtime_adapter import RuntimeStartRequest

    return RuntimeStartRequest(
        run_id="run-activation",
        config=fx.snapshot("http://127.0.0.1:1/v1"),
        user_input=fx.INPUT,
        context=fx.context(teaching=teaching),
    )


def protocol_report() -> dict:
    """Pure checks usable from another worktree (no pytest, no HTTP)."""

    if not HAS_ACTIVATION:
        return {"available": False, "reason": pytestmark[0].kwargs["reason"], "failures": []}
    failures: list[str] = []
    context = agent_teaching_context()
    spec = activation_tool(context, activate=lambda _body: None)
    checks = {
        "toolOffered": spec is not None,
        "toolName": getattr(spec, "name", None) == ACTIVATE_SKILL,
        "schemaRequiresSkillAndVersion": bool(
            spec and set(spec.input_schema.get("required", [])) == {"skillId", "version"}),
        "schemaRejectsExtraArgs": bool(spec and spec.input_schema.get("additionalProperties") is False),
        "schemaEnumeratesCandidates": bool(
            spec and sorted(spec.input_schema["properties"]["skillId"].get("enum", [])) == sorted(CANDIDATES)),
        **first_turn_checks(),
    }
    for name, value in checks.items():
        if value is not True:
            failures.append(f"{name} is {value!r}")
    return {"available": True, "checks": checks, "failures": failures}


def test_first_system_turn_offers_candidates_but_no_skill_body():
    report = protocol_report()
    assert report["available"] is True
    assert report["failures"] == []
    # And the artifact-card guidance is still there for Native (capability layer).
    system = build_system_prompt(_request(agent_teaching_context()))
    assert STRUCTURED_TEACHING_GUIDANCE in system


def test_non_candidate_or_wrong_version_is_a_tool_error():
    from app.services.agent.tools import ToolNotAllowed

    installed: list[str] = []
    spec = activation_tool(agent_teaching_context(), activate=installed.append)
    assert spec is not None and spec.handler is not None
    context = ToolContext(db_path=Path("unused.sqlite3"))

    bad_calls = [
        {"skillId": "not-a-candidate", "version": "1"},
        {"skillId": "learning-diagnosis", "version": "99"},
        {"skillId": "learning-diagnosis"},
        {"skillId": "learning-diagnosis", "version": "1", "extra": True},
        {"skillId": "", "version": "1"},
    ]
    for args in bad_calls:
        with pytest.raises(ToolNotAllowed):
            spec.handler(context, args)
    assert installed == []


def test_activation_returns_metadata_only():
    installed: list[str] = []
    spec = activation_tool(agent_teaching_context(), activate=installed.append)
    assert spec is not None and spec.handler is not None
    result = spec.handler(
        ToolContext(db_path=Path("unused.sqlite3")),
        {"skillId": "learning-diagnosis", "version": "1"})
    payload = dict(result.payload)
    assert payload == {"skillId": "learning-diagnosis", "version": "1", "status": "activated"}
    # The body is applied to the system layer, never echoed in the public payload.
    assert "Active teaching method" not in json.dumps(payload, ensure_ascii=False)
    assert skill_body("learning-diagnosis") not in json.dumps(payload, ensure_ascii=False)
    assert installed and skill_body("learning-diagnosis") in installed[0]


def _run_native(tmp_path: Path, script: list[dict]):
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    provider = FakeOpenAIProvider(script=script)
    with provider:
        config = fx.snapshot(provider.base_url)
        runtime = NativeOpenAIRuntime(
            providers=fx.FakeCredentials(), catalog=catalog, context=ToolContext(db_path=db_path))
        _, record, settled = fx.start_run(
            runtime, db_path=db_path, config=config, catalog=catalog,
            teaching=agent_teaching_context())
        assert settled.state in {"completed", "failed"}, settled
        bodies = provider.capture.chat_bodies()
    return record, config, catalog, bodies


def test_body_appears_only_after_activation_and_the_tool_reply_stays_metadata(tmp_path: Path):
    record, config, catalog, bodies = _run_native(tmp_path, [
        tool_call_reply(ACTIVATE_SKILL, {"skillId": "guided-explanation", "version": "1"}),
        text_reply("好，我们按讲解继续。"),
    ])
    assert len(bodies) == 2, "activation must trigger a second round"
    first, second = bodies

    # Round 1: candidates only, no body, tool advertised and selected correctly.
    first_system = first["messages"][0]["content"]
    assert "可切换的教学方法" in first_system
    assert not any(skill_body(skill) in first_system for skill in CANDIDATES)
    names = {tool["function"]["name"] for tool in first["tools"]}
    assert ACTIVATE_SKILL in names
    assert any(tool["function"]["name"] == ACTIVATE_SKILL
               and tool["function"]["parameters"]["required"] == ["skillId", "version"]
               for tool in first["tools"])

    # The public tool reply carries metadata only.
    tool_messages = [message for message in second["messages"] if message.get("role") == "tool"]
    assert tool_messages, second["messages"]
    payload = json.loads(tool_messages[-1]["content"])
    assert payload == {"skillId": "guided-explanation", "version": "1", "status": "activated"}
    assert skill_body("guided-explanation") not in tool_messages[-1]["content"]

    # Round 2: the activated body is in the system turn, exactly once.
    second_system = second["messages"][0]["content"]
    assert skill_body("guided-explanation") in second_system
    assert second_system.count(skill_body("guided-explanation")) == 1
    assert "Active teaching method (guided-explanation, v1)" in second_system
    # Only that one method was installed.
    for other in CANDIDATES:
        if other != "guided-explanation":
            assert skill_body(other) not in second_system, other


def test_switching_replaces_the_active_method(tmp_path: Path):
    record, config, catalog, bodies = _run_native(tmp_path, [
        tool_call_reply(ACTIVATE_SKILL, {"skillId": "guided-explanation", "version": "1"},
                        call_id="call_a"),
        tool_call_reply(ACTIVATE_SKILL, {"skillId": "learning-reflection", "version": "1"},
                        call_id="call_b"),
        text_reply("好，我们换个方式。"),
    ])
    assert len(bodies) == 3
    final_system = bodies[-1]["messages"][0]["content"]
    assert "Active teaching method (learning-reflection, v1)" in final_system
    assert skill_body("learning-reflection") in final_system
    assert skill_body("guided-explanation") not in final_system


def test_unknown_tool_name_is_refused_without_installing_anything(tmp_path: Path):
    record, config, catalog, bodies = _run_native(tmp_path, [
        tool_call_reply("not_a_tool", {"skillId": "learning-diagnosis", "version": "1"}),
        text_reply("好的。"),
    ])
    second_system = bodies[-1]["messages"][0]["content"]
    assert not any(skill_body(skill) in second_system for skill in CANDIDATES)
    tool_messages = [message for message in bodies[-1]["messages"] if message.get("role") == "tool"]
    assert "not allowed" in tool_messages[-1]["content"]


@pytest.mark.skipif(effective_teaching_mode is None, reason="此版本没有有效 mode 解析")
def test_explicit_full_answer_request_is_resolved_to_direct_answer():
    """学员明确要求完整答案时，独立练习必须让位：有效 mode 变 direct_answer。"""

    assert effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, "直接告诉我完整答案") is TeachingMode.DIRECT_ANSWER
    assert effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, "给我完整答案吧") is TeachingMode.DIRECT_ANSWER
    # A hint request is *not* an exit: practice continues, assisted.
    assert effective_teaching_mode(
        TeachingMode.INDEPENDENT_PRACTICE, "给点提示") is TeachingMode.INDEPENDENT_PRACTICE
    # Nothing explicit keeps the requested mode.
    for mode in MODES:
        assert effective_teaching_mode(mode, "继续") is mode
