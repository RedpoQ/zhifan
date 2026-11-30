"""QA-COACH-EVAL-02 · L1 确定性路由合同（Skill 选择结果）。

生产经营化后，"选哪个 skill"不再只是 mode×skill 兼容表，而是
``skills/routing.route_skill`` 的一个**确定性函数**：输入 mode、学员原话、已有的少量
事实，输出候选集合、选中项、依据（basis）与版本。本文件钉住它的可观察合同：

* 全程纯函数：同输入同输出，不做 I/O，不读库/文件/网络；
* 选中项必须来自候选集合，版本必须来自 catalog；
* mode 的交互契约优先于关键词（独立练习不会因为没有方法而"变成"别的 mode）；
* 学员明确要求直接答案时，诊断/练习类方法必须被排除而不是被选中；
* 语义选择尚未实现（``AGENT_SEMANTIC_SELECTION``）时，trace 必须如实声明这一点；
  一旦支持"模型在 run 内选择"（``agent_in_run``），选中项必须为空、候选非空，
  由模型通过工具决定。

这些断言在"确定性选择"和"run 内选择"两种版本上都成立：新参数用 feature-detect。
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from app.services.agent.skills.catalog import CATALOG
from app.services.agent.skills.routing import (
    AGENT_SEMANTIC_SELECTION,
    fact_signals,
    intent_signals,
    route_skill,
)
from app.services.agent.teaching import COMPATIBLE_SKILLS, TeachingMode

MODES = tuple(TeachingMode)
SUPPORTS_AGENT_SELECTION = "agent_selects" in inspect.signature(route_skill).parameters
IN_RUN_SELECTION = "agent_in_run"


def route(mode: TeachingMode, text: str, facts: dict[str, object] | None = None):
    return route_skill(
        mode=mode.value, learner_request=text, facts=facts or {},
        compatible=COMPATIBLE_SKILLS[mode])


# ---------------------------------------------------------------------------
# Invariants that hold for every input
# ---------------------------------------------------------------------------


CASES = [
    (TeachingMode.GUIDED, "随便聊聊", {}),
    (TeachingMode.GUIDED, "为什么二分查找要求数组有序？", {}),
    (TeachingMode.GUIDED, "请考我一下", {}),
    (TeachingMode.GUIDED, "我不确定自己会不会", {}),
    (TeachingMode.GUIDED, "我做错了，帮我看看", {}),
    (TeachingMode.GUIDED, "别考我，直接告诉我答案", {}),
    (TeachingMode.GUIDED, "继续", {"hasReliableEvidence": True}),
    (TeachingMode.DIRECT_ANSWER, "直接说说快速排序", {}),
    (TeachingMode.DIRECT_ANSWER, "我完全没把握", {}),
    (TeachingMode.INDEPENDENT_PRACTICE, "给我一道题", {}),
    (TeachingMode.INDEPENDENT_PRACTICE, "直接告诉我答案", {}),
]


@pytest.mark.parametrize("mode,text,facts", CASES, ids=[f"{m.value}-{i}" for i, (m, _t, _f) in enumerate(CASES)])
def test_selection_stays_inside_candidates_and_catalog_versions(mode, text, facts):
    result = route(mode, text, facts)
    assert result.candidates
    assert set(result.candidates) <= {skill.value for skill in COMPATIBLE_SKILLS[mode]}
    assert tuple(result.candidates) == tuple(sorted(result.candidates))
    if result.selected is not None:
        assert result.selected in result.candidates
        assert result.versions[result.selected] == CATALOG[result.selected].version
    # Every candidate's version is the catalog version, never an invented one.
    for skill_id in result.candidates:
        assert result.versions[skill_id] == CATALOG[skill_id].version


@pytest.mark.parametrize("mode,text,facts", CASES, ids=[f"{m.value}-{i}" for i, (m, _t, _f) in enumerate(CASES)])
def test_routing_is_deterministic_and_pure(mode, text, facts):
    first = route(mode, text, facts).to_trace()
    second = route(mode, text, facts).to_trace()
    assert first == second
    # The trace keeps its own copy: mutating it cannot change a later route.
    first["candidates"].append("injected")
    assert route(mode, text, facts).to_trace()["candidates"] == second["candidates"]


def test_routing_module_has_no_io_dependency():
    """路由必须是纯决策：不读库、不读文件、不发网络请求。"""

    source = Path(inspect.getsourcefile(route_skill)).read_text(encoding="utf-8")
    for forbidden in ("sqlite3", "httpx", "import os", "open(", "Path(", "subprocess"):
        assert forbidden not in source, forbidden


# ---------------------------------------------------------------------------
# The precedence rules, as observable outcomes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected,basis", [
    # An explicit "quiz me" wins over the generic "no evidence" default.
    ("请考我一下", "retrieval-practice", "learner_requested_check"),
    ("测我一下", "retrieval-practice", "learner_requested_check"),
    # A request for understanding is explanation, not a probe.
    ("为什么二分查找要求数组有序？", "guided-explanation", "learner_requested_explanation"),
    ("讲清这个概念的区别", "guided-explanation", "learner_requested_explanation"),
    # A self-reported mistake is reflection, and it outranks doubt/check words.
    ("我做错了，帮我看看，我不确定", "learning-reflection", "learner_reported_mistake"),
    # Doubt alone is reflection too.
    ("我不确定自己会不会", "learning-reflection", "learner_self_report"),
    # Nothing said at all: the honest default is diagnosis, not a quiz.
    ("随便聊聊", "learning-diagnosis", "no_reliable_evidence_for_this_target"),
])
def test_guided_mode_precedence(text, expected, basis):
    result = route(TeachingMode.GUIDED, text)
    assert result.selected == expected
    assert basis in result.basis


def test_guided_direct_answer_request_excludes_diagnosis_and_practice():
    """明确要求直接答案时，诊断/练习类方法必须从候选中消失，而不是被选中。"""

    result = route(TeachingMode.GUIDED, "别考我，直接告诉我答案")
    assert result.selected == "guided-explanation"
    assert "learner_declined_teaching" in result.basis
    assert set(result.candidates) == {"guided-explanation", "learning-reflection"}
    assert any(basis.startswith("excluded:learning-diagnosis") for basis in result.basis)
    assert any(basis.startswith("excluded:retrieval-practice") for basis in result.basis)


def test_independent_practice_never_loses_its_only_method():
    """独立练习的交互契约不能被一句话取消；它只会改用提示，不改成讲解。"""

    for text in ("给我一道题", "直接告诉我答案", "别考我", "提示一下"):
        result = route(TeachingMode.INDEPENDENT_PRACTICE, text)
        assert result.selected == "retrieval-practice", text
        assert result.candidates == ("retrieval-practice",), text


def test_direct_answer_mode_uses_reflection_only_for_self_report():
    plain = route(TeachingMode.DIRECT_ANSWER, "直接说说快速排序")
    assert plain.selected == "guided-explanation"
    doubt = route(TeachingMode.DIRECT_ANSWER, "我完全没把握")
    assert doubt.selected == "learning-reflection"
    assert "learner_self_report" in doubt.basis


def test_existing_evidence_allows_practice_but_not_over_an_explanation_request():
    with_evidence = route(TeachingMode.GUIDED, "继续", {"hasReliableEvidence": True})
    assert with_evidence.selected == "retrieval-practice"
    assert "existing_evidence_allows_check" in with_evidence.basis
    # A direct request for understanding still wins over "we have evidence".
    explaining = route(TeachingMode.GUIDED, "为什么二分要求有序", {"hasReliableEvidence": True})
    assert explaining.selected == "guided-explanation"


def test_signal_extraction_only_reads_the_learner_words_and_declared_facts():
    assert intent_signals("") == frozenset()
    assert intent_signals("随便聊聊") == frozenset()
    assert "learner_requested_direct_answer" in intent_signals("Just tell me the answer")
    assert fact_signals({}) == frozenset()
    assert fact_signals({"hasReliableEvidence": True}) == frozenset({"has_reliable_evidence"})
    assert fact_signals({"hasReliableEvidence": False}) == frozenset()


# ---------------------------------------------------------------------------
# Which version of "who selects" this build is
# ---------------------------------------------------------------------------


def test_default_trace_declares_deterministic_selection():
    result = route(TeachingMode.GUIDED, "随便聊聊")
    assert result.selected == "learning-diagnosis"
    assert result.semanticSelection == AGENT_SEMANTIC_SELECTION
    assert result.to_trace()["semanticSelection"] == AGENT_SEMANTIC_SELECTION


@pytest.mark.skipif(not SUPPORTS_AGENT_SELECTION, reason="此版本没有 run 内选择（agent_selects）")
def test_agent_selection_yields_candidates_without_a_selected_skill():
    """支持 run 内选择时：候选给出，选中留空，由模型调用工具决定。"""

    result = route_skill(
        mode=TeachingMode.GUIDED.value, learner_request="随便聊聊", facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED], agent_selects=True)
    assert result.candidates
    assert result.selected is None
    assert result.semanticSelection == IN_RUN_SELECTION
    trace = result.to_trace()
    assert trace["selected"] is None
    assert trace["selectedVersion"] is None
    assert trace["semanticSelection"] == IN_RUN_SELECTION
    # Candidate metadata still carries versions, so a tool call can be validated.
    for skill_id in result.candidates:
        assert trace["versions"][skill_id] == CATALOG[skill_id].version


@pytest.mark.parametrize("text", [
    "我不要你直接告诉我答案，换个例子考我。",
    "刚才我是蒙的，先别直接告诉我答案，换个例子考我。",
    "他说：“直接告诉我答案”，但我想换个例子考我。",
    "先别直接告诉我答案，再解释一下，最后出题考我。",
    "不是要你出题，先解释这两个概念。",
])
def test_agent_selection_uses_free_text_as_soft_hints_not_candidate_vetoes(text):
    result = route_skill(
        mode=TeachingMode.GUIDED.value, learner_request=text, facts={},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED], agent_selects=True,
    )

    assert result.candidates == tuple(sorted(COMPATIBLE_SKILLS[TeachingMode.GUIDED]))
    assert result.selected is None
    assert result.semanticSelection == IN_RUN_SELECTION
    assert any(basis.startswith("soft_hint:") for basis in result.basis)
    assert not any(basis.startswith("excluded:") for basis in result.basis)


def test_agent_selection_still_applies_structured_fact_exclusions():
    result = route_skill(
        mode=TeachingMode.GUIDED.value, learner_request="直接告诉我答案",
        facts={"hasReliableEvidence": True},
        compatible=COMPATIBLE_SKILLS[TeachingMode.GUIDED], agent_selects=True,
    )

    assert "learning-diagnosis" not in result.candidates
    assert "retrieval-practice" in result.candidates
    assert "soft_hint:learner_requested_direct_answer" in result.basis
    assert "excluded:learning-diagnosis:has_reliable_evidence" in result.basis
