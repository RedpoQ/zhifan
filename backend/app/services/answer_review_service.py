"""Append-only reviews for judged Answer Attempts.

The original Question, Attempt, and judgment remain the immutable facts. A
review appends a record that snapshots the original judgment and states the
review verdict plus an explicit explanation of every affected derived state.
The overlay policy never rewrites an FSRS schedule, weakness row, or Evidence
interpretation; those owners keep their existing write paths.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage import (
    connection,
    get_answer_attempt,
    get_answer_attempt_derived_state,
    get_answer_attempt_review_by_key,
    get_learning_unit,
    get_question,
    insert_answer_attempt_review,
    list_answer_attempt_reviews,
)

REVIEW_VERDICTS: tuple[str, ...] = ("upheld", "overturned", "ambiguous")
IMPACT_POLICY = "overlay_explanation"
WHY_NOT_RETROACTIVE = (
    "历史原创事实（answer_attempts、questions）与既有派生状态行均保持原值；"
    "复核是覆盖层记录，不重放评分、不溯改 FSRS 排期、弱点行或证据账本。"
)


class AnswerReviewError(ValueError):
    pass


class AnswerReviewValidationError(AnswerReviewError):
    pass


class AnswerReviewNotFound(AnswerReviewError):
    pass


class AnswerReviewConflict(AnswerReviewError):
    pass


@dataclass(frozen=True, slots=True)
class AttemptReview:
    id: str
    attempt_id: str
    original_result: str
    original_judgment: dict[str, Any]
    verdict: str
    reason: str
    derived_state_impact: dict[str, Any]
    idempotency_key: str
    request_fingerprint: str
    created_at: str
    replayed: bool = False


def _json(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError, ValueError):
        return fallback
    return parsed


def _original_judgment(attempt: Any) -> dict[str, Any]:
    evaluation = _json(attempt["evaluation_json"], {})
    missing_points = _json(attempt["missing_points_json"], [])
    return {
        "result": str(attempt["result"]),
        "missingPoints": [str(item) for item in missing_points]
        if isinstance(missing_points, list)
        else [],
        "errorReason": str(attempt["error_reason"] or ""),
        "evaluation": evaluation if isinstance(evaluation, dict) else {},
        "recordedAt": str(attempt["created_at"]),
    }


def review_fingerprint(attempt_id: str, verdict: str, reason: str) -> str:
    canonical = json.dumps(
        {
            "attemptId": attempt_id,
            "verdict": verdict,
            "reason": reason.strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _derived_state_impact(
    conn: Any,
    *,
    attempt: Any,
    question: Any,
    verdict: str,
) -> dict[str, Any]:
    attempt_id = str(attempt["id"])
    derived = get_answer_attempt_derived_state(
        conn,
        attempt_id=attempt_id,
        question_id=str(attempt["question_id"]),
    )
    fsrs_history = list(derived["fsrsHistory"])
    release_card = derived["releaseCard"]
    weakness_rows = list(derived["weaknessRows"])
    fsrs_cards = {
        str(row["card_id"])
        for row in fsrs_history
        if row.get("card_id") is not None
    }
    if isinstance(release_card, dict) and release_card.get("card_id") is not None:
        fsrs_cards.add(str(release_card["card_id"]))
    fsrs_cards = sorted(fsrs_cards)
    weakness_ids = [str(row["id"]) for row in weakness_rows]
    affecting_rows = [
        str(row["id"]) for row in weakness_rows if str(row["attempt_id"]) == attempt_id
    ]
    fsrs_present = bool(fsrs_cards or release_card)
    weakness_present = bool(weakness_ids)
    follow_up = {
        "upheld": (
            "后续读取仍以复核后的 upheld 覆盖层展示，原判与原答保持可读；"
            "派生状态不因复核推进。"
        ),
        "overturned": (
            "后续读取以 overturned 覆盖层标明原判有误；原判与原答保持可读，"
            "既有排期、弱点与证据不溯改，直到新作答产生新事实。"
        ),
        "ambiguous": (
            "后续读取以 ambiguous 覆盖层标明题目存在歧义或多解；原判与原答保持可读，"
            "既有排期、弱点与证据不溯改，直到新作答产生新事实。"
        ),
    }[verdict]
    return {
        "policy": IMPACT_POLICY,
        "retroactive": False,
        "affectedStates": [
            {
                "state": "review_schedule",
                "owner": "fsrs_card_service",
                "present": fsrs_present,
                "cardIds": fsrs_cards,
                "fsrsHistoryRows": len(fsrs_history),
                "releaseCardId": (
                    str(release_card["card_id"])
                    if isinstance(release_card, dict)
                    else None
                ),
                "reason": (
                    "已存在的 FSRS 卡片排期与 fsrs_review_history 保持已提交原值；"
                    "复核不重放评分、不改期。"
                    if fsrs_present
                    else "此 Attempt 未产生 FSRS 排期或复习历史，无排期可改。"
                ),
            },
            {
                "state": "weakness",
                "owner": "weakness_write_service",
                "present": weakness_present,
                "weaknessItemIds": weakness_ids,
                "referencingAttemptItemIds": affecting_rows,
                "reason": (
                    "弱点行保持既有写入结果；本复核不提供撤回或重开入口，也不改写弱点行。"
                    if weakness_present
                    else "此题目没有已写入的弱点行，无弱点状态可改。"
                ),
            },
            {
                "state": "evidence",
                "owner": "evidence_interpretation_service",
                "present": True,
                "objectiveVersionId": question["objective_version_id"],
                "reason": (
                    "证据账本从保持不变的 answer_attempts 派生；复核不写入证据账本，"
                    "也不改 evidence_interpretation_service 的版本化解释语义。"
                ),
            },
        ],
        "whyNotRetroactive": WHY_NOT_RETROACTIVE,
        "followUpImpact": follow_up,
    }


def _record_from_row(row: Any, *, replayed: bool = False) -> AttemptReview:
    return AttemptReview(
        id=str(row["id"]),
        attempt_id=str(row["attempt_id"]),
        original_result=str(row["original_result"]),
        original_judgment=_json(row["original_judgment_json"], {}),
        verdict=str(row["verdict"]),
        reason=str(row["reason"]),
        derived_state_impact=_json(row["derived_state_impact_json"], {}),
        idempotency_key=str(row["idempotency_key"]),
        request_fingerprint=str(row["request_fingerprint"]),
        created_at=str(row["created_at"]),
        replayed=replayed,
    )


def _normalized_review_inputs(
    *, verdict: str, reason: str, idempotency_key: str
) -> tuple[str, str, str]:
    normalized_verdict = verdict.strip()
    if normalized_verdict not in REVIEW_VERDICTS:
        raise AnswerReviewValidationError(
            "复核结论必须是 upheld、overturned 或 ambiguous。"
        )
    normalized_reason = reason.strip()
    if not normalized_reason:
        raise AnswerReviewValidationError("复核原因不能为空。")
    normalized_key = idempotency_key.strip()
    if not normalized_key:
        raise AnswerReviewValidationError("复核幂等键不能为空。")
    return normalized_verdict, normalized_reason, normalized_key


def append_attempt_review(
    attempt_id: str,
    *,
    verdict: str,
    reason: str,
    idempotency_key: str,
    db_path: Path | str,
    document_id: str | None = None,
    now: datetime | None = None,
) -> AttemptReview:
    """Append one review or replay the committed row for the same idempotency key."""
    normalized_verdict, normalized_reason, normalized_key = _normalized_review_inputs(
        verdict=verdict, reason=reason, idempotency_key=idempotency_key
    )
    fingerprint = review_fingerprint(attempt_id, normalized_verdict, normalized_reason)
    resolved_timestamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            attempt = get_answer_attempt(conn, attempt_id)
            if attempt is None:
                raise AnswerReviewNotFound("作答记录不存在。")
            question = get_question(conn, str(attempt["question_id"]))
            if question is None:
                raise AnswerReviewNotFound("作答对应的题目不存在。")
            if document_id is not None:
                unit = get_learning_unit(conn, str(question["learning_unit_id"]))
                if unit is None or str(unit["document_id"]) != document_id:
                    raise AnswerReviewNotFound("该资料下不存在这次作答。")
            existing = get_answer_attempt_review_by_key(
                conn, attempt_id=attempt_id, idempotency_key=normalized_key
            )
            if existing is not None:
                if str(existing["request_fingerprint"]) != fingerprint:
                    raise AnswerReviewConflict("同一幂等键不能用于不同的复核内容。")
                conn.commit()
                return _record_from_row(existing, replayed=True)
            original = _original_judgment(attempt)
            impact = _derived_state_impact(
                conn, attempt=attempt, question=question, verdict=normalized_verdict
            )
            review_id = f"review-{uuid.uuid4().hex[:12]}"
            insert_answer_attempt_review(
                conn,
                id=review_id,
                attempt_id=attempt_id,
                original_result=str(original["result"]),
                original_judgment_json=json.dumps(original, ensure_ascii=False),
                verdict=normalized_verdict,
                reason=normalized_reason,
                derived_state_impact_json=json.dumps(impact, ensure_ascii=False),
                idempotency_key=normalized_key,
                request_fingerprint=fingerprint,
                created_at=resolved_timestamp,
            )
            row = get_answer_attempt_review_by_key(
                conn, attempt_id=attempt_id, idempotency_key=normalized_key
            )
            conn.commit()
            if row is None:
                raise RuntimeError("review row disappeared inside its transaction")
            return _record_from_row(row)
        except Exception:
            conn.rollback()
            raise


def attempt_review_projection_in_connection(
    conn: Any, attempt_id: str
) -> dict[str, Any]:
    """Project latest review while listing every appended review for one Attempt."""
    rows = list_answer_attempt_reviews(conn, attempt_id)
    records = [_record_from_row(row) for row in rows]
    latest = records[0] if records else None
    return {
        "attemptId": attempt_id,
        "latestReview": _review_dict(latest) if latest is not None else None,
        "reviews": [_review_dict(record) for record in records],
    }


def _review_dict(review: AttemptReview) -> dict[str, Any]:
    return {
        "id": review.id,
        "attemptId": review.attempt_id,
        "originalResult": review.original_result,
        "originalJudgment": review.original_judgment,
        "verdict": review.verdict,
        "reason": review.reason,
        "derivedStateImpact": review.derived_state_impact,
        "idempotencyKey": review.idempotency_key,
        "fingerprint": review.request_fingerprint,
        "createdAt": review.created_at,
        "replayed": review.replayed,
    }


def get_attempt_review_projection(
    attempt_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    from app.storage.database import get_readonly_connection

    with get_readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        return attempt_review_projection_in_connection(conn, attempt_id)
