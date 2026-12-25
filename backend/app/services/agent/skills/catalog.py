"""What a built-in teaching skill declares, before any prose is loaded.

There is no discovery here on purpose. The skills ship with the product, the
catalog is a static mapping, and the prose lives in this package as ``*.md``.
DSH's own ``skill`` / ``skill-filesystem`` / ``tool-skill`` modules are
enabled only by the product Learning Profile. That profile publishes the routed
candidates into a per-run private directory and disables default roots; the
catalog remains the single source of skill identity, version and prose.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """One teaching method: identity, applicability and its required context."""

    id: str
    version: str
    #: One line, shown to the model as candidate metadata. Never the body.
    summary: str
    #: Facts that make this method suitable. Matched against routing signals.
    applies_when: tuple[str, ...]
    #: Facts that make it wrong. Any hit removes the candidate.
    excludes_when: tuple[str, ...]
    #: Context keys this method needs before it can be loaded at all.
    context_requires: tuple[str, ...]
    #: Tools whose results this method actually reads. Empty means none.
    reads_tools: tuple[str, ...]
    body: str


SKILL_SPECS: tuple[SkillSpec, ...] = (
    SkillSpec(
        id="learning-diagnosis",
        version="1",
        summary="先取最小证据判断下一步值不值得探测，缺证据就保持未知；不会开头就示范第一步。",
        applies_when=("no_reliable_evidence", "uncertainty_changes_next_action"),
        excludes_when=("learner_requested_direct_answer", "has_reliable_evidence"),
        context_requires=(),
        reads_tools=("review.task", "review.queue"),
        body="learning-diagnosis.md",
    ),
    SkillSpec(
        id="guided-explanation",
        version="1",
        summary="用主张+理由+例子讲清一个点；要求讲解就先讲解，不连续反问。",
        applies_when=("learner_wants_understanding", "learner_requested_direct_answer"),
        excludes_when=(),
        context_requires=(),
        reads_tools=("document.read_unit",),
        body="guided-explanation.md",
    ),
    SkillSpec(
        id="retrieval-practice",
        version="1",
        summary=(
            "当前线程出正式练习或引导「去中央作答」前加载。"
            "先独立回忆或应用再反馈，错答给错因与纠正，再错换法，并给可判定的迁移题。"
        ),
        applies_when=("learner_wants_check", "has_reliable_evidence"),
        excludes_when=("learner_requested_direct_answer",),
        context_requires=(),
        reads_tools=("review.task", "review.queue"),
        body="retrieval-practice.md",
    ),
    SkillSpec(
        id="learning-reflection",
        version="1",
        summary="让学员说出思路与卡点，把自评当作主观陈述；新问题先答，未完成的题保留。",
        applies_when=("learner_self_reports_doubt", "learner_reports_mistake"),
        excludes_when=(),
        context_requires=(),
        reads_tools=(),
        body="learning-reflection.md",
    ),
)

CATALOG: Mapping[str, SkillSpec] = MappingProxyType({spec.id: spec for spec in SKILL_SPECS})


def spec_for(skill_id: str) -> SkillSpec:
    """The declared spec, or ``KeyError`` - an unknown id is a programming error."""

    return CATALOG[skill_id]


__all__ = ["CATALOG", "SKILL_SPECS", "SkillSpec", "spec_for"]
