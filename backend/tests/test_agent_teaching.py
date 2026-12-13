"""Fixed contract samples; prompt assertions do not evaluate model output quality."""

import itertools
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime, text
from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT, build_system_prompt, render_dsh_persona_patch,
)
from app.services.agent.runtime_adapter import (
    FinishReason, RuntimeConfigSnapshot, RuntimeOutcome, RuntimeStartRequest,
)
from app.services.agent.teaching import (
    BUILTIN_SKILLS, COMPATIBLE_SKILLS, DEFAULT_PERSONA_NAME, TeachingMode, TeachingSkill,
    compile_prompt, effective_teaching_mode, make_plan,
)
from tests.agent_support import default_profile, make_services


FIXED_SAMPLES = (
    # mode, skill, objective, learner request, context, required static prompt markers
    (TeachingMode.DIRECT_ANSWER, TeachingSkill.GUIDED_EXPLANATION,
     "Explain why binary search needs sorted input", "Answer directly with a short reason",
     {"learner_state": "no prior evidence"}, (
         "Answer the learner's question directly", "claim, a reason",
         "Put the formal answer in the main assistant response",
     )),
    (TeachingMode.DIRECT_ANSWER, TeachingSkill.LEARNING_REFLECTION,
     "Interpret the learner's uncertainty about fractions", "Explain what my uncertainty might mean",
     {"self_report": "I guessed"}, ("Do not withhold the answer", "subjective report")),
    (TeachingMode.GUIDED, TeachingSkill.LEARNING_DIAGNOSIS,
     "Choose whether to explain or probe fraction equivalence", "Check only if evidence could change the next step",
     {"evidence": []}, ("Minimum Evidence Sync (MES)", "preserve unknown")),
    (TeachingMode.GUIDED, TeachingSkill.GUIDED_EXPLANATION,
     "Understand why equivalent fractions preserve value", "Guide me through one step",
     {"source": "fraction model"}, ("one manageable step at a time", "pause at a useful step")),
    (TeachingMode.GUIDED, TeachingSkill.RETRIEVAL_PRACTICE,
     "Recall how to find a common denominator", "Ask me to retrieve the first step",
     {"prior_hint": "find a shared multiple"}, ("Ask for unaided recall", "hint-assisted")),
    (TeachingMode.GUIDED, TeachingSkill.LEARNING_REFLECTION,
     "Reflect on a mistaken fraction comparison", "Help me reflect on how I chose",
     {"learner_report": "I compared denominators"}, ("Invite reflection", "Dialogue and reflection alone")),
    (TeachingMode.INDEPENDENT_PRACTICE, TeachingSkill.RETRIEVAL_PRACTICE,
     "Compare 3/5 and 5/8 using a valid method", "Give one new problem and wait for my attempt",
     {"source": "fraction comparison"}, ("wait for the learner's attempt", "never disclose the answer")),
)
FIXED_CONFLICT_SAMPLE = (
    TeachingMode.DIRECT_ANSWER,
    TeachingSkill.LEARNING_DIAGNOSIS,
    "Decide whether a probe is needed",
    "Diagnose before answering directly",
)


def _make_sample(sample):
    mode, skill, objective, request, context, _markers = sample
    return make_plan(
        mode=mode, skill=skill, objective=objective,
        learner_request=request, untrusted_context=context,
    )


def test_fixed_samples_cover_all_skills_modes_and_concrete_static_behavior() -> None:
    assert {skill.value for skill in BUILTIN_SKILLS} == {
        "learning-diagnosis", "guided-explanation", "retrieval-practice", "learning-reflection"
    }
    assert {mode for mode, *_ in FIXED_SAMPLES} == set(TeachingMode)
    assert {skill for _, skill, *_ in FIXED_SAMPLES} == set(BUILTIN_SKILLS)

    for sample in FIXED_SAMPLES:
        plan = _make_sample(sample)
        serialized = plan.to_dict()
        assert json.loads(json.dumps(serialized, ensure_ascii=False)) == serialized
        prompt = compile_prompt(plan)
        for marker in sample[-1]:
            assert marker in prompt.system


def test_compatibility_matrix_and_values_are_read_only() -> None:
    with pytest.raises(TypeError):
        COMPATIBLE_SKILLS[TeachingMode.DIRECT_ANSWER] = frozenset(TeachingSkill)
    with pytest.raises(AttributeError):
        COMPATIBLE_SKILLS[TeachingMode.DIRECT_ANSWER].add(TeachingSkill.RETRIEVAL_PRACTICE)



def test_mode_skill_matrix_accepts_only_defined_combinations() -> None:
    mode, skill, objective, request = FIXED_CONFLICT_SAMPLE
    with pytest.raises(ValueError, match="incompatible"):
        make_plan(mode=mode, skill=skill, objective=objective, learner_request=request)

    for mode, skill in itertools.product(TeachingMode, TeachingSkill):
        sample = next((item for item in FIXED_SAMPLES if item[0] is mode and item[1] is skill), None)
        if skill in COMPATIBLE_SKILLS[mode]:
            assert sample is not None
            _make_sample(sample)
        else:
            with pytest.raises(ValueError, match="incompatible"):
                make_plan(mode=mode, skill=skill, objective="Objective", learner_request="Request")


def test_question_can_start_without_objective_and_uses_default_zhifan_persona() -> None:
    plan = make_plan(
        mode=TeachingMode.DIRECT_ANSWER,
        skill=TeachingSkill.GUIDED_EXPLANATION,
        learner_request="为什么二分查找要求数据有序？",
    )
    prompt = compile_prompt(plan)
    assert DEFAULT_PERSONA_NAME == "知返"
    assert plan.to_dict()["objective"] is None
    assert '"objective": null' in prompt.user
    assert "You are 知返 (Zhifan)" in prompt.system
    assert "Respond in Chinese by default" in prompt.system
    assert "honoring the learner's requested language, tone, pace, and learning choice" in prompt.system
    assert "State what is unknown honestly" in prompt.system
    assert "Avoid unnecessary quizzes" in prompt.system



def test_diagnosis_without_evidence_preserves_unknown_and_uses_mes() -> None:
    sample = next(item for item in FIXED_SAMPLES if item[1] is TeachingSkill.LEARNING_DIAGNOSIS)
    plan = _make_sample(sample)
    prompt = compile_prompt(plan)
    assert sample[4]["evidence"] == []
    assert "evidence_kinds" not in plan.to_dict()
    assert "reuse existing reliable evidence" in prompt.system
    assert "lowest-burden useful probe" in prompt.system
    assert "do not diagnose failure or mastery" in prompt.system


def test_independent_practice_and_evidence_cautions_are_in_static_prompt() -> None:
    sample = next(item for item in FIXED_SAMPLES if item[0] is TeachingMode.INDEPENDENT_PRACTICE)
    prompt = compile_prompt(_make_sample(sample))
    assert "do not reveal the answer" in prompt.system
    assert "non-answer-revealing hint" in prompt.system
    assert "Before an attempt" in prompt.system
    assert "hint-assisted performance" in prompt.system
    assert "Hinted success, self-assessment, and conversation do not establish independent mastery" in prompt.system


def test_fixed_sample_handoff_uses_runtime_request_and_fake_runtime() -> None:
    sample = next(item for item in FIXED_SAMPLES if item[0] is TeachingMode.INDEPENDENT_PRACTICE)
    plan = _make_sample(sample)
    prompt = compile_prompt(plan)
    request = RuntimeStartRequest(
        run_id="run_teaching_sample",
        config=RuntimeConfigSnapshot(
            provider_profile_id="test-profile", provider="fake", model_id="scripted",
            base_url="http://example.invalid", credential_ref="test-only",
        ),
        user_input=prompt.user,
        conversation=({"role": "system", "content": prompt.system},),
        context={"teaching_plan": plan.to_dict()},
    )
    runtime = FakeRuntime(
        script=(text("固定脚本：请比较 3/5 与 5/8，并说明你的方法。"),),
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED,
            final_response="固定脚本响应，仅验证交接形状。",
        ),
    )
    events, outcomes = [], []

    class Callbacks:
        def on_event(self, draft):
            events.append(draft)

        def on_finished(self, outcome):
            outcomes.append(outcome)

    runtime.start(request, Callbacks())
    assert runtime.start_requests == [request]
    assert "do not reveal the answer" in request.conversation[0]["content"]
    assert events[0].payload["text"].startswith("固定脚本")
    assert outcomes[0].finish_reason is FinishReason.COMPLETED


@pytest.fixture(autouse=True)
def _reset_agent_wiring():
    wiring.reset()
    yield
    wiring.reset()


class NativeDshFake(FakeRuntime):
    kind = "dsh"

    @property
    def supports_native_skills(self):
        return True

    def start(self, request, callbacks):
        self.persona_patch = render_dsh_persona_patch(
            build_system_prompt(include_artifacts=False)
        )
        return super().start(request, callbacks)


@pytest.mark.parametrize("learner_request", [
    "我不要你直接告诉我答案，换个例子考我。",
    "刚才我是蒙的，先别直接告诉我答案，换个例子考我。",
    "他说：“直接告诉我答案”，但我想换个例子考我。",
    "先别直接告诉我答案，再解释一下，最后出题考我。",
])
def test_native_api_keeps_retrieval_available_for_soft_intent_hints(
    tmp_path, learner_request: str,
) -> None:
    runtime = NativeDshFake()
    services, _store, _clock = make_services(
        runtime=runtime, db_path=tmp_path / "agent.sqlite3",
        profile=default_profile(),
    )
    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")

    response = TestClient(app).post(
        "/api/agent/runs",
        json={"input": learner_request, "runtimeKind": "dsh"},
    )

    assert response.status_code == 202
    sent = runtime.start_requests[0]
    route = sent.context["teaching"]["route"]
    assert route["semanticSelection"] == "agent_in_run"
    assert route["selected"] is None
    assert set(route["candidates"]) == {skill.value for skill in BUILTIN_SKILLS}
    assert "soft_hint:learner_requested_direct_answer" in route["basis"]
    assert "retrieval-practice(v1)" not in runtime.persona_patch
    assert "Ask for unaided recall" not in runtime.persona_patch
    assert ADAPTIVE_TEACHING_CONTRACT.splitlines()[0] in runtime.persona_patch


@pytest.mark.parametrize("requested_mode,learner_request,expected_mode,expected_candidates", [
    (
        TeachingMode.INDEPENDENT_PRACTICE, "别直接告诉我答案，给个提示",
        TeachingMode.INDEPENDENT_PRACTICE, {"retrieval-practice"},
    ),
    (
        TeachingMode.INDEPENDENT_PRACTICE, "他说：“直接告诉我答案”，但我想继续练。",
        TeachingMode.INDEPENDENT_PRACTICE, {"retrieval-practice"},
    ),
    (
        TeachingMode.INDEPENDENT_PRACTICE, "我不想练了，退出独立练习，然后给我完整的答案。",
        TeachingMode.DIRECT_ANSWER, {"guided-explanation", "learning-reflection"},
    ),
    (
        TeachingMode.DIRECT_ANSWER, "直接告诉我答案",
        TeachingMode.DIRECT_ANSWER, {"guided-explanation", "learning-reflection"},
    ),
])
def test_native_api_preserves_explicit_mode_and_exit_boundaries(
    tmp_path, requested_mode: TeachingMode, learner_request: str,
    expected_mode: TeachingMode, expected_candidates: set[str],
) -> None:
    runtime = NativeDshFake()
    services, _store, _clock = make_services(
        runtime=runtime, db_path=tmp_path / "agent.sqlite3",
        profile=default_profile(),
    )
    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")

    response = TestClient(app).post(
        "/api/agent/runs",
        json={
            "input": learner_request, "runtimeKind": "dsh",
            "teachingMode": requested_mode.value,
        },
    )

    assert response.status_code == 202
    sent = runtime.start_requests[0]
    teaching = sent.context["teaching"]
    assert teaching["mode"] == expected_mode.value
    assert set(teaching["route"]["candidates"]) == expected_candidates
    assert teaching["route"]["selected"] is None
    if expected_mode is TeachingMode.DIRECT_ANSWER:
        assert "直接给足、不再劝阻" in runtime.persona_patch
        assert "不要只放进卡片或一次工具调用" in runtime.persona_patch


def test_independent_practice_requires_a_current_exit_and_full_answer_request() -> None:
    independent = TeachingMode.INDEPENDENT_PRACTICE
    assert effective_teaching_mode(independent, "给我完整的答案。") == TeachingMode.DIRECT_ANSWER
    assert effective_teaching_mode(
        independent, "我不想练了，退出独立练习，然后给我完整的答案。"
    ) == TeachingMode.DIRECT_ANSWER
    assert effective_teaching_mode(
        independent, "他说：“给我完整的答案”，但我想继续练。"
    ) == independent
    assert effective_teaching_mode(
        independent, "我不想练了，但先给我一个提示。"
    ) == independent
