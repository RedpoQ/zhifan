"""Deterministic skill routing: intent and state in, one skill (or none) out.

The order is the contract:

1. read the learner's explicit intent and the facts the run already has;
2. drop candidates the mode, the exclusions or the available context forbid;
3. expose candidate *metadata* only;
4. (no separate model pass here - see ``AGENT_SEMANTIC_SELECTION`` below);
5. validate whatever was selected against the surviving candidates;
6. load that one body, and record the route.

Why step 4 has no model call today: a semantic choice needs somewhere to live
between runs, and both options cost more than this increment is allowed to spend.
Persisting a per-conversation selection is a schema change (needs its own
decision); asking a second model to pick is an extra router, which the brief
excludes. So this module decides from explicit signals and states the rule it
used, which is inspectable and testable. ``AGENT_SEMANTIC_SELECTION`` names the
gap instead of pretending the choice is semantic.

Nothing here reads the database, the filesystem or the network: it takes a mode,
the learner's words and a small facts mapping, and returns a pure record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from app.services.agent.skills.catalog import CATALOG, spec_for

#: Declared gap: routing is deterministic, not semantic. Kept as a constant so a
#: reader of the trace cannot mistake the recorded basis for a model decision.
AGENT_SEMANTIC_SELECTION = "not_implemented_deterministic_only"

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
        "考我", "测我", "测一下", "检查我", "出题", "练习一下", "让我试", "quiz me", "test me",
    ),
    "learner_wants_understanding": (
        "为什么", "怎么理解", "解释", "讲清", "原理", "区别在哪", "看不懂", "什么意思",
        "explain", "why does",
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
    if not kept:
        # A mode can be an interaction contract with exactly one legal method
        # (independent_practice). An exclusion may not turn that mode into
        # "no skill at all", because the contract would then be violated rather
        # than adapted; the mode wins and the basis says so.
        return tuple(sorted(compatible)), [*basis, "mode_contract_outranks_exclusion"]
    return tuple(kept), basis


def _select(mode: str, signals: frozenset[str], facts: Mapping[str, object],
            candidates: tuple[str, ...]) -> tuple[str | None, list[str]]:
    """The rule, in precedence order. The first rule that names a candidate wins."""

    def pick(skill_id: str, reason: str) -> tuple[str | None, list[str]]:
        if skill_id in candidates:
            return skill_id, [reason]
        return None, [f"selection_unsupported_by_candidates:{skill_id}"]

    # An explicit request to stop teaching outranks every teaching preference, but
    # it cannot outrank the mode's own interaction contract.
    if "learner_requested_direct_answer" in signals:
        if mode == "independent_practice":
            return pick("retrieval-practice", "mode_contract_outranks_direct_request")
        return pick("guided-explanation", "learner_declined_teaching")

    if mode == "independent_practice":
        return pick("retrieval-practice", "independent_practice_requires_retrieval")

    if mode == "direct_answer":
        if "learner_self_reports_doubt" in signals or "learner_reports_mistake" in signals:
            return pick("learning-reflection", "learner_self_report")
        return pick("guided-explanation", "direct_answer_requires_explanation")

    # mode == guided
    if "learner_reports_mistake" in signals:
        return pick("learning-reflection", "learner_reported_mistake")
    if "learner_self_reports_doubt" in signals:
        return pick("learning-reflection", "learner_self_report")
    if "learner_wants_check" in signals:
        return pick("retrieval-practice", "learner_requested_check")
    if "has_reliable_evidence" in signals and "learner_wants_understanding" not in signals:
        return pick("retrieval-practice", "existing_evidence_allows_check")
    if "learner_wants_understanding" in signals:
        return pick("guided-explanation", "learner_requested_explanation")
    if "no_reliable_evidence" in signals or not signals:
        return pick("learning-diagnosis", "no_reliable_evidence_for_this_target")
    return None, ["insufficient_signal"]


def route_skill(
    *,
    mode: str,
    learner_request: str,
    facts: Mapping[str, object] | None = None,
    compatible: frozenset[str] | None = None,
) -> SkillRoute:
    """Route one run.

    ``compatible`` is the mode's allowed set from the teaching contract; it is a
    parameter only so this module does not import the contract back and create a
    cycle. Callers pass ``COMPATIBLE_SKILLS[TeachingMode(mode)]``.
    """

    if compatible is None:
        raise ValueError("routing needs the mode's compatible skill set")
    resolved_facts = dict(facts or {})
    signals = intent_signals(learner_request) | fact_signals(resolved_facts)

    candidates, basis = _candidates(mode, signals, resolved_facts, compatible)
    if not candidates:
        return SkillRoute(
            candidates=(), selected=None,
            basis=tuple([*basis, "no_candidate_survived_filters"]),
            versions={skill_id: spec_for(skill_id).version for skill_id in sorted(compatible)},
        )

    selected, selection_basis = _select(mode, signals, resolved_facts, candidates)
    if selected is None:
        return SkillRoute(
            candidates=candidates, selected=None, basis=tuple([*basis, *selection_basis]),
            versions={skill_id: spec_for(skill_id).version for skill_id in candidates},
        )

    # Validation is the last word: a selection that did not survive the filters is
    # dropped rather than loaded, and the run continues with no skill active.
    if selected not in candidates:
        return SkillRoute(
            candidates=candidates, selected=None,
            basis=tuple([*basis, "selection_rejected_by_validation"]),
            versions={skill_id: spec_for(skill_id).version for skill_id in candidates},
        )

    return SkillRoute(
        candidates=candidates,
        selected=selected,
        basis=tuple([*basis, *selection_basis]),
        versions={skill_id: CATALOG[skill_id].version for skill_id in candidates},
    )


__all__ = [
    "AGENT_SEMANTIC_SELECTION", "FACT_TO_SIGNAL", "SIGNAL_MARKERS", "SkillRoute",
    "fact_signals", "intent_signals", "route_skill",
]
