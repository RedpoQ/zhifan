"""What a built-in teaching skill declares, before any prose is loaded.

There is no discovery here on purpose. The skills ship with the product, the
catalog is a static mapping, and the prose lives in this package as ``*.md``.
DSH's own ``skill`` / ``skill-filesystem`` / ``tool-skill`` modules stay disabled
by the runtime convergence patch: a dynamic registry that reads the user's
filesystem would re-open a boundary the 2026-11-15 security acceptance closed, so
the skill surface is data in the repository, not something found at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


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
        summary="先取最小证据判断下一步值不值得探测，缺证据就保持未知。",
        applies_when=("no_reliable_evidence", "uncertainty_changes_next_action"),
        excludes_when=("learner_requested_direct_answer", "has_reliable_evidence"),
        context_requires=(),
        reads_tools=("review.task", "review.queue"),
        body="learning-diagnosis.md",
    ),
    SkillSpec(
        id="guided-explanation",
        version="1",
        summary="用主张+理由+例子讲清一个点，并在可用处停一步等学员接下去。",
        applies_when=("learner_wants_understanding", "learner_requested_direct_answer"),
        excludes_when=(),
        context_requires=(),
        reads_tools=("document.read_unit",),
        body="guided-explanation.md",
    ),
    SkillSpec(
        id="retrieval-practice",
        version="1",
        summary="先让学员独立回忆或应用，再给反馈；提示后答对必须与独立答对分开。",
        applies_when=("learner_wants_check", "has_reliable_evidence"),
        excludes_when=("learner_requested_direct_answer",),
        context_requires=(),
        reads_tools=("review.task", "review.queue"),
        body="retrieval-practice.md",
    ),
    SkillSpec(
        id="learning-reflection",
        version="1",
        summary="让学员说出自己的思路与卡点，把自评当作主观陈述而不是判定。",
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
