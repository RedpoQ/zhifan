"""Filter compatible skills and provide a deterministic fallback for runtimes
without in-run activation. Routing handles metadata, and the runtime loads a
packaged body only after selection.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.services.agent.learner_turn import contains_active_marker
from app.services.agent.skills.catalog import CATALOG, spec_for

#: Trace values distinguish a deterministic fallback from a pending model choice.
AGENT_SEMANTIC_SELECTION = "not_implemented_deterministic_only"
IN_RUN_SELECTION = "agent_in_run"

#: Learner phrasings, matched case-insensitively against the request. Chinese is
#: the default product language, so the signals are Chinese first and tolerate
#: mixed input; English markers are only the ones a mixed-language learner
#: actually types ("just tell me", "quiz me").
SIGNAL_MARKERS: Mapping[str, tuple[str, ...]] = {
    "learner_requested_direct_answer": (
        "直接告诉我", "直接说", "直接给答案", "给我答案", "别考我", "不要提问", "别问了",
        "先别问", "不用问我", "just tell me", "give me the answer",
    ),
    "learner_wants_check": (
        "考我", "测我", "测一下", "检查我", "出题", "练习一下", "让我试",
        "来一道", "考一道", "出一道", "出个题", "考考我", "quiz me", "test me",
    ),
    "learner_wants_understanding": (
        "为什么", "怎么理解", "解释", "讲解", "讲一下", "讲给我", "讲清", "原理",
        "区别在哪", "看不懂", "什么意思", "explain", "why does",
    ),
    "learner_asks_hint": (
        "给个提示", "给点提示", "给一个提示", "给一点提示", "提示一下", "提示下",
        "只要提示", "只想提示", "给个方向", "给点思路", "give me a hint",
        "need a hint", "hint please", "hint only",
    ),
    "learner_asks_for_help": (
        "这步怎么做", "这一步怎么做", "卡住了", "不会做", "帮我看看",
        "教我这步", "help me", "how do i",
    ),
    "learner_stuck_on_first_step": (
        "不知道从哪开始", "不知道从哪下手", "不知道第一步",
        "从哪开始", "怎么开始", "不会开始", "不知道如何开始", "第一步是什么",
    ),
    "learner_self_reports_doubt": (
        "不确定", "没把握", "拿不准", "我猜", "我全靠猜", "不知道对不对",
    ),
    "learner_reports_mistake": (
        "我做错", "我错了", "选错", "算错", "答错", "搞混了",
    ),
}

#: Facts -> the catalog's ``applies_when`` vocabulary.
FACT_TO_SIGNAL: Mapping[str, str] = {
    "noReliableEvidence": "no_reliable_evidence",
    "hasReliableEvidence": "has_reliable_evidence",
}


@dataclass(frozen=True, slots=True)
class SkillRoute:
    """What routing decided, in the shape the trace records."""

    candidates: tuple[str, ...]
    selected: str | None
    basis: tuple[str, ...]
    versions: Mapping[str, str]
    semanticSelection: str = AGENT_SEMANTIC_SELECTION

    def to_trace(self) -> dict[str, object]:
        return {
            "candidates": list(self.candidates),
            "selected": self.selected,
            "selectedVersion": self.versions.get(self.selected) if self.selected else None,
            "versions": dict(self.versions),
            "basis": list(self.basis),
            "semanticSelection": self.semanticSelection,
        }


def intent_signals(learner_request: str) -> frozenset[str]:
    """Only the markers actually present in the learner's own words."""

    text = (learner_request or "").strip().lower()
    if not text:
        return frozenset()
    return frozenset(
        signal for signal, markers in SIGNAL_MARKERS.items()
        if any(marker.lower() in text for marker in markers)
    )


def active_intent_signals(learner_request: str) -> frozenset[str]:
    """Signals stated by the current, non-quoted and non-negated words."""

    if not (learner_request or "").strip():
        return frozenset()
    return frozenset(
        signal for signal, markers in SIGNAL_MARKERS.items()
        if contains_active_marker(learner_request, markers)
    )


def fact_signals(facts: Mapping[str, object]) -> frozenset[str]:
    """Facts the run already holds, in the catalog's vocabulary."""

    return frozenset(
        signal for key, signal in FACT_TO_SIGNAL.items() if bool(facts.get(key))
    )


def _candidates(mode: str, signals: frozenset[str], facts: Mapping[str, object],
                compatible: frozenset[str]) -> tuple[tuple[str, ...], list[str]]:
    basis: list[str] = []
    kept: list[str] = []
    for skill_id in sorted(compatible):
        spec = spec_for(skill_id)
        blocked = [reason for reason in spec.excludes_when if reason in signals]
        if blocked:
            basis.append(f"excluded:{skill_id}:{blocked[0]}")
            continue
        missing = [key for key in spec.context_requires if not facts.get(key)]
        if missing:
            basis.append(f"excluded:{skill_id}:missing_context:{missing[0]}")
            continue
        kept.append(skill_id)
    return tuple(kept), basis


def _select(mode: str, signals: frozenset[str], facts: Mapping[str, object],
            candidates: tuple[str, ...]) -> tuple[str | None, list[str]]:
    """The rule, in precedence order. The first rule that names a candidate wins."""

    def pick(skill_id: str, reason: str) -> tuple[str | None, list[str]]:
        if skill_id in candidates:
            return skill_id, [reason]
        return None, [f"selection_unsupported_by_candidates:{skill_id}"]

    if "learner_requested_direct_answer" in signals and mode != "independent_practice":
        return pick("guided-explanation", "learner_declined_teaching")

    if mode == "independent_practice":
        return pick("retrieval-practice", "independent_practice_requires_retrieval")

    if mode == "direct_answer":
        if "learner_self_reports_doubt" in signals or "learner_reports_mistake" in signals:
            return pick("learning-reflection", "learner_self_report")
        return pick("guided-explanation", "direct_answer_requires_explanation")

    if "learner_asks_hint" in signals and mode != "independent_practice":
        return pick("guided-explanation", "learner_requested_hint")

    # mode == guided
    if "learner_reports_mistake" in signals:
        return pick("learning-reflection", "learner_reported_mistake")
    if "learner_self_reports_doubt" in signals:
        return pick("learning-reflection", "learner_self_report")
    if "learner_wants_check" in signals:
        return pick("retrieval-practice", "learner_requested_check")
    if "learner_asks_for_help" in signals:
        return pick("guided-explanation", "learner_asked_for_help")
    if "has_reliable_evidence" in signals and "learner_wants_understanding" not in signals:
        return pick("retrieval-practice", "existing_evidence_allows_check")
    if "learner_wants_understanding" in signals:
        return pick("guided-explanation", "learner_requested_explanation")
    if "learner_stuck_on_first_step" in signals:
        return pick("guided-explanation", "learner_needs_first_step_demo")
    if "no_reliable_evidence" in signals or not signals:
        return pick("learning-diagnosis", "no_reliable_evidence_for_this_target")
    return None, ["insufficient_signal"]


def route_skill(
    *,
    mode: str,
    learner_request: str,
    facts: Mapping[str, object] | None = None,
    compatible: frozenset[str] | None = None,
    agent_selects: bool = False,
) -> SkillRoute:
    """Route one run.

    ``compatible`` is the mode's allowed set from the teaching contract; it is a
    parameter only so this module does not import the contract back and create a
    cycle. Callers pass ``COMPATIBLE_SKILLS[TeachingMode(mode)]``.
    """

    if compatible is None:
        raise ValueError("routing needs the mode's compatible skill set")
    resolved_facts = dict(facts or {})
    text_signals = (
        intent_signals(learner_request)
        if agent_selects
        else active_intent_signals(learner_request)
    )
    signals = text_signals | fact_signals(resolved_facts)
    if mode == "independent_practice":
        # An explicit exit has already been resolved to direct_answer. A loose
        # keyword inside an independent request cannot remove its only method.
        signals = signals - {"learner_requested_direct_answer"}

    # Native selection leaves free-text interpretation to the model. Substring
    # hits remain visible as hints, but only structured facts can veto a candidate.
    admission_signals = signals - text_signals if agent_selects else signals
    candidates, basis = _candidates(mode, admission_signals, resolved_facts, compatible)
    if agent_selects:
        basis.extend(f"soft_hint:{signal}" for signal in sorted(signals - admission_signals))
    versions = {skill_id: CATALOG[skill_id].version for skill_id in candidates}
    if agent_selects or not candidates:
        return SkillRoute(
            candidates=candidates,
            selected=None,
            basis=tuple(basis if candidates else [*basis, "no_candidate_survived_filters"]),
            versions=versions,
            semanticSelection=IN_RUN_SELECTION if agent_selects else AGENT_SEMANTIC_SELECTION,
        )

    selected, selection_basis = _select(mode, signals, resolved_facts, candidates)
    return SkillRoute(
        candidates=candidates,
        selected=selected,
        basis=tuple([*basis, *selection_basis]),
        versions=versions,
    )


__all__ = [
    "AGENT_SEMANTIC_SELECTION", "FACT_TO_SIGNAL", "IN_RUN_SELECTION", "SIGNAL_MARKERS", "SkillRoute",
    "active_intent_signals", "fact_signals", "intent_signals", "route_skill",
]
