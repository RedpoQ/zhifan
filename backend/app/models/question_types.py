"""Canonical question type normalization helpers."""

from __future__ import annotations

from typing import Final

CONCEPT_RECALL: Final = "concept_recall"
UNDERSTANDING: Final = "understanding"
APPLICATION: Final = "application"
JUDGMENT: Final = "judgment"
SINGLE_CHOICE: Final = "single_choice"
MULTIPLE_CHOICE: Final = "multiple_choice"
EVIDENCE_TRACING: Final = "evidence_tracing"
#: A prompt the learner answers in their own words and nothing compares.
#:
#: It is a real Question row (its stem is the one copy of the text a card shows),
#: but it has no criterion, so it is never judged and never scheduled for review
#: (#518). It is a type of its own rather than "a question with no
#: ``practiceQuestionId``": a prompt that cannot be judged must say so, instead of
#: looking exactly like a practice question whose card was never bound.
OPEN_DISCUSSION: Final = "open_discussion"

DEFAULT_QUESTION_TYPE: Final = CONCEPT_RECALL

QUESTION_TYPE_LABELS: Final[dict[str, str]] = {
    CONCEPT_RECALL: "回忆题",
    UNDERSTANDING: "概念理解题",
    APPLICATION: "应用迁移题",
    JUDGMENT: "概念判断题",
    SINGLE_CHOICE: "单选题",
    MULTIPLE_CHOICE: "多选题",
    EVIDENCE_TRACING: "依据追溯题",
    OPEN_DISCUSSION: "开放讨论题",
}

_QUESTION_TYPE_ALIASES: Final[dict[str, str]] = {
    "回忆题": CONCEPT_RECALL,
    "基础回忆题": CONCEPT_RECALL,
    "短答": CONCEPT_RECALL,
    "短答题": CONCEPT_RECALL,
    "recall": CONCEPT_RECALL,
    "short-answer": CONCEPT_RECALL,
    "short answer": CONCEPT_RECALL,
    CONCEPT_RECALL: CONCEPT_RECALL,
    "理解题": UNDERSTANDING,
    "概念理解题": UNDERSTANDING,
    UNDERSTANDING: UNDERSTANDING,
    "应用题": APPLICATION,
    "应用迁移题": APPLICATION,
    "变通题": APPLICATION,
    APPLICATION: APPLICATION,
    "判断题": JUDGMENT,
    "概念判断题": JUDGMENT,
    "judgment": JUDGMENT,
    "judgement": JUDGMENT,
    "true_false": JUDGMENT,
    "单选题": SINGLE_CHOICE,
    "选择题": SINGLE_CHOICE,
    SINGLE_CHOICE: SINGLE_CHOICE,
    "choice": SINGLE_CHOICE,
    "多选题": MULTIPLE_CHOICE,
    "multiple_choice": MULTIPLE_CHOICE,
    "multi_choice": MULTIPLE_CHOICE,
    "依据追溯题": EVIDENCE_TRACING,
    "证据追溯题": EVIDENCE_TRACING,
    "evidence_tracing": EVIDENCE_TRACING,
    "evidence": EVIDENCE_TRACING,
    "开放讨论题": OPEN_DISCUSSION,
    "开放讨论": OPEN_DISCUSSION,
    "讨论题": OPEN_DISCUSSION,
    "open discussion": OPEN_DISCUSSION,
    OPEN_DISCUSSION: OPEN_DISCUSSION,
}


def _canonicalize_lookup_key(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    return text.replace("-", " ").replace("_", " ")


_QUESTION_TYPE_ALIASES_BY_KEY: Final[dict[str, str]] = {
    _canonicalize_lookup_key(alias): canonical
    for alias, canonical in _QUESTION_TYPE_ALIASES.items()
}


def normalize_question_type(value: str | None) -> str:
    lookup_key = _canonicalize_lookup_key(value)
    if not lookup_key:
        return DEFAULT_QUESTION_TYPE
    return _QUESTION_TYPE_ALIASES_BY_KEY.get(lookup_key, DEFAULT_QUESTION_TYPE)


def question_type_label(value: str | None) -> str:
    canonical = normalize_question_type(value)
    return QUESTION_TYPE_LABELS.get(canonical, QUESTION_TYPE_LABELS[DEFAULT_QUESTION_TYPE])


def counts_toward_review(value: str | None) -> bool:
    """Whether an answer to this question can become reviewable evidence.

    One rule, stated once, read by both owners that schedule reviews: the card
    follow-up (``review_sessions`` / ``review_schedules``) and the coach review's
    own basis. An open discussion prompt measures nothing - there is no criterion
    to compare an answer with - so it is excluded by **type**, not by "the card
    happens to carry no practice question". Any other type is a practice question
    and keeps the existing path.
    """

    return normalize_question_type(value) != OPEN_DISCUSSION
