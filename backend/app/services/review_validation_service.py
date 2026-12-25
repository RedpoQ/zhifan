"""E2 post-review validation: the frozen write path and its replay.

The E2 submission write retired with the weakness queue (R1-005 phase 1): every
review task this module can load owns a WeaknessItem, so a new submission is
refused with ``LEGACY_WEAKNESS_READ_ONLY`` and writes nothing. What stays live is
the read of the validation question and the verbatim replay of a validation
committed before the freeze.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.answer_service import submission_fingerprint
from app.services.review_task_service import LegacyWeaknessReviewTaskReadOnlyError
from app.models.question_delivery import learner_delivery, learner_delivery_stem
from app.models.question_types import normalize_question_type
from app.storage.history import require_current_unit, is_current_unit, learner_observation

from app.storage import (
    connection,
    get_learning_unit,
    get_question,
    get_readonly_connection,
    get_review_task_record,
    get_review_validation_attempt_by_key,
    get_weakness_item,
)

AWAITING_VALIDATION = "awaiting_validation"
VALIDATED = "validated"
PENDING = "pending"


class ReviewValidationError(ValueError):
    pass


class ReviewValidationTransitionError(ReviewValidationError):
    def __init__(self, current_status: str) -> None:
        self.current_status = current_status
        super().__init__(f"cannot validate review task from {current_status}")


class ReviewValidationAssociationError(ReviewValidationError):
    pass


class ReviewValidationIdempotencyConflict(ReviewValidationError):
    pass


@dataclass(slots=True)
class ValidationQuestion:
    review_task_id: str
    question_id: str
    learning_unit_id: str
    type: str
    interaction_mode: str
    stem: str
    options: list[dict[str, str]]
    difficulty: str | None


@dataclass(slots=True)
class ValidationSubmission:
    review_task_id: str
    attempt_id: str
    result: str
    missing_points: list[str]
    error_reason: str
    explanation: str = ""
    source_refs: list[dict[str, Any]] = field(default_factory=list)
    evaluation: dict[str, Any] = field(default_factory=dict)
    task_status: str = PENDING
    validation_count: int = 0
    validated_at: str | None = None
    replayed: bool = False
    historical: bool = False
    observation: dict[str, Any] = field(default_factory=dict)


def _json(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return fallback


def _fingerprint(answer: str, answer_payload: dict[str, Any], action: str = "answer") -> str:
    """This path's name for the one shared submission fingerprint rule."""
    return submission_fingerprint(answer, answer_payload, action)


def _submission_status(result: str, context: dict[str, Any]) -> str:
    # Old committed outcomes retain their historical transition on replay.
    if result == "unknown" and context.get("formatVersion", 1) >= 2 and context.get("provenance") != "legacy_reconstruction":
        return AWAITING_VALIDATION
    return VALIDATED if result == "correct" else PENDING


def _load_association(
    conn: sqlite3.Connection,
    review_task_id: str,
) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    task = get_review_task_record(conn, review_task_id)
    if task is None:
        return None, None

    question = get_question(conn, str(task["question_id"]))
    weakness = get_weakness_item(conn, str(task["weakness_item_id"]))
    learning_unit = get_learning_unit(conn, str(task["learning_unit_id"]))
    source_attempt = conn.execute(
        "SELECT question_id FROM answer_attempts WHERE id = ?;",
        (str(task["source_attempt_id"]),),
    ).fetchone()
    weakness_attempt = conn.execute(
        "SELECT question_id FROM answer_attempts WHERE id = ?;",
        (str(weakness["attempt_id"]),),
    ).fetchone() if weakness is not None else None
    if (
        question is None
        or weakness is None
        or learning_unit is None
        or source_attempt is None
        or weakness_attempt is None
        or str(question["learning_unit_id"]) != str(task["learning_unit_id"])
        or str(weakness["question_id"]) != str(task["question_id"])
        or str(source_attempt["question_id"]) != str(task["question_id"])
        or str(weakness_attempt["question_id"]) != str(task["question_id"])
        or str(weakness["learning_unit_id"]) != str(task["learning_unit_id"])
        or str(weakness["document_id"]) != str(task["document_id"])
        or str(learning_unit["document_id"]) != str(task["document_id"])
    ):
        raise ReviewValidationAssociationError(
            "复习任务关联的原始题目或学习记录已损坏，请返回队列重新处理。"
        )
    return task, question


def get_review_validation_question(
    review_task_id: str,
    *,
    db_path: Path | str,
) -> ValidationQuestion | None:
    # Detail read: same read-only contract as the task list and task detail.
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        task, question = _load_association(conn, review_task_id)
        if task is None or question is None:
            return None
        require_current_unit(conn, str(task["learning_unit_id"]))
        status = str(task["status"])
        if status != AWAITING_VALIDATION:
            raise ReviewValidationTransitionError(status)
        interaction_mode, options = learner_delivery(question)
        return ValidationQuestion(
            review_task_id=review_task_id,
            question_id=str(question["id"]),
            learning_unit_id=str(question["learning_unit_id"]),
            type=normalize_question_type(question["type"]),
            interaction_mode=interaction_mode,
            stem=learner_delivery_stem(question),
            options=options,
            difficulty=str(question["difficulty"]) if question["difficulty"] else None,
        )


def submit_review_validation(
    review_task_id: str,
    *,
    answer: str,
    answer_payload: dict[str, Any] | None,
    idempotency_key: str,
    db_path: Path | str,
    action: str = "answer",
) -> ValidationSubmission | None:
    payload = answer_payload or {}
    fingerprint = _fingerprint(answer, payload, action)

    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            task = get_review_task_record(conn, review_task_id)
            if task is None:
                conn.rollback()
                return None

            task, question = _load_association(conn, review_task_id)
            if task is None or question is None:
                conn.rollback()
                return None

            existing = get_review_validation_attempt_by_key(
                conn,
                review_task_id=review_task_id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                if str(existing["request_fingerprint"]) != fingerprint:
                    raise ReviewValidationIdempotencyConflict(
                        "同一幂等键不能用于不同的验证答案。"
                    )
                historical = not is_current_unit(conn, str(task["learning_unit_id"]))
                existing_result = str(existing["result"])
                context = _json(existing["observation_context_json"], {})
                conn.commit()
                return ValidationSubmission(
                    review_task_id=review_task_id,
                    attempt_id=str(existing["answer_attempt_id"]),
                    result=existing_result,
                    missing_points=[str(item) for item in _json(existing["missing_points_json"], [])],
                    error_reason=str(existing["error_reason"] or ""),
                    explanation=str(existing["explanation"] or ""),
                    source_refs=[
                        item
                        for item in _json(existing["source_refs_json"], [])
                        if isinstance(item, dict)
                    ],
                    evaluation=_json(existing["evaluation_json"], {}),
                    task_status=_submission_status(existing_result, context),
                    validation_count=int(existing["validation_count"] or 0),
                    validated_at=str(existing["created_at"]),
                    replayed=True,
                    historical=historical,
                    observation=learner_observation(context),
                )

            # R1-005 phase 1: a WeaknessItem-backed task is history now. The
            # same-key replay above still returns the recorded result verbatim;
            # a new submission must not write an Attempt, a validation row, or
            # a task status change. `_load_association` only returns a task
            # whose ``weakness_item_id`` resolves to a WeaknessItem, so every
            # task that reaches this point is the frozen shape: the refusal is
            # unconditional, not a branch with a live path beside it.
            raise LegacyWeaknessReviewTaskReadOnlyError(review_task_id=review_task_id)
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
