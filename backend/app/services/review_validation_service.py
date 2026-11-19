"""E2 post-review validation using the original linked Question."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.answer_service import submit_answer_in_connection, submission_fingerprint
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
    insert_review_validation_attempt,
    update_review_task_validation,
    update_weakness_review_status,
    update_weakness_item,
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


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
    timestamp = _now()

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
            # a task status change. Recall-shaped tasks never reach here
            # (_load_association rejects a missing WeaknessItem first).
            if task["weakness_item_id"] is not None:
                raise LegacyWeaknessReviewTaskReadOnlyError(review_task_id=review_task_id)

            require_current_unit(conn, str(task["learning_unit_id"]))
            status = str(task["status"])
            if status != AWAITING_VALIDATION:
                raise ReviewValidationTransitionError(status)

            result = submit_answer_in_connection(
                conn,
                str(question["id"]),
                answer,
                answer_payload=payload,
                timestamp=timestamp,
                sync_weakness=False,
                action=action,
                provenance="review_validation_api",
            )
            if result is None:
                raise ReviewValidationAssociationError(
                    "复习任务关联的原始题目已不存在，请返回队列重新处理。"
                )

            if result.observation["observationKind"] == "performance" and result.result in {"wrong", "partial"}:
                update_weakness_item(
                    conn,
                    id=str(task["weakness_item_id"]),
                    attempt_id=result.attempt_id,
                    missing_point=(
                        result.missing_points[0] if result.missing_points else ""
                    ),
                    error_reason=result.error_reason,
                    source_refs_json=json.dumps(
                        _json(question["source_refs_json"], []),
                        ensure_ascii=False,
                    ),
                    updated_at=timestamp,
                )

            insert_review_validation_attempt(
                conn,
                answer_attempt_id=result.attempt_id,
                review_task_id=review_task_id,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                result=result.result,
                created_at=timestamp,
            )
            next_status = _submission_status(result.result, {"formatVersion": 2, **result.observation})
            if not update_review_task_validation(
                conn,
                review_task_id=review_task_id,
                expected_status=AWAITING_VALIDATION,
                next_status=next_status,
                validation_attempt_id=result.attempt_id,
                validation_result=result.result,
                validated_at=timestamp,
            ):
                raise ReviewValidationTransitionError(status)

            if result.observation["observationKind"] == "performance":
                update_weakness_review_status(
                    conn,
                    weakness_item_id=str(task["weakness_item_id"]),
                    review_status=next_status,
                    updated_at=timestamp,
                )
            refreshed = get_review_task_record(conn, review_task_id)
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise

    assert refreshed is not None
    return ValidationSubmission(
        review_task_id=review_task_id,
        attempt_id=result.attempt_id,
        result=result.result,
        missing_points=result.missing_points,
        error_reason=result.error_reason,
        explanation=str(question["explanation"] or ""),
        source_refs=[
            item
            for item in _json(question["source_refs_json"], [])
            if isinstance(item, dict)
        ],
        evaluation=result.evaluation,
        task_status=str(refreshed["status"]),
        validation_count=int(refreshed["validation_count"] or 0),
        validated_at=str(refreshed["validated_at"]) if refreshed["validated_at"] else None,
        replayed=False,
        observation=result.observation,
    )
