"""Read-side projection for timed self-tests (Issue #872).

Owns how a persisted self-test row becomes a learner-visible shape: the
pre-submit delivery item, the progress counts and the post-submit feedback
item, plus the single rule for when a saved draft counts as an answer. The
service keeps session state, validation and submission; the API keeps protocol
mapping.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.models.question_delivery import learner_delivery, learner_delivery_stem
from app.models.question_types import normalize_question_type
from app.services.answer_review_service import attempt_review_projection_in_connection
from app.storage import get_answer_attempt


def json_object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def json_list(value: object) -> list[Any]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def source_refs(question: object) -> list[dict[str, Any]]:
    return [
        {key: ref.get(key) for key in ("page", "excerpt", "chunkId")}
        for ref in json_list(question["source_refs_json"]) if isinstance(ref, dict)
    ]


def has_answer_draft(answer: str, payload: Mapping[str, Any]) -> bool:
    """Whether a saved draft counts as an answer.

    A draft counts when it carries answer text or non-empty extra answer data:
    the Answer owner also reads the text from ``answerPayload["text"]``. Every
    place that decides "is this item answered" (progress counts, feedback
    status, submission) uses this one rule, so a draft the update endpoint
    accepted is never silently reported as unanswered at submission.
    """
    return bool(answer.strip() or payload)


def delivery_item(item: sqlite3.Row, question: sqlite3.Row) -> dict[str, Any]:
    interaction_mode, options = learner_delivery(question)
    stem = learner_delivery_stem(question)
    return {
        "id": str(item["id"]),
        "sequence": int(item["sequence"]),
        "questionId": str(item["question_id"]),
        "type": normalize_question_type(question["type"]),
        "interactionMode": interaction_mode,
        "stem": stem,
        "options": [
            {"key": str(option.get("key") or ""), "text": str(option.get("text") or "")}
            for option in options
        ],
        "difficulty": question["difficulty"],
        "draftAnswer": str(item["draft_answer"] or ""),
        "draftAnswerPayload": json_object(item["draft_answer_payload_json"]),
        "markedDoubt": bool(item["marked_doubt"]),
        "skipped": bool(item["skipped"]),
    }


def item_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    answered = sum(
        1 for item in items
        if not item["skipped"] and has_answer_draft(
            item["draftAnswer"], item["draftAnswerPayload"]
        )
    )
    skipped = sum(1 for item in items if item["skipped"])
    return {
        "total": len(items),
        "answered": answered,
        "skipped": skipped,
        "unanswered": len(items) - answered - skipped,
        "markedDoubt": sum(1 for item in items if item["markedDoubt"]),
    }


def feedback_item(
    conn: sqlite3.Connection, item: sqlite3.Row, question: sqlite3.Row
) -> dict[str, Any]:
    if item["skipped"]:
        status = "skipped"
    elif has_answer_draft(
        str(item["draft_answer"] or ""),
        json_object(item["draft_answer_payload_json"]),
    ):
        status = "answered"
    else:
        status = "unanswered"
    attempt = (
        get_answer_attempt(conn, str(item["attempt_id"]))
        if item["attempt_id"] is not None else None
    )
    result = str(attempt["result"]) if attempt is not None else None
    missing_points = (
        json_list(attempt["missing_points_json"]) if attempt is not None else []
    )
    evaluation = json_object(attempt["evaluation_json"]) if attempt is not None else {}
    review = None
    if attempt is not None:
        review = attempt_review_projection_in_connection(
            conn, str(attempt["id"])
        ).get("latestReview")
    return {
        "itemId": str(item["id"]),
        "questionId": str(item["question_id"]),
        "sequence": int(item["sequence"]),
        "status": status,
        "result": result,
        "attemptId": str(attempt["id"]) if attempt is not None else None,
        "markedDoubt": bool(item["marked_doubt"]),
        "skipped": bool(item["skipped"]),
        "missingPoints": [str(point) for point in missing_points],
        "errorReason": (
            str(attempt["error_reason"] or "") if attempt is not None else ""
        ),
        "evaluation": {
            key: value for key, value in evaluation.items()
            if key in {"interactionMode", "matchRatio"}
        },
        "explanation": str(question["explanation"] or ""),
        "sourceRefs": source_refs(question),
        "review": review,
    }
