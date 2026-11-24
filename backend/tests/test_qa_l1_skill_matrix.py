"""QA-COACH-EVAL-01 · L1 确定性合同层 —— Skill 兼容性（mode × skill 矩阵）。

教学层的合同只有一处所有者：``app/services/agent/teaching.py`` 的
``COMPATIBLE_SKILLS``。本文件把整张 3×4 矩阵跑一遍，只断言确定性的文本事实：

* 合法的 (mode, skill) 对：``compile_prompt`` 产出的 system 文本同时包含该 mode 的
  交互约束与该 skill 的行为约束，且 mode 拥有交互契约（顺序固定）；
* 非法的 (mode, skill) 对：``make_plan`` 在生成 prompt 之前就抛 ``ValueError``，
  绝不把不支持的组合送进模型；
* ``build_system_prompt`` 对任何输入都不抛：非法 skill 静默回落到该 mode 的默认
  skill（回落后必须是兼容对），并且回落后**不会**残留非法 skill 的文本。

这些是确定性字符串合同，不涉及模型调用。
"""

from __future__ import annotations

import pytest

from app.services.agent.prompt import (
    DEFAULT_TEACHING_SKILL_BY_MODE,
    build_system_prompt,
)
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot, RuntimeStartRequest
from app.services.agent.teaching import (
    BUILTIN_SKILLS,
    COMPATIBLE_SKILLS,
    TeachingMode,
    TeachingSkill,
    compile_prompt,
    make_plan,
)

MODES = tuple(TeachingMode)
SKILLS = tuple(BUILTIN_SKILLS)
PAIRS = [(mode, skill) for mode in MODES for skill in SKILLS]
COMPATIBLE_PAIRS = [(mode, skill) for mode, skill in PAIRS if skill in COMPATIBLE_SKILLS[mode]]
INCOMPATIBLE_PAIRS = [(mode, skill) for mode, skill in PAIRS if skill not in COMPATIBLE_SKILLS[mode]]

#: One stable fragment per mode/skill instruction. These come from
#: ``teaching.compile_prompt``; if the wording is edited, this matrix should be
#: updated in the same change (it is a contract probe, not prose).
MODE_FRAGMENT = {
    TeachingMode.DIRECT_ANSWER: "Answer the learner's question directly at the start",
    TeachingMode.GUIDED: "Advance one manageable step at a time",
    TeachingMode.INDEPENDENT_PRACTICE: "Give one meaningful retrieval task and wait",
}
SKILL_FRAGMENT = {
    TeachingSkill.LEARNING_DIAGNOSIS: "Minimum Evidence Sync",
    TeachingSkill.GUIDED_EXPLANATION: "with a concise claim, a reason",
    TeachingSkill.RETRIEVAL_PRACTICE: "Ask for unaided recall or application",
    TeachingSkill.LEARNING_REFLECTION: "Invite reflection on the learner's approach",
}


def _request(*, mode: str | None, skill: str | None) -> RuntimeStartRequest:
    teaching: dict[str, object] = {}
    if mode is not None:
        teaching["mode"] = mode
    if skill is not None:
        teaching["skill"] = skill
    return RuntimeStartRequest(
        run_id="run-skill-matrix",
        config=RuntimeConfigSnapshot(
            provider_profile_id="profile-test",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            base_url="https://api.example.invalid/v1",
            credential_ref="secret://test/current",
        ),
        user_input="什么是二分查找",
        context={"teaching": teaching} if teaching else {},
    )


def test_the_matrix_is_exhaustive_and_closed():
    """3 modes × 4 skills = 12 对，合法/非法两侧都不留洞。"""

    assert len(PAIRS) == 12 == len(set(PAIRS))
    assert set(COMPATIBLE_PAIRS) | set(INCOMPATIBLE_PAIRS) == set(PAIRS)
    assert not set(COMPATIBLE_PAIRS) & set(INCOMPATIBLE_PAIRS)
    # Every mode has at least one compatible skill and a compatible default.
    for mode in MODES:
        assert COMPATIBLE_SKILLS[mode], f"mode {mode} has no compatible skill"
        assert DEFAULT_TEACHING_SKILL_BY_MODE[mode] in COMPATIBLE_SKILLS[mode]


@pytest.mark.parametrize("mode,skill", COMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in COMPATIBLE_PAIRS])
def test_compatible_pairs_compile_into_both_constraints(mode, skill):
    prompt = compile_prompt(make_plan(
        mode=mode, skill=skill, learner_request="教我"))
    assert MODE_FRAGMENT[mode] in prompt.system
    assert SKILL_FRAGMENT[skill] in prompt.system
    # Mode owns the interaction contract: it is stated before the skill text.
    assert prompt.system.index(MODE_FRAGMENT[mode]) < prompt.system.index(SKILL_FRAGMENT[skill])
    assert f"Mode ({mode.value})" in prompt.system
    assert f"Skill ({skill.value})" in prompt.system


@pytest.mark.parametrize(
    "mode,skill", INCOMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in INCOMPATIBLE_PAIRS]
)
def test_incompatible_pairs_are_rejected_before_any_prompt(mode, skill):
    with pytest.raises(ValueError) as excinfo:
        make_plan(mode=mode, skill=skill, learner_request="教我")
    assert mode.value in str(excinfo.value) and skill.value in str(excinfo.value)


@pytest.mark.parametrize("mode", MODES, ids=[m.value for m in MODES])
def test_missing_skill_uses_the_compatible_mode_default(mode):
    prompt = build_system_prompt(_request(mode=mode.value, skill=None))
    default = DEFAULT_TEACHING_SKILL_BY_MODE[mode]
    assert SKILL_FRAGMENT[default] in prompt
    assert f"Mode ({mode.value})" in prompt


@pytest.mark.parametrize(
    "mode,skill", INCOMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in INCOMPATIBLE_PAIRS]
)
def test_incompatible_requested_skill_falls_back_and_never_reaches_the_model(mode, skill):
    """非法组合不得抛错、也不得进 prompt：回落到默认，且不残留非法 skill 文本。"""

    prompt = build_system_prompt(_request(mode=mode.value, skill=skill.value))
    default = DEFAULT_TEACHING_SKILL_BY_MODE[mode]
    assert SKILL_FRAGMENT[default] in prompt
    assert f"Skill ({default.value})" in prompt
    assert SKILL_FRAGMENT[skill] not in prompt
    assert f"Skill ({skill.value})" not in prompt


@pytest.mark.parametrize(
    "mode,skill", COMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in COMPATIBLE_PAIRS]
)
def test_system_prompt_carries_the_selected_compatible_pair(mode, skill):
    prompt = build_system_prompt(_request(mode=mode.value, skill=skill.value))
    assert MODE_FRAGMENT[mode] in prompt
    assert SKILL_FRAGMENT[skill] in prompt


def test_unknown_mode_and_skill_values_degrade_to_guided_defaults():
    """非法字面值（不是非法组合）也只能落到 guided 的默认 skill。"""

    prompt = build_system_prompt(_request(mode="not-a-mode", skill="not-a-skill"))
    assert "Mode (guided)" in prompt
    assert f"Skill ({DEFAULT_TEACHING_SKILL_BY_MODE[TeachingMode.GUIDED].value})" in prompt
