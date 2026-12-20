"""Teaching mode, skill compatibility, and correction approach ownership."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from app.services.agent.learner_turn import find_active


class TeachingMode(StrEnum):
    DIRECT_ANSWER = "direct_answer"
    GUIDED = "guided"
    INDEPENDENT_PRACTICE = "independent_practice"


class TeachingSkill(StrEnum):
    LEARNING_DIAGNOSIS = "learning-diagnosis"
    GUIDED_EXPLANATION = "guided-explanation"
    RETRIEVAL_PRACTICE = "retrieval-practice"
    LEARNING_REFLECTION = "learning-reflection"


BUILTIN_SKILLS: tuple[TeachingSkill, ...] = tuple(TeachingSkill)
DEFAULT_PERSONA_NAME = "知返"

CORRECTION_APPROACH_DIRECT = "direct"
CORRECTION_SWITCH_APPROACHES: tuple[str, ...] = (
    "contrast",
    "counterexample",
    "diagram",
    "worked_steps",
)
CORRECTION_APPROACHES: tuple[str, ...] = (
    CORRECTION_APPROACH_DIRECT,
    *CORRECTION_SWITCH_APPROACHES,
)
CORRECTION_APPROACH_LABELS: Mapping[str, str] = MappingProxyType({
    CORRECTION_APPROACH_DIRECT: "直接纠正",
    "contrast": "对照",
    "counterexample": "反例",
    "diagram": "图解",
    "worked_steps": "分步演示",
})


def correction_approach_for(consecutive_wrong: int) -> str:
    """The one approach the next correction turn must take.

    ``consecutive_wrong`` counts answered questions from the newest one backwards
    until the first answer that was not wrong; the current wrong answer is one of
    them. A first wrong answer is corrected directly; a repeat must change the
    explanation surface.
    """

    count = max(int(consecutive_wrong), 1)
    if count == 1:
        return CORRECTION_APPROACH_DIRECT
    return CORRECTION_SWITCH_APPROACHES[
        (count - 2) % len(CORRECTION_SWITCH_APPROACHES)
    ]


def switch_approach_names() -> str:
    """The switching approaches' learner-visible names, from the one table."""

    return "、".join(
        CORRECTION_APPROACH_LABELS[name] for name in CORRECTION_SWITCH_APPROACHES
    )

# Mode owns the interaction contract. Skill content is only combined where the
# pair has a coherent learning behavior; invalid pairs fail before prompt creation.
COMPATIBLE_SKILLS: Mapping[TeachingMode, frozenset[TeachingSkill]] = MappingProxyType({
    TeachingMode.DIRECT_ANSWER: frozenset({
        TeachingSkill.GUIDED_EXPLANATION,
        TeachingSkill.LEARNING_REFLECTION,
    }),
    TeachingMode.GUIDED: frozenset(BUILTIN_SKILLS),
    TeachingMode.INDEPENDENT_PRACTICE: frozenset({TeachingSkill.RETRIEVAL_PRACTICE}),
})


_DIRECT_ANSWER_REQUEST = re.compile(
    r"(?:(?:退出|停止|结束)(?:独立)?练习(?:[，,]\s*)?(?:(?:并且?|然后)[，,]?\s*)?)?"
    r"(?:(?:直接|立刻|马上|现在就?)\s*(?:告诉我|给我说?|说出|给出)|"
    r"(?:告诉我|给我|给出|说出|给)\s*(?:完整|最终)?(?:的)?\s*(?:答案|解答|解法|结果)|"
    r"give me the (?:full |complete )?answer|"
    r"show me the (?:full )?solution|"
    r"(?:just )?tell me the (?:full |complete )?(?:answer|solution)|"
    r"(?:just )?give me the (?:full |complete )?(?:answer|solution))",
    re.IGNORECASE,
)


def effective_teaching_mode(requested: TeachingMode, learner_request: str) -> TeachingMode:
    """A current, explicit request can end independent practice."""
    if find_active(_DIRECT_ANSWER_REQUEST, learner_request):
        return TeachingMode.DIRECT_ANSWER
    return requested


__all__ = [
    "BUILTIN_SKILLS", "COMPATIBLE_SKILLS", "CORRECTION_APPROACHES",
    "CORRECTION_APPROACH_LABELS", "CORRECTION_APPROACH_DIRECT",
    "CORRECTION_SWITCH_APPROACHES", "DEFAULT_PERSONA_NAME", "TeachingMode",
    "TeachingSkill", "correction_approach_for", "switch_approach_names",
]
