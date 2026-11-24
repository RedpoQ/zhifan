"""QA-COACH-EVAL-01/02 · L1 确定性合同层 —— Skill 兼容性与正文所有权（mode × skill）。

生产已把教学文案拆成三处**唯一所有者**，本文件按这三处断言，不复制文本：

* `app.services.agent.teaching.MODE_INSTRUCTIONS`（mode 的交互契约在代码里）；
* `app.services.agent.skills/*.md`（skill 正文，经 `skills.loader.skill_body`）；
* `app.services.agent.skills.catalog`（id/version/summary/适用与排除条件）。

断言的都是确定性事实：合法对编译出 mode 约束 + 该 skill 的**正文**；非法对在生成
prompt 前抛错；`build_system_prompt` 对任何输入都不抛，非法请求回落到该 mode 的
默认 skill，且不残留非法 skill 的正文。不涉及任何模型调用。
"""

from __future__ import annotations

import pytest

from app.services.agent.prompt import (
    DEFAULT_TEACHING_SKILL_BY_MODE,
    build_system_prompt,
)
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot, RuntimeStartRequest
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
        assert DEFAULT_TEACHING_SKILL_BY_MODE[mode] in COMPATIBLE_SKILLS[mode]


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


# ---------------------------------------------------------------------------
# build_system_prompt: never raises, always lands on a legal pair
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES, ids=[m.value for m in MODES])
def test_missing_skill_uses_the_compatible_mode_default(mode):
    prompt = build_system_prompt(_request(mode=mode.value, skill=None))
    default = DEFAULT_TEACHING_SKILL_BY_MODE[mode]
    assert MODE_FRAGMENT[mode] in prompt
    assert SKILL_BODY[default] in prompt
    assert f"Skill ({default.value})" in prompt


@pytest.mark.parametrize(
    "mode,skill", INCOMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in INCOMPATIBLE_PAIRS]
)
def test_incompatible_requested_skill_falls_back_and_never_reaches_the_model(mode, skill):
    """非法组合不得抛错、也不得进 prompt：回落到默认，且不残留非法正文。"""

    prompt = build_system_prompt(_request(mode=mode.value, skill=skill.value))
    default = DEFAULT_TEACHING_SKILL_BY_MODE[mode]
    assert SKILL_BODY[default] in prompt
    assert f"Skill ({default.value})" in prompt
    assert SKILL_BODY[skill] not in prompt
    assert f"Skill ({skill.value})" not in prompt


@pytest.mark.parametrize(
    "mode,skill", COMPATIBLE_PAIRS, ids=[f"{m}-{s}" for m, s in COMPATIBLE_PAIRS]
)
def test_system_prompt_carries_the_selected_compatible_pair(mode, skill):
    prompt = build_system_prompt(_request(mode=mode.value, skill=skill.value))
    assert MODE_FRAGMENT[mode] in prompt
    assert SKILL_BODY[skill] in prompt


def test_unknown_mode_and_skill_values_degrade_to_guided_defaults():
    """非法字面值（不是非法组合）也只能落到 guided 的默认 skill。"""

    prompt = build_system_prompt(_request(mode="not-a-mode", skill="not-a-skill"))
    default = DEFAULT_TEACHING_SKILL_BY_MODE[TeachingMode.GUIDED]
    assert "Mode (guided)" in prompt
    assert f"Skill ({default.value})" in prompt
    assert SKILL_BODY[default] in prompt


def _route(**overrides: object) -> dict[str, object]:
    route: dict[str, object] = {
        "candidates": ["guided-explanation", "learning-diagnosis"],
        "selected": None,
        "versions": {"guided-explanation": "1", "learning-diagnosis": "1"},
        "basis": ["test"],
    }
    route.update(overrides)
    return route


def _prompt_with_route(route: dict[str, object]) -> str:
    request = _request(mode=TeachingMode.GUIDED.value, skill=None)
    request.context["teaching"] = {"mode": TeachingMode.GUIDED.value, "route": route}
    return build_system_prompt(request)


def test_no_selected_skill_never_smuggles_a_body():
    """``selected: null`` 时绝不允许偷偷塞一个默认 skill 正文（安全意义不变）。

    版本差异只在"候选元数据要不要出现"：run 内选择（``agent_in_run``）才展示候选表；
    确定性路由且没有选中项时无事可做，也不该伪造一张候选表。
    """

    for route in (_route(), _route(semanticSelection="agent_in_run")):
        prompt = _prompt_with_route(route)
        assert "本 run 没有启用任何教学技能" in prompt
        for skill in SKILLS:
            assert SKILL_BODY[skill] not in prompt, (skill, route)


def test_candidate_metadata_is_offered_only_when_the_run_can_choose():
    """候选 id/版本/用途只在"模型可以在 run 内选"时出现，且永远不含正文。"""

    try:
        from app.services.agent.skills.routing import IN_RUN_SELECTION
    except ImportError:
        pytest.skip("此版本没有 run 内选择（agent_in_run）")
    prompt = _prompt_with_route(_route(semanticSelection=IN_RUN_SELECTION))
    assert "可切换的教学方法" in prompt
    for skill in SKILLS:
        assert SKILL_BODY[skill] not in prompt, skill
    # The deterministic, nothing-selected route must not advertise that table.
    deterministic = _prompt_with_route(_route())
    assert "可切换的教学方法" not in deterministic
