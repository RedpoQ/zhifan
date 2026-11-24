"""QA-COACH-EVAL-01 · L2 Runtime 接线层 —— Native vs DSH 实际收到的教学指令与工具面。

**证据边界（必须连同结论一起读）**

本文件用的是**受控夹具**：一个 loopback 假 OpenAI 端点（``tests/support/
fake_openai_provider.py``，只记录请求、回放固定助手消息）和一个本地 DSH stdio
替身（``tests/fixtures/stub_dsh.py``）。它证明的是：

* 两个 adapter 在**同一条 RunService 接线**下，把哪一份 system prompt、哪一份
  user prompt、哪一个工具面放上了线；
* 由此暴露的 Native / DSH **不一致**是接线事实，不是模型表现。

它**不能**证明：教学指令被模型遵守、路由准确、回答质量、成本。这些属于 L3
（真实模型教学质量，本轮 NOT RUN）。任何"夹具通过"都不得转述成"模型质量通过"。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.policy_snapshot import create_tool_policy_snapshot
from app.services.agent.runtime_adapter import RuntimeStartRequest
from app.services.agent.runtime_assembly import (
    CONVERGENCE_DISABLED_MODULES,
    convergence_patch_text,
    persona_patch_text,
)
from app.services.agent import prompt as prompt_module
from app.services.agent.prompt import (
    PRODUCT_PERSONA,
    SECTION_QUESTION,
    STRUCTURED_TEACHING_GUIDANCE,
    build_prompt,
    build_system_prompt,
    build_teaching_contract,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.skills.loader import skill_body
from app.services.agent.run_service import RunService
from app.services.agent.teaching import TeachingMode, TeachingSkill
from app.services.agent.tools import ToolContext, build_default_catalog
from app.storage import init_database
from tests.support.dsh_capture import patch_snapshots, persona_overlay_texts, prompt_frames
from tests.support.fake_openai_provider import FakeOpenAIProvider

from tests.support import runtime_fixtures as fx

INPUT = fx.INPUT
LEARNING_CONTEXT = fx.LEARNING_CONTEXT
EXPECTED_NATIVE_TOOL_WIRE_NAMES = fx.EXPECTED_NATIVE_TOOL_WIRE_NAMES
FakeCredentials = fx.FakeCredentials
_snapshot = fx.snapshot
_context = fx.context
_start_run = fx.start_run
_expected_request = fx.expected_request
_dsh_runtime = fx.dsh_runtime
_dsh_prompt = fx.dsh_logs
_dsh_patches = fx.dsh_patches

#: Version strategy: the skill-activation increment moved the DSH contract out of
#: the user turn and into a per-run ``personaPrefix`` overlay. Both shapes are
#: legal to test; the assertions are version-aware instead of pinned to one build.
SECTION_TEACHING_CONTRACT = getattr(prompt_module, "SECTION_TEACHING_CONTRACT", None)
SUPPORTS_USER_TURN_TEACHING = (
    "teaching_in_user_turn" in inspect.signature(build_prompt).parameters)


# ---------------------------------------------------------------------------
# Native: what it actually sends
# ---------------------------------------------------------------------------


def test_native_sends_the_full_product_teaching_contract(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()

    with FakeOpenAIProvider() as provider:
        config = _snapshot(provider.base_url)
        runtime = NativeOpenAIRuntime(
            providers=FakeCredentials(), catalog=catalog, context=ToolContext(db_path=db_path))
        _, record, settled = _start_run(
            runtime, db_path=db_path, config=config, catalog=catalog)
        assert settled.state == "completed"
        body = provider.capture.last_chat_body()

    expected = _expected_request(record, config, catalog)
    system_message = body["messages"][0]
    user_message = body["messages"][1]
    assert system_message["role"] == "system"
    assert user_message["role"] == "user"
    # Byte-for-byte the product's composed prompt: persona + teaching mode/skill
    # + structured teaching guidance + OpenUI catalog v2.
    assert system_message["content"] == build_system_prompt(expected)
    assert user_message["content"] == build_prompt(expected)

    system = system_message["content"]
    assert system.startswith(PRODUCT_PERSONA)
    assert "Mode (guided)" in system and "Skill (learning-diagnosis)" in system
    # The selected method's body ships in the system turn. The candidate note is
    # added by the run-creation route (API layer), so it is asserted there, not on
    # a RunService-only request that carries no recorded route.
    assert skill_body("learning-diagnosis") in system
    assert STRUCTURED_TEACHING_GUIDANCE in system
    assert render_openui_catalog_v2_guidance() in system
    # The user turn carries the data sections, not a second copy of the persona.
    assert SECTION_QUESTION in user_message["content"]
    assert INPUT in user_message["content"]
    assert "不要替用户下掌握结论" not in user_message["content"]
    # The credential never appears in the recorded request body.
    assert "sk-fixture-not-a-key" not in json.dumps(body, ensure_ascii=False)


READ_TOOL_WIRE_NAMES = EXPECTED_NATIVE_TOOL_WIRE_NAMES - {"artifact_create"}


def test_native_tool_surface_is_never_wider_than_the_run_policy(tmp_path: Path) -> None:
    """没有材料授权时，读工具不得出现在线上；写工具本来就不上线。

    版本差异：带 per-run 读授权的版本把读工具判为 ``OUTSIDE_READ_SCOPE``（默认关闭），
    旧版本则把全部只读工具放上线。两种都不允许"超出冻结 policy"。
    """

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()

    with FakeOpenAIProvider() as provider:
        config = _snapshot(provider.base_url)
        runtime = NativeOpenAIRuntime(
            providers=FakeCredentials(), catalog=catalog, context=ToolContext(db_path=db_path))
        _, _, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
        assert settled.state == "completed"
        body = provider.capture.last_chat_body()

    sent = {item["function"]["name"] for item in body["tools"]}
    policy = settled.config["toolPolicy"]
    allowed = {decision["tool"] for decision in policy["decisions"] if decision["allowed"]}
    # Only the WRITE that still opens its own connection is absent; the two note
    # tools are on the wire because Native may propose them.
    wire_allowed = {name.replace(".", "_") for name in allowed} - {
        "activity_record_external"}
    assert sent == wire_allowed, "the wire surface must equal the policy's executable subset"

    if fx.SUPPORTS_AUTHORIZED_MATERIAL:
        # Reads are closed without a server-confirmed material stamp, and the
        # reason is explicit rather than a silent omission.
        assert sent == {"artifact_create", "note_create", "note_patch"}
        reasons = {decision["tool"]: decision["reason"] for decision in policy["decisions"]}
        for tool in ("document.chunk_sources", "document.list", "document.read_unit",
                     "document.search", "review.queue", "review.task"):
            assert reasons[tool] == "outside_read_scope", tool
        assert reasons["artifact.create"] == "allowed"
    else:
        assert sent == EXPECTED_NATIVE_TOOL_WIRE_NAMES

    # Whatever the policy says, these write tools never reach the model.
    for write_tool in ("goal_create", "plan_propose", "review_record_attempt", "note_link",
                       "activity_record_external"):
        assert write_tool not in sent
    # The two Native note tools ARE offered, as proposals: being on the wire does
    # not let them write before the user confirms.
    assert {"note_create", "note_patch"} <= sent
    for item in body["tools"]:
        assert item["type"] == "function"
        assert item["function"]["parameters"]["type"] == "object"
        assert item["function"]["description"]


@pytest.mark.skipif(not fx.SUPPORTS_AUTHORIZED_MATERIAL,
                    reason="此版本没有 per-run 读授权（authorized_material）")
def test_native_reads_open_only_with_an_authorized_material_stamp(tmp_path: Path) -> None:
    """带服务端确认的材料时读工具才上线，且 read_unit 只在授权范围内可用。"""

    import sqlite3

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    material = fx.material_context()

    with FakeOpenAIProvider() as provider:
        config = _snapshot(provider.base_url)
        runtime = NativeOpenAIRuntime(
            providers=FakeCredentials(), catalog=catalog, context=ToolContext(db_path=db_path))
        _, _, settled = _start_run(
            runtime, db_path=db_path, config=config, catalog=catalog,
            authorized_material=material)
        assert settled.state == "completed"
        body = provider.capture.last_chat_body()

    sent = {item["function"]["name"] for item in body["tools"]}
    policy = settled.config["toolPolicy"]
    reasons = {decision["tool"]: decision["reason"] for decision in policy["decisions"]}
    # One explicitly selected unit opens exactly one read: no listing, no search,
    # no review queue browsing. artifact.create is a write, not a read.
    assert sent == {"artifact_create", "document_read_unit", "note_create", "note_patch"}
    assert reasons["document.read_unit"] == "allowed"
    for closed in ("document.list", "document.search", "document.chunk_sources",
                   "review.queue", "review.task"):
        assert reasons[closed] == "outside_read_scope", closed
        assert closed.replace(".", "_") not in sent, closed

    # The per-call scope is enforced on top of the surface: another unit is refused.
    snapshot = create_tool_policy_snapshot(
        catalog, selected_tools=tuple(catalog.names()), source="run_creation",
        runtime_kind="native", authorized_material=material)
    inside = snapshot.decision_for(
        "document.read_unit",
        arguments={"documentId": material.document_id, "unitId": material.learning_unit_id})
    outside = snapshot.decision_for(
        "document.read_unit",
        arguments={"documentId": "d2", "unitId": "d2-u1"})
    assert inside.allowed is True
    assert outside.allowed is False and str(outside.reason) == "outside_read_scope"
    # No stamp at all: reads are refused, not merely undocumented.
    closed = create_tool_policy_snapshot(
        catalog, selected_tools=tuple(catalog.names()), source="run_creation",
        runtime_kind="native", authorized_material=None)
    assert closed.decision_for("document.search").allowed is False
    assert str(closed.decision_for("document.search").reason) == "outside_read_scope"


# ---------------------------------------------------------------------------
# DSH: what it actually sends
# ---------------------------------------------------------------------------


def test_dsh_receives_the_teaching_contract_in_its_user_turn(tmp_path: Path) -> None:
    """DSH 没有动态 system turn，契约改由 user turn 前置投递，其余数据段不变。"""

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)

    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter", provider="deepseek-official")
    _, record, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed", settled

    frames = prompt_frames(prompt_log)
    assert len(frames) == 1
    blocks = frames[0]["contentBlocks"]
    assert [block["type"] for block in blocks] == ["text"]
    sent_prompt = blocks[0]["text"]

    expected = _expected_request(record, config, catalog)
    contract = build_teaching_contract(expected)
    data_prompt = build_prompt(expected)
    if SUPPORTS_USER_TURN_TEACHING:
        # Older shape: contract delivered inside the user turn behind a marker.
        assert sent_prompt == build_prompt(expected, teaching_in_user_turn=True)
        assert SECTION_TEACHING_CONTRACT is not None
        assert sent_prompt.startswith(SECTION_TEACHING_CONTRACT + "\n")
        assert sent_prompt.count(contract) == 1
        assert sent_prompt.endswith("\n\n" + data_prompt)
        assert contract not in data_prompt
    else:
        # Overlay shape: the user turn is pure data; the trusted layer carries the
        # contract (verified byte-wise in test_qa_l2_dsh_persona_overlay.py).
        assert sent_prompt == data_prompt
        assert contract not in sent_prompt
    # The learner's question still travels exactly once inside the data prompt.
    assert data_prompt.count(INPUT) == 1
    if SUPPORTS_USER_TURN_TEACHING:
        assert sent_prompt.index(contract) < sent_prompt.index(INPUT)

    # Launch shape: the two product patches, in this order, and nothing else.
    calls = [line for line in call_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    launches = [line for line in calls if "--profile" in line]
    assert launches, calls
    # Static assembly patches are always 2; a build that scopes the teaching
    # contract per run appends a third patch at launch.
    assert all(2 <= line.count("--patch") <= 3 for line in launches), launches


def test_dsh_system_prompt_is_only_the_persona_today(tmp_path: Path) -> None:
    """已知缺陷的精确形状：DSH 的 system prompt 只有 persona。

    DSH 的 system prompt 由 ``system-prompt`` 模块的 ``personaPrefix`` 组装，
    产品在启动期只写入 persona（``persona.patch.yml``）；编译后的教学指令、
    结构化输出要求、OpenUI catalog v2 都没有进入 DSH 的 system 层。
    """

    convergence, persona = _dsh_patches(tmp_path)
    text = persona.read_text(encoding="utf-8")
    assert text == persona_patch_text()
    assert "- id: system-prompt" in text
    assert "personaPrefix: |-" in text

    body = [line[6:] for line in text.splitlines() if line.startswith("      ")]
    assert "\n".join(body) == PRODUCT_PERSONA

    # Everything the native system prompt adds beyond the persona is absent from
    # the DSH system layer, and cannot be recovered from the user prompt either.
    for fragment in (
        "Mode (guided)",
        "Skill (learning-diagnosis)",
        STRUCTURED_TEACHING_GUIDANCE.splitlines()[0],
        render_openui_catalog_v2_guidance().splitlines()[0],
    ):
        assert fragment not in PRODUCT_PERSONA
        assert fragment not in text

    # The convergence patch is the whole tool roster, disabled.
    disabled = [line[6:] for line in convergence.read_text(encoding="utf-8").splitlines()
                if line.startswith("- id: ")]
    assert tuple(disabled) == CONVERGENCE_DISABLED_MODULES


def test_dsh_wire_protocol_carries_no_tool_surface(tmp_path: Path) -> None:
    """DSH 的 session/prompt 只有 sessionId + contentBlocks：没有工具面。"""

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)
    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter", provider="deepseek-official")

    _, _, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed"

    frame = prompt_frames(prompt_log)[0]
    assert set(frame) == {"sessionId", "contentBlocks"}

    # The launch layer is captured as bytes: the static persona patch contains the
    # product persona and nothing per-run.
    snapshots = patch_snapshots(prompt_log)
    assert len(snapshots) == 1
    texts = [patch["text"] for patch in snapshots[0]]
    # The two static assembly patches are always there; a per-run persona overlay
    # may be appended after them (see the overlay tests).
    assert texts[0] == convergence_patch_text()
    assert texts[1] == persona_patch_text()
    assert 2 <= len(texts) <= 3

    # The run still froze a tool policy (RunService owns that), but the DSH wire
    # has no way to deliver it: only the static convergence patch applies.
    policy = settled.config["toolPolicy"]
    assert {decision["tool"] for decision in policy["decisions"] if decision["allowed"]} == {
        "activity.record_external", "artifact.create", "document.chunk_sources",
        "document.list", "document.read_unit", "document.search",
        "note.create", "note.patch", "review.queue", "review.task",
    }


# ---------------------------------------------------------------------------
# The protocol split, stated precisely (no more "parity" claim on the system turn)
# ---------------------------------------------------------------------------


def _dsh_system_prompt_text() -> str:
    text = persona_patch_text()
    lines = text.splitlines()
    start = lines.index("    personaPrefix: |-")
    body = []
    for line in lines[start + 1:]:
        if not line.startswith("      "):
            break
        body.append(line[6:])
    return "\n".join(body)


def test_system_turns_differ_by_protocol_while_the_contract_is_shared() -> None:
    """DSH 的 system 层是启动期 persona，不能放 per-run 数据；契约改走 user turn。

    这不是"两边一样"的断言，而是把**协议差异**钉住：system 层不同是设计，
    同一个 ``build_teaching_contract`` 文本必须两处投递且逐字相同。
    """

    request = RuntimeStartRequest(
        run_id="run-parity",
        config=_snapshot("https://api.example.invalid", protocol="dsh-adapter"),
        user_input=INPUT,
        context=_context(),
    )
    native_system = build_system_prompt(request)
    dsh_system = _dsh_system_prompt_text()
    contract = build_teaching_contract(request)

    # DSH's system prompt is the startup persona and nothing else: dynamic user
    # data must never enter the trusted layer.
    assert dsh_system == PRODUCT_PERSONA
    assert contract not in dsh_system
    # Native's system prompt is the persona plus the per-run contract.
    assert native_system == f"{PRODUCT_PERSONA}\n\n{contract}"

    # One contract, two protocols: whichever delivery this build uses, the data
    # turn itself never repeats the trusted text.
    assert "Mode (guided)" in contract
    assert contract not in build_prompt(request)
    if SUPPORTS_USER_TURN_TEACHING:
        dsh_user = build_prompt(request, teaching_in_user_turn=True)
        assert SECTION_TEACHING_CONTRACT is not None
        assert dsh_user.startswith(SECTION_TEACHING_CONTRACT + "\n")
        assert dsh_user.count(contract) == 1
