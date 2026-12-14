"""Fixed contract samples; prompt assertions do not evaluate model output quality."""

import itertools

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.dsh_launch import (
    DshRuntimeConfig,
    PatchInventory,
    RunResources,
    prepare_launch,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_profile import materialize_learning_profile
from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    PRODUCT_PERSONA,
    build_system_prompt,
    render_dsh_persona_patch,
)
from app.services.agent.runtime_adapter import (
    RuntimeConfigSnapshot,
    RuntimeStartRequest,
)
from app.services.agent.teaching import (
    BUILTIN_SKILLS,
    COMPATIBLE_SKILLS,
    DEFAULT_PERSONA_NAME,
    TeachingMode,
    TeachingSkill,
    effective_teaching_mode,
    make_plan,
)
from tests.agent_support import default_profile, make_services

FIXED_CONFLICT_SAMPLE = (
    TeachingMode.DIRECT_ANSWER,
    TeachingSkill.LEARNING_DIAGNOSIS,
    "Decide whether a probe is needed",
    "Diagnose before answering directly",
)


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
        if skill in COMPATIBLE_SKILLS[mode]:
            assert make_plan(
                mode=mode, skill=skill, objective="Objective", learner_request="Request",
            ).skill is skill
        else:
            with pytest.raises(ValueError, match="incompatible"):
                make_plan(mode=mode, skill=skill, objective="Objective", learner_request="Request")


def test_the_prefix_names_the_persona_and_needs_no_objective_to_start() -> None:
    """开场不需要完整背景：前缀是 persona + 常驻契约，没有「先建目标」的前置。"""

    prefix = build_system_prompt()
    assert DEFAULT_PERSONA_NAME in prefix
    assert prefix.startswith(PRODUCT_PERSONA)
    for marker in ("没有材料时也可以学习", "不确定就说不确定", "不编造来源"):
        assert marker in prefix, marker


def test_the_static_prefix_keeps_the_evidence_distinctions() -> None:
    """证据语义仍在 L0：自评/对话不是验证，无证据就保留未知（PRD §3.5）。"""

    prefix = build_system_prompt()
    for marker in (
        "只记作主观陈述",
        "聊得再透也不算验证过",
        "保留「未知」",
        "不判定会不会",
        "也不把「答不上来」当成结论",
        "一次答对不等于掌握",
        "不输出等级或分数",
    ):
        assert marker in prefix, marker


def test_independent_practice_and_evidence_cautions_are_in_static_prompt() -> None:
    """#758 BLOCKER：练习轮开始前这两条规则就必须在 system 里，不能等按需加载。

    它们以前随 ``independent_practice`` 的 mode 文案进 system（``MODE_INSTRUCTIONS``），
    现在与 mode 无关地常驻；断言必须落在生产真正写出去的那段字节上
    （``dsh_launch.prepare_launch`` → ``render_dsh_persona_patch(build_system_prompt())``），
    不能落在生产已不再调用的 ``compile_prompt`` 上。
    """

    prefix = build_system_prompt()
    for marker in (
        "作答前不给答案",
        "提示里不许出现答案本身",
        "第一步叫什么、用哪个公式也属于答案",
        "要说清是独立答对还是借助提示答对",
        "二者不要混为一谈",
    ):
        assert marker in prefix, marker
    assert ADAPTIVE_TEACHING_CONTRACT in prefix
    assert "Mode (" not in prefix


def test_the_launch_bytes_carry_the_independent_practice_rules(tmp_path) -> None:
    """把上面那条钉到 launch 层：真正写进 zhifan-teaching.yaml 的字节里也有。"""

    assets = materialize_learning_profile(tmp_path / "profile")
    request = RuntimeStartRequest(
        run_id="run-teaching-sample",
        config=RuntimeConfigSnapshot(
            provider_profile_id="test-profile", provider="fake", model_id="scripted",
            base_url="http://example.invalid", credential_ref="test-only",
        ),
        user_input="别给答案，先让我自己试。",
        context={
            "teaching": {
                "mode": TeachingMode.INDEPENDENT_PRACTICE.value,
                "route": {
                    "semanticSelection": "agent_in_run",
                    "candidates": ["retrieval-practice"],
                    "selected": None,
                    "versions": {"retrieval-practice": "1"},
                    "basis": ["fixture"],
                },
            }
        },
    )
    plan = prepare_launch(
        DshRuntimeConfig(
            home_root=tmp_path / "homes", profile_root=assets.root, db_path=tmp_path / "db",
        ),
        request,
        PatchInventory(()),
        (),
        RunResources(preparation=None, keep_home=False),
    )
    written = (plan.home / "zhifan-teaching.yaml").read_text(encoding="utf-8")
    for marker in ("作答前不给答案", "提示里不许出现答案本身", "借助提示答对"):
        assert marker in written, marker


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
