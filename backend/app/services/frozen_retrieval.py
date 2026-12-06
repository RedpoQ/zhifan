"""The frozen whole-text criterion one objective-bound instrument is judged against.

The retrieval instrument is the one open-looking Question shape that does have a
standard: the exact accepted text sealed in its ObjectiveVersion, re-derived by
``retrieval_contract`` rather than scored by similarity. Reading that criterion
off a persisted row is a pure contract question, so it lives here instead of
inside the answer service that applies it.
"""

from __future__ import annotations

import json
from typing import Any

from app.services.retrieval_contract import validate_criterion

#: Identity of the whole-text criterion an objective-bound retrieval instrument is
#: judged against. It is the frozen ObjectiveVersion criterion, not a similarity
#: heuristic, so evaluation records it separately from ``text_contract_match``.
RETRIEVAL_CRITERION_IDENTITY = "frozen_objective_retrieval_text_set_v1"

#: Said when whole-text equality failed. A mismatch of this criterion is not a
#: claim that the learner's meaning was wrong, and the wording must not imply one.
RETRIEVAL_MISMATCH_MISSING_POINT = "提交的文本与冻结目标文本不完全一致。"
RETRIEVAL_MISMATCH_REASON = "逐字匹配未通过；这不等于作答在语义上错误。"


def retrieval_evaluation(outcome: str) -> dict[str, Any]:
    """What the frozen whole-text criterion did, without restating the answer."""

    return {
        "interactionMode": "text",
        "criterionType": "retrieval_text_set_v1",
        "criterionSource": RETRIEVAL_CRITERION_IDENTITY,
        "criterionResult": outcome,
    }


def frozen_retrieval_criterion(question_row: Any) -> dict[str, Any] | None:
    """The frozen whole-text criterion this Question was admitted with, or ``None``.

    Narrow on purpose. Only an objective-bound ``concept_recall`` instrument whose
    stored retrieval task matches its own stem, whose criterion validates, and
    whose accepted text is the stored answer qualifies. Every other shape - free
    text, legacy recall, self-checked recall, choice, open answer - returns
    ``None`` and keeps the existing ``unknown``/``not judged`` behaviour, so this
    never turns into a general text scorer and never loosens an open question.
    """

    if str(question_row["type"] or "").strip() != "concept_recall":
        return None
    if str(question_row["interaction_mode"] or "text").strip() != "text":
        return None
    if question_row["objective_version_id"] is None:
        return None
    stored = question_row["evaluation_json"]
    if not stored:
        return None
    try:
        evaluation = json.loads(str(stored))
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(evaluation, dict):
        return None
    task = evaluation.get("retrievalTask")
    if not isinstance(task, dict) or task.get("prompt") != question_row["stem"]:
        return None
    criterion = task.get("criterion")
    if not isinstance(criterion, dict) or criterion.get("type") != "retrieval_text_set_v1":
        return None
    try:
        validate_criterion(criterion)
    except (ValueError, TypeError, KeyError):
        return None
    required = criterion["requiredElements"]
    if len(required) != 1 or required[0]["acceptedTexts"][0] != str(question_row["answer"] or ""):
        return None
    return criterion
