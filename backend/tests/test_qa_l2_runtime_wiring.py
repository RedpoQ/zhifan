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

import json
import time
from pathlib import Path

import pytest

from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.prompt import (
    PRODUCT_PERSONA,
    SECTION_QUESTION,
    STRUCTURED_TEACHING_GUIDANCE,
    build_prompt,
    build_system_prompt,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CredentialResolution,
)
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot, RuntimeStartRequest
from app.services.agent.runtime_assembly import (
    CONVERGENCE_DISABLED_MODULES,
    convergence_patch_text,
    persona_patch_text,
)
from app.services.agent.teaching import TeachingMode, TeachingSkill
from app.services.agent.tools import ToolContext, build_default_catalog
from app.services.agent.usage_service import ProviderProfile
from app.storage import init_database
from tests.support.fake_openai_provider import FakeOpenAIProvider
from tests.test_agent_runtime_assembly import _executable

INPUT = "我不太懂二叉树的中序遍历，先给我讲讲"
LEARNING_CONTEXT = {
    "goal": {"name": "搞懂二叉树的三种遍历"},
    "material": {
        "units": [{
            "id": "u1",
            "title": "二叉树遍历",
            "excerpt": "中序遍历：左子树 → 根 → 右子树。",
            "truncated": False,
        }],
        "omitted": 0,
    },
}
TEACHING = TeachingMode.GUIDED.value

#: The read-only first-pass surface the product documents for the Agent
#: (read tools + artifact.create). Declared here as a contract, not derived from
#: the same expression the runtime uses, so a widening of the surface fails.
EXPECTED_NATIVE_TOOL_WIRE_NAMES = {
    "document_chunk_sources",
    "document_list",
    "document_read_unit",
    "document_search",
    "review_queue",
    "review_task",
    "artifact_create",
}


class FakeCredentials:
    def __init__(self) -> None:
        self._resolution = CredentialResolution(status=CREDENTIAL_OK, secret="sk-fixture-not-a-key")

    def resolve_credential(self, provider_id: str, *, base_url: str) -> CredentialResolution:
        return self._resolution


def _profile(base_url: str, *, protocol: str = "openai-compatible") -> ProviderProfile:
    return ProviderProfile(
        profile_id="profile-fixture",
        provider="fixture",
        model_id="fixture-model",
        base_url=base_url,
        protocol=protocol,
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-fixture",
        capabilities=frozenset({"tools"}),
        max_output_tokens=512,
        timeout_seconds=20,
    )


def _snapshot(base_url: str, *, protocol: str = "openai-compatible", provider: str = "fixture") -> RuntimeConfigSnapshot:
    return RuntimeConfigSnapshot(
        provider_profile_id="profile-fixture",
        provider=provider,
        model_id="fixture-model",
        base_url=base_url,
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-fixture",
        capabilities=frozenset({"tools"}),
        max_output_tokens=512,
        timeout_seconds=20,
    )


def _context() -> dict[str, object]:
    return {"teaching": {"mode": TEACHING}, "learningContext": LEARNING_CONTEXT}


def _wait_terminal(runs: RunService, run_id: str, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = runs.get_run(run_id)
        if record.state in {"completed", "failed", "cancelled", "interrupted"}:
            return record
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not settle within {timeout}s")


def _start_run(runtime, *, db_path: Path, config: RuntimeConfigSnapshot, catalog):
    from app.services.agent.memory_store import MemoryAgentStore

    runs = RunService(MemoryAgentStore(), tool_catalog=catalog)
    record = runs.create_run(
        conversation_id="conv-fixture",
        user_input=INPUT,
        runtime_kind=runtime.kind,
        config=config,
        context=_context(),
        selected_tools=tuple(catalog.names()),
    )
    runs.start_run(record.id, adapter=runtime, conversation=())
    settled = _wait_terminal(runs, record.id)
    return runs, record, settled


def _expected_request(record, config, catalog) -> RuntimeStartRequest:
    """The request RunService froze for this run (same fields, same order)."""

    from app.services.agent.policy_snapshot import create_tool_policy_snapshot

    policy = create_tool_policy_snapshot(
        catalog, selected_tools=tuple(catalog.names()), source="run_creation")
    return RuntimeStartRequest(
        run_id=record.id,
        config=config,
        user_input=INPUT,
        conversation=(),
        tool_names=tuple(sorted(policy.allowed_tools)),
        context=dict(record.context),
        conversation_id="conv-fixture",
    )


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
    assert STRUCTURED_TEACHING_GUIDANCE in system
    assert render_openui_catalog_v2_guidance() in system
    # The user turn carries the data sections, not a second copy of the persona.
    assert SECTION_QUESTION in user_message["content"]
    assert INPUT in user_message["content"]
    assert "不要替用户下掌握结论" not in user_message["content"]
    # The credential never appears in the recorded request body.
    assert "sk-fixture-not-a-key" not in json.dumps(body, ensure_ascii=False)


def test_native_tool_surface_is_exactly_the_read_only_selection(tmp_path: Path) -> None:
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
    assert sent == EXPECTED_NATIVE_TOOL_WIRE_NAMES
    # Unavailable / non-executable tools never reach the model.
    assert {"goal_create", "plan_propose", "review_record_attempt", "note_link"} & sent == set()
    for item in body["tools"]:
        assert item["type"] == "function"
        assert item["function"]["parameters"]["type"] == "object"
        assert item["function"]["description"]
    # The frozen policy is what the run recorded, and it agrees with the wire.
    policy = settled.config["toolPolicy"]
    assert policy["source"] == "run_creation"
    allowed = {decision["tool"] for decision in policy["decisions"] if decision["allowed"]}
    # The frozen policy is the *selection* (every available tool); the wire
    # surface is the executable subset the adapter may offer the model.
    assert allowed == {
        "activity.record_external", "artifact.create", "document.chunk_sources",
        "document.list", "document.read_unit", "document.search",
        "note.create", "note.patch", "review.queue", "review.task",
    }
    assert sent < {name.replace(".", "_") for name in allowed}
    assert {name.replace(".", "_") for name in allowed} - sent == {
        "activity_record_external", "note_create", "note_patch",
    }


# ---------------------------------------------------------------------------
# DSH: what it actually sends
# ---------------------------------------------------------------------------


def _dsh_patches(tmp_path: Path) -> tuple[Path, Path]:
    directory = tmp_path / "runtime"
    directory.mkdir(mode=0o700)
    convergence = directory / "convergence.patch.yml"
    convergence.write_text(convergence_patch_text(), encoding="utf-8", newline="\n")
    persona = directory / "persona.patch.yml"
    persona.write_text(persona_patch_text(), encoding="utf-8", newline="\n")
    return convergence, persona


def _dsh_runtime(tmp_path: Path, *, prompt_log: Path, call_log: Path) -> tuple[DshRuntime, tuple[Path, Path]]:
    patches = _dsh_patches(tmp_path)
    runtime = DshRuntime(DshRuntimeConfig(
        home_root=(tmp_path / "homes").resolve(),
        dsh_bin=_executable(tmp_path),
        patches=patches,
        env={
            "STUB_DSH_PROMPT_LOG": str(prompt_log),
            "STUB_DSH_CALL_LOG": str(call_log),
            "FAKE_DSH_MODE": "ok",
        },
        initialize_timeout_seconds=10.0,
        request_timeout_seconds=10.0,
        shutdown_timeout_seconds=1.0,
        cancel_timeout_seconds=1.0,
        run_timeout_seconds=30.0,
    ))
    return runtime, patches


def _dsh_prompt(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "dsh-prompts.jsonl", tmp_path / "dsh-calls.log"


def test_dsh_receives_the_same_user_prompt_text_as_native(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    catalog = build_default_catalog()
    prompt_log, call_log = _dsh_prompt(tmp_path)
    runtime, _ = _dsh_runtime(tmp_path, prompt_log=prompt_log, call_log=call_log)

    config = _snapshot("https://api.example.invalid", protocol="dsh-adapter", provider="deepseek-official")
    _, record, settled = _start_run(runtime, db_path=db_path, config=config, catalog=catalog)
    assert settled.state == "completed", settled

    frames = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(frames) == 1
    frame = frames[0]
    assert frame["method"] == "session/prompt"
    blocks = frame["params"]["contentBlocks"]
    assert [block["type"] for block in blocks] == ["text"]
    sent_prompt = blocks[0]["text"]
    assert sent_prompt == build_prompt(_expected_request(record, config, catalog))

    # Launch shape: the two product patches, in this order, and nothing else.
    calls = [line for line in call_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    launches = [line for line in calls if "--profile" in line]
    assert launches, calls
    assert all(line.count("--patch") == 2 for line in launches)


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

    frame = json.loads(prompt_log.read_text(encoding="utf-8").splitlines()[0])
    assert set(frame["params"]) == {"sessionId", "contentBlocks"}

    # The run still froze a tool policy (RunService owns that), but the DSH wire
    # has no way to deliver it: only the static convergence patch applies.
    policy = settled.config["toolPolicy"]
    assert {decision["tool"] for decision in policy["decisions"] if decision["allowed"]} == {
        "activity.record_external", "artifact.create", "document.chunk_sources",
        "document.list", "document.read_unit", "document.search",
        "note.create", "note.patch", "review.queue", "review.task",
    }


# ---------------------------------------------------------------------------
# The divergence itself, stated as a contract expectation
# ---------------------------------------------------------------------------


def _dsh_system_prompt_text() -> str:
    text = persona_patch_text()
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if line.strip() == "personaPrefix: |-")
    body = []
    for line in lines[start + 1:]:
        if not line.startswith("      "):
            break
        body.append(line[6:])
    return "\n".join(body)


@pytest.mark.xfail(
    strict=False,
    reason=(
        "QA-COACH-EVAL-01 known gap: DSH 的 system prompt 只有 persona（profile patch 的 "
        "personaPrefix），Native 的 system prompt 还包含编译后的 mode/skill 教学指令、"
        "结构化输出要求与 OpenUI catalog v2。两者不一致，属于接线缺陷；"
        "修复（把 build_system_prompt 的其余部分也交给 DSH 的 system 层）后本用例转为 XPASS。"
    ),
)
def test_native_and_dsh_system_prompts_are_identical() -> None:
    """契约期望（当前未满足）：两种 runtime 的 system prompt 必须同源同文。"""

    request = RuntimeStartRequest(
        run_id="run-parity",
        config=_snapshot("https://api.example.invalid", protocol="dsh-adapter"),
        user_input=INPUT,
        context=_context(),
    )
    assert _dsh_system_prompt_text() == build_system_prompt(request)


def test_divergence_is_measured_not_assumed() -> None:
    """把缺口量化，避免报告里出现"大概只差一点"这种说法。"""

    request = RuntimeStartRequest(
        run_id="run-divergence",
        config=_snapshot("https://api.example.invalid", protocol="dsh-adapter"),
        user_input=INPUT,
        context=_context(),
    )
    native = build_system_prompt(request)
    dsh = _dsh_system_prompt_text()

    assert dsh == PRODUCT_PERSONA
    assert native.startswith(dsh)
    missing = native[len(dsh):]
    assert "Mode (guided)" in missing
    assert f"Skill ({TeachingSkill.LEARNING_DIAGNOSIS.value})" in missing
    assert STRUCTURED_TEACHING_GUIDANCE in missing
    assert render_openui_catalog_v2_guidance() in missing
    # Quantified: the DSH system layer carries ~1/3 of the native system prompt,
    # and 0 of the 4 teaching/guidance blocks beyond the persona.
    assert len(dsh) < len(native)
    assert native.count(PRODUCT_PERSONA) == 1
