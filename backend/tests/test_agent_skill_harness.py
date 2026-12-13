"""The teaching harness: catalog, router, the resident prefix, parity.

These are contract tests, not quality tests. They say what the harness decides and
what the model is shown; they say nothing about whether the resulting teaching is
good, which needs a real provider and is recorded separately as NOT RUN.
"""
from __future__ import annotations

import pytest

from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    PRODUCT_PERSONA,
    build_prompt,
    build_system_prompt,
    build_teaching_contract,
    render_dsh_persona_patch,
)
from app.services.agent.runtime_adapter import RuntimeStartRequest
from app.services.agent.skills.catalog import SKILL_SPECS
from app.services.agent.skills.loader import catalog_versions, resolved_body, skill_body
from app.services.agent.skills.routing import (
    AGENT_SEMANTIC_SELECTION,
    IN_RUN_SELECTION,
    intent_signals,
    route_skill,
)
from app.services.agent.teaching import (
    BUILTIN_SKILLS,
    COMPATIBLE_SKILLS,
    TeachingMode,
    TeachingSkill,
    effective_teaching_mode,
)


def route(mode: TeachingMode, request: str = "", facts=None):
    return route_skill(
        mode=mode.value, learner_request=request, facts=facts or {},
        compatible=COMPATIBLE_SKILLS[mode],
    )


def request_with(*, mode: str, user_input: str, teaching=None) -> RuntimeStartRequest:
    context = {"history": {"omitted": 0, "truncated": False, "hasOlder": False}}
    context["teaching"] = teaching if teaching is not None else {"mode": mode}
    return RuntimeStartRequest(
        run_id="run-1", user_input=user_input, context=context,
        conversation=(), config=None,  # type: ignore[arg-type]
    )


# --- catalog ---------------------------------------------------------------

def test_catalog_covers_exactly_the_declared_skills_with_unique_versions():
    assert {spec.id for spec in SKILL_SPECS} == {skill.value for skill in BUILTIN_SKILLS}
    assert len(catalog_versions()) == len(SKILL_SPECS)


@pytest.mark.parametrize("skill", [skill.value for skill in TeachingSkill])
def test_every_skill_body_loads_and_is_cache_stable(skill):
    spec, body = resolved_body(skill)
    assert body == skill_body(skill)
    assert body.strip()
    assert spec.version.isdigit()


def test_unknown_skill_is_a_lookup_error_not_a_default():
    with pytest.raises(KeyError):
        skill_body("not-a-skill")


# --- routing ---------------------------------------------------------------

def test_direct_answer_request_never_forces_a_diagnosis():
    result = route(TeachingMode.GUIDED, "别考我，直接告诉我答案")

    assert "learner_requested_direct_answer" in intent_signals("别考我，直接告诉我答案")
    assert result.selected == "guided-explanation"
    assert "learner_declined_teaching" in result.basis
    assert "learning-diagnosis" not in result.basis


def test_explicit_exit_changes_the_mode_and_hint_requests_preserve_it():
    independent = TeachingMode.INDEPENDENT_PRACTICE
    assert effective_teaching_mode(independent, "退出练习，直接告诉我答案") == TeachingMode.DIRECT_ANSWER
    assert effective_teaching_mode(independent, "别直接告诉我答案，给个提示") == independent
    assert effective_teaching_mode(independent, "给个提示") == independent
    assert route(independent, "别直接告诉我答案").selected == "retrieval-practice"


def test_no_signal_starts_with_the_lightest_probe_not_a_lecture():
    result = route(TeachingMode.GUIDED, "我想学会这个")

    assert result.selected == "learning-diagnosis"
    assert result.candidates == tuple(sorted(COMPATIBLE_SKILLS[TeachingMode.GUIDED]))


def test_existing_evidence_turns_guided_into_retrieval_not_explanation():
    result = route(TeachingMode.GUIDED, "我们继续", facts={"hasReliableEvidence": True})

    assert result.selected == "retrieval-practice"
    assert "existing_evidence_allows_check" in result.basis


def test_self_reported_confusion_goes_to_reflection_in_both_teaching_modes():
    for mode in (TeachingMode.GUIDED, TeachingMode.DIRECT_ANSWER):
        result = route(mode, "我不确定自己到底会不会")
        assert result.selected == "learning-reflection", mode


def test_direct_answer_mode_answers_before_reflecting_when_nothing_is_reported():
    result = route(TeachingMode.DIRECT_ANSWER, "讲讲二分查找为什么要求有序")

    assert result.selected == "guided-explanation"


def test_route_records_candidates_versions_and_the_declared_gap():
    result = route(TeachingMode.GUIDED, "考我一下")

    trace = result.to_trace()
    assert trace["selected"] == "retrieval-practice"
    assert trace["selectedVersion"] == catalog_versions()["retrieval-practice"]
    assert trace["semanticSelection"] == AGENT_SEMANTIC_SELECTION
    assert set(trace["candidates"]) <= set(catalog_versions())
    assert isinstance(trace["basis"], list) and trace["basis"]


def test_routing_refuses_to_guess_without_the_compatible_set():
    with pytest.raises(ValueError):
        route_skill(mode="guided", learner_request="x")


# --- what the model actually receives --------------------------------------

def test_no_teaching_body_is_required_before_the_coach_can_teach():
    """#758：选中哪个技能都不改变前缀——日常教学已经在常驻契约里。"""

    teaching = {"mode": "guided", "skill": "retrieval-practice",
                "route": route(TeachingMode.GUIDED, "考我").to_trace()}
    prefix = build_teaching_contract()

    assert ADAPTIVE_TEACHING_CONTRACT in prefix
    for body_marker in ("Ask for unaided recall", "Minimum Evidence Sync (MES)",
                        "Invite reflection", "Explain the target idea"):
        assert body_marker not in prefix, body_marker
    assert "`retrieval-practice`" in prefix
    assert "mcp__zhifan__study_thread_suggest_practice" not in prefix


def test_no_selected_skill_is_still_a_complete_contract():
    """没有选中技能时不再出现"本 run 未启用技能"这类与目录共存的禁令。"""

    teaching = {"mode": "guided", "route": {
        "candidates": [], "selected": None, "versions": {}, "basis": ["insufficient_signal"],
        "semanticSelection": AGENT_SEMANTIC_SELECTION,
    }}
    prefix = build_teaching_contract()

    assert ADAPTIVE_TEACHING_CONTRACT in prefix
    assert "本 run 没有启用任何教学技能" not in prefix
    assert "不要在学员没有要求时强行诊断或出题" not in prefix


def test_the_route_never_reaches_the_prefix():
    """路由是 run 内的事实，不是前缀：候选表/选中项都不进 system（缓存要保住）。"""

    plan = route_skill(
        mode="guided", learner_request="我想学会", compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED],
        agent_selects=True,
    )
    assert plan.selected is None
    assert plan.semanticSelection == IN_RUN_SELECTION
    prefix = build_teaching_contract()

    assert "可切换的教学方法" not in prefix
    assert "(v1)" not in prefix
    assert "触发条件：" not in prefix
    for skill in COMPATIBLE_SKILLS[TeachingMode.GUIDED]:
        assert f"{skill.value}(v" not in prefix, skill
    assert ADAPTIVE_TEACHING_CONTRACT in prefix


def test_a_soft_hint_changes_the_route_and_not_the_prefix():
    request_text = "我不要你直接告诉我答案，换个例子考我。"
    plan = route_skill(
        mode="guided", learner_request=request_text,
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED], agent_selects=True,
    )
    prefix = build_teaching_contract()

    assert set(plan.candidates) == {skill.value for skill in BUILTIN_SKILLS}
    assert "soft_hint:learner_requested_direct_answer" in plan.basis
    assert "retrieval-practice(v1)" not in prefix
    assert "Ask for unaided recall" not in prefix


# --- runtime parity --------------------------------------------------------

def test_the_prefix_stays_out_of_the_user_prompt():
    teaching = {"mode": "independent_practice", "skill": "retrieval-practice",
                "route": route(TeachingMode.INDEPENDENT_PRACTICE, "考我").to_trace()}
    request = request_with(mode="independent_practice", user_input="考我", teaching=teaching)

    system = build_system_prompt()
    user_prompt = build_prompt(request)
    dsh_patch = render_dsh_persona_patch(build_system_prompt(include_artifacts=False))
    assert system.startswith(PRODUCT_PERSONA)
    assert ADAPTIVE_TEACHING_CONTRACT in system
    assert ADAPTIVE_TEACHING_CONTRACT not in user_prompt
    assert "考我" not in dsh_patch
    assert "artifact_create" not in dsh_patch
    assert "personaPrefix: |-" in dsh_patch


def test_pairwise_mode_skill_compatibility_still_rejects_conflicts():
    from app.services.agent.teaching import make_plan

    with pytest.raises(ValueError):
        make_plan(mode=TeachingMode.INDEPENDENT_PRACTICE,
                  skill=TeachingSkill.LEARNING_DIAGNOSIS, learner_request="x")
