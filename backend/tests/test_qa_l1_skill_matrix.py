"""QA-COACH-EVAL-01/02 · L1 确定性合同层 —— Skill 兼容性与正文所有权（mode × skill）。

生产已把教学文案拆成三处**唯一所有者**，本文件按这三处断言，不复制文本：

* `app.services.agent.teaching.MODE_INSTRUCTIONS`（mode 的交互契约在代码里）；
* `app.services.agent.skills/*.md`（skill 正文，经 `skills.loader.skill_body`）；
* `app.services.agent.skills.catalog`（id/version/summary/适用与排除条件）。

断言的都是确定性事实：合法对编译出 mode 约束 + 该 skill 的**正文**；非法对在生成
prompt 前抛错；`build_system_prompt` 只输出常驻契约（persona + 日常教学契约 + 重型
规程目录），既不随 mode/skill/route 变化，也不含任何一份 skill 正文 - 日常教学不再需要
先加载技能（#758）。不涉及任何模型调用。
"""

from __future__ import annotations

import inspect

import pytest

from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    PRODUCT_PERSONA,
    build_system_prompt,
)
from app.services.agent.skills.catalog import CATALOG, SKILL_SPECS
from app.services.agent.skills.loader import skill_body
from app.services.agent.teaching import (
    BUILTIN_SKILLS,
    COMPATIBLE_SKILLS,
    TeachingMode,
    TeachingSkill,
    compile_prompt,
    make_plan,
    mode_instruction,
)

MODES = tuple(TeachingMode)
SKILLS = tuple(BUILTIN_SKILLS)
PAIRS = [(mode, skill) for mode in MODES for skill in SKILLS]
COMPATIBLE_PAIRS = [(mode, skill) for mode, skill in PAIRS if skill in COMPATIBLE_SKILLS[mode]]
INCOMPATIBLE_PAIRS = [(mode, skill) for mode, skill in PAIRS if skill not in COMPATIBLE_SKILLS[mode]]

MODE_FRAGMENT = {mode: mode_instruction(mode) for mode in MODES}
SKILL_BODY = {skill: skill_body(skill.value) for skill in SKILLS}
SKILL_SUMMARY = {skill: CATALOG[skill.value].summary for skill in SKILLS}


# ---------------------------------------------------------------------------
# Catalog / body ownership
# ---------------------------------------------------------------------------


def test_every_builtin_skill_has_a_versioned_in_package_body():
    """正文只能来自随包发布的文件，且 catalog 与枚举一一对应。"""

    assert {spec.id for spec in SKILL_SPECS} == {skill.value for skill in SKILLS}
    assert set(CATALOG) == {skill.value for skill in SKILLS}
    for skill in SKILLS:
        spec = CATALOG[skill.value]
        assert spec.version.isdigit() or spec.version, skill
        assert spec.summary.strip() and "\n" not in spec.summary, skill
        body = SKILL_BODY[skill]
        assert body.strip(), skill
        # The body is prose, not metadata: it must be longer than its one-liner.
        assert len(body) > len(spec.summary), skill


def test_the_matrix_is_exhaustive_and_closed():
    """3 modes × 4 skills = 12 对，合法/非法两侧都不留洞。"""

    assert len(PAIRS) == 12 == len(set(PAIRS))
    assert set(COMPATIBLE_PAIRS) | set(INCOMPATIBLE_PAIRS) == set(PAIRS)
    assert not set(COMPATIBLE_PAIRS) & set(INCOMPATIBLE_PAIRS)
    for mode in MODES:
        assert COMPATIBLE_SKILLS[mode], f"mode {mode} has no compatible skill"


# ---------------------------------------------------------------------------
# Compatible pairs: mode contract + that skill's body
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode,skill", COMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in COMPATIBLE_PAIRS])
def test_compatible_pairs_compile_into_mode_plus_skill_body(mode, skill):
    prompt = compile_prompt(make_plan(mode=mode, skill=skill, learner_request="教我"))
    assert MODE_FRAGMENT[mode] in prompt.system
    assert SKILL_BODY[skill] in prompt.system
    # Mode owns the interaction contract: it is stated before the skill prose.
    assert prompt.system.index(MODE_FRAGMENT[mode]) < prompt.system.index(SKILL_BODY[skill])
    assert f"Mode ({mode.value})" in prompt.system
    assert f"Skill ({skill.value})" in prompt.system
    # No other skill's body is smuggled in.
    for other in SKILLS:
        if other is not skill:
            assert SKILL_BODY[other] not in prompt.system, other


@pytest.mark.parametrize(
    "mode,skill", INCOMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in INCOMPATIBLE_PAIRS]
)
def test_incompatible_pairs_are_rejected_before_any_prompt(mode, skill):
    with pytest.raises(ValueError) as excinfo:
        make_plan(mode=mode, skill=skill, learner_request="教我")
    assert mode.value in str(excinfo.value) and skill.value in str(excinfo.value)


def test_build_system_prompt_cannot_vary_per_run():
    """前缀不可能随 run 变化：它收不到 request，只有能力开关。"""

    parameters = inspect.signature(build_system_prompt).parameters
    assert set(parameters) == {"include_artifacts"}
    assert parameters["include_artifacts"].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize("mode", MODES, ids=[m.value for m in MODES])
def test_the_prefix_is_identical_whatever_mode_the_run_is_in(mode):
    assert build_system_prompt() == build_system_prompt(include_artifacts=True)


@pytest.mark.parametrize("skill", SKILLS, ids=[s.value for s in SKILLS])
def test_no_skill_body_has_to_be_loaded_before_the_coach_can_teach(skill):
    """日常教学不再"先换挡再说话"：四份正文都不在前缀里，但契约在。"""

    prefix = build_system_prompt()
    assert SKILL_BODY[skill] not in prefix, skill
    assert ADAPTIVE_TEACHING_CONTRACT in prefix


def test_the_prefix_starts_with_the_persona_and_carries_the_resident_contract():
    prefix = build_system_prompt()
    assert prefix.startswith(PRODUCT_PERSONA)
    assert prefix.index(PRODUCT_PERSONA) < prefix.index(ADAPTIVE_TEACHING_CONTRACT)


def test_the_prefix_keeps_no_per_run_route_and_no_self_contradiction():
    """#758：与目录共存的禁令必须消失，候选表也不许回到前缀里。"""

    prefix = build_system_prompt()
    for banned in (
        "本 run 没有启用任何教学技能",
        "不要在学员没有要求时强行诊断或出题",
        "可切换的教学方法",
        "Mode (",
        "Skill (",
    ):
        assert banned not in prefix, banned
