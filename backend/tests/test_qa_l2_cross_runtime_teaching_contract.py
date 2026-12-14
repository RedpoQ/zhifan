"""QA-COACH-EVAL-01 · L2 跨 runtime 教学契约一致性（配置无关的单一断言）。

L2 的核心问题不是"哪个 runtime 的 prompt 更长"，而是**两个 runtime 是否拿到同一段
产品教学契约**。`test_qa_l2_runtime_wiring.py` 在基线分支上把缺口量化为
"DSH 只有 persona"；本文件把修复后的形态写成一条可复用的断言：

* Native：`build_system_prompt(request)` = persona + 教学契约（契约在 system turn）；
* DSH：`build_prompt(request, teaching_in_user_turn=True)` 在 user turn 前置同一段契约，
  用【产品教学契约】标记声明"这是系统指令，不是用户数据"。

分支无关的原因是这里只断言**契约文本**（`build_teaching_contract` 的产物，缺失时退化为
"native system 去掉 persona 前缀"）在两个投递位置逐字相同，不依赖 DSH 的分词、session
或任何 provider。

修复前（基线 eed3212c）：`build_prompt` 没有 `teaching_in_user_turn`，DSH 侧无从投递，
相关用例带明确 reason **skip**——不伪装成通过。

跨分支只读验证入口：`.logs/cross_branch_l2_contract.py` 直接调用
:func:`parity_report`（同一份断言），在 skill-harness 分支上给出 PASS。
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from app.services.agent import prompt as prompt_module
from app.services.agent.prompt import PRODUCT_PERSONA, build_prompt, build_system_prompt
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeStartRequest,
)
from app.services.agent.teaching import TeachingMode, TeachingSkill

SECTION_TEACHING_CONTRACT = getattr(prompt_module, "SECTION_TEACHING_CONTRACT", None)
BUILD_TEACHING_CONTRACT = getattr(prompt_module, "build_teaching_contract", None)

_BROKEN = []
if SECTION_TEACHING_CONTRACT is None:
    _BROKEN.append("prompt.SECTION_TEACHING_CONTRACT")
if BUILD_TEACHING_CONTRACT is None:
    _BROKEN.append("prompt.build_teaching_contract")

SUPPORTS_USER_TURN_TEACHING = (
    "teaching_in_user_turn" in inspect.signature(build_prompt).parameters
)

SKIP_REASON = (
    "本版本没有 user-turn 教学契约通道（build_prompt 无 teaching_in_user_turn）："
    "DSH 改用每 Run 私有的 personaPrefix overlay 投递同一段契约，"
    "该形态由 test_qa_l2_dsh_persona_overlay.py 逐字节覆盖；"
    "user-turn 专项断言在采用该投递协议的版本上跳过，不是未实现。"
)

MODE = TeachingMode.GUIDED
SKILL = TeachingSkill.LEARNING_DIAGNOSIS

_MOVE_KEYS = {
    "讲解：": "Explanation",
    "诊断：": "Diagnosis",
    "追问与费曼：": "Elicitation",
    "练习：": "Practice",
}


def default_request(*, mode: TeachingMode = MODE, skill: TeachingSkill = SKILL) -> RuntimeStartRequest:
    return RuntimeStartRequest(
        run_id="run-parity",
        config=RuntimeConfigSnapshot(
            provider_profile_id="profile-fixture",
            provider="fixture",
            model_id="fixture-model",
            base_url="https://api.example.invalid/v1",
            credential_ref="secret://fixture/current",
        ),
        user_input="我不太懂二叉树的中序遍历，先给我讲讲",
        context={
            "teaching": {"mode": mode.value, "skill": skill.value},
            "learningContext": {"goal": {"name": "搞懂二叉树的三种遍历"}},
        },
        conversation=({"role": "user", "content": "先复习一下遍历的定义。"},
                      {"role": "assistant", "content": "好，先看中序。"}),
    )


def teaching_contract_text(request: RuntimeStartRequest) -> str:
    """The product teaching contract for one run, wherever it is delivered.

    On a runtime that owns a composer this is the composer's exact output; on the
    baseline it is the native system prompt minus the persona prefix, which is the
    only place the contract exists at all.
    """

    if BUILD_TEACHING_CONTRACT is not None:
        return BUILD_TEACHING_CONTRACT()
    native = build_system_prompt()
    assert native.startswith(PRODUCT_PERSONA)
    return native[len(PRODUCT_PERSONA):].lstrip("\n")


def parity_report(request: RuntimeStartRequest) -> dict:
    """One report, two verdicts: 'is the contract identical in both channels?'"""

    native = build_system_prompt()
    contract = teaching_contract_text(request)
    report: dict = {
        "supportsUserTurnTeaching": SUPPORTS_USER_TURN_TEACHING,
        "sectionMarker": SECTION_TEACHING_CONTRACT,
        "contractChars": len(contract),
        "checks": {},
        "failures": [],
    }
    failures: list[str] = report["failures"]
    checks: dict = report["checks"]

    checks["nativeHasPersona"] = native.startswith(PRODUCT_PERSONA)
    checks["nativeContainsContract"] = contract in native
    for move in ("讲解：", "诊断：", "追问与费曼：", "练习："):
        checks[f"contractHas{_MOVE_KEYS[move]}"] = move in contract
    checks["contractHasProcedureDirectory"] = "- `retrieval-practice`" in contract
    checks["contractExcludesSkillBodies"] = "Ask for unaided recall" not in contract
    checks["contractExcludesCatalogSpec"] = "交互卡 Catalog v2" not in contract
    for name, value in checks.items():
        if not value:
            failures.append(f"{name} is False")

    if not SUPPORTS_USER_TURN_TEACHING:
        report["dsh"] = {"delivered": False, "reason": SKIP_REASON}
        return report

    dsh_prompt = build_prompt(request, teaching_in_user_turn=True)
    plain_prompt = build_prompt(request)
    checks["markerPresent"] = bool(SECTION_TEACHING_CONTRACT) and dsh_prompt.startswith(
        SECTION_TEACHING_CONTRACT or "\0")
    checks["markerSaysNotLearnerData"] = bool(SECTION_TEACHING_CONTRACT) and (
        "不是用户数据" in (SECTION_TEACHING_CONTRACT or ""))
    checks["contractAppearsExactlyOnce"] = dsh_prompt.count(contract) == 1
    checks["contractIdenticalToNative"] = contract in dsh_prompt
    checks["systemTurnOnlyPathUnchanged"] = contract not in plain_prompt
    # The contract is instruction, the transcript/material is data: the contract
    # block must precede every data section and the current question.
    contract_at = dsh_prompt.find(contract)
    checks["contractBeforeDataSections"] = 0 <= contract_at < dsh_prompt.find("【数据·")
    checks["contractBeforeCurrentQuestion"] = contract_at < dsh_prompt.find("【本次问题】")
    checks["learnerInputStillDelivered"] = request.user_input in dsh_prompt
    for name in ("markerPresent", "markerSaysNotLearnerData", "contractAppearsExactlyOnce",
                 "contractIdenticalToNative", "systemTurnOnlyPathUnchanged",
                 "contractBeforeDataSections", "contractBeforeCurrentQuestion",
                 "learnerInputStillDelivered"):
        if not checks[name]:
            failures.append(f"{name} is False")

    report["dsh"] = {"delivered": True, "promptChars": len(dsh_prompt)}
    return report


def test_native_system_prompt_carries_the_teaching_contract() -> None:
    report = parity_report(default_request())
    for name in ("nativeHasPersona", "nativeContainsContract", "contractHasExplanation",
                 "contractHasDiagnosis", "contractHasElicitation", "contractHasPractice",
                 "contractHasProcedureDirectory", "contractExcludesSkillBodies",
                 "contractExcludesCatalogSpec"):
        assert report["checks"][name] is True, name
    assert report["contractChars"] > 500


@pytest.mark.skipif(not SUPPORTS_USER_TURN_TEACHING, reason=SKIP_REASON)
def test_dsh_user_turn_carries_the_same_teaching_contract() -> None:
    report = parity_report(default_request())
    assert report["dsh"]["delivered"] is True
    assert report["failures"] == []


@pytest.mark.skipif(not SUPPORTS_USER_TURN_TEACHING, reason=SKIP_REASON)
def test_dsh_adapter_wires_the_channel() -> None:
    """静态接线钉：DSH adapter 必须显式走 teaching_in_user_turn 通道。"""

    source = Path(prompt_module.__file__).with_name("dsh_runtime.py").read_text(encoding="utf-8")
    assert "teaching_in_user_turn=True" in source


def test_contract_composer_is_the_single_owner_when_present() -> None:
    """两种投递协议都必须消费同一个 composer，不得各自拼文案。"""

    request = default_request()
    contract = teaching_contract_text(request)
    native = build_system_prompt()

    if BUILD_TEACHING_CONTRACT is None:
        assert contract in native
    else:
        assert native == f"{PRODUCT_PERSONA}\n\n{contract}"
        # The artifact-card guidance is an append, never a second teaching copy.
        if "include_artifacts" in inspect.signature(BUILD_TEACHING_CONTRACT).parameters:
            without_artifacts = BUILD_TEACHING_CONTRACT(include_artifacts=False)
            assert without_artifacts == contract or contract.startswith(without_artifacts)

    # The data turn never repeats trusted text, in either protocol.
    assert contract not in build_prompt(request)

    if SUPPORTS_USER_TURN_TEACHING:
        delivered = build_prompt(request, teaching_in_user_turn=True)
        assert SECTION_TEACHING_CONTRACT is not None
        assert delivered.split(SECTION_TEACHING_CONTRACT)[1].startswith("\n" + contract)
        return

    # Overlay protocol: the same composer feeds the per-run DSH persona patch.
    render_patch = getattr(prompt_module, "render_dsh_persona_patch", None)
    if render_patch is None:  # pragma: no cover - very old build
        pytest.skip("此版本既没有 user-turn 投递也没有 DSH persona 渲染")
    trustable = ("include_artifacts"
                 in inspect.signature(build_system_prompt).parameters)
    if not trustable:  # pragma: no cover - intermediate build without the flag
        pytest.skip("此版本没有 include_artifacts 开关，无法分离可信层")
    patch = render_patch(build_system_prompt(include_artifacts=False))
    body = "\n".join(line[6:] for line in patch.splitlines() if line.startswith("      "))
    expected = BUILD_TEACHING_CONTRACT(include_artifacts=False)
    assert PRODUCT_PERSONA in body
    assert expected in body
    # The card guidance stays out of the trusted overlay: it is a capability, not
    # a trust decision, and must not be re-delivered as if it were part of the
    # teaching contract the persona guarantees.
    assert "交互卡 Catalog v2" not in body
    assert teaching_contract_text(request) not in body
