"""Retained-material review recovery classification for the daily queue."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import document_reading, fsrs_card_service
from app.storage.repositories import get_document, get_learning_unit

RecoveryReason = Literal["MATERIAL_CONTENT_CHANGED", "SOURCE_NOT_READABLE"]
ComparisonCache = dict[
    tuple[str, str, str], document_reading.RevisionContentComparison
]


@dataclass(frozen=True)
class RecoverableReview:
    card_id: str
    target_kind: fsrs_card_service.ReviewTargetKind
    learning_unit_id: str | None
    objective_version_id: str | None
    unit_title: str
    due_at: str
    document_id: str | None
    content_revision_id: str | None
    can_read: bool
    reason: RecoveryReason
    message: str


@dataclass(frozen=True)
class UnitReviewState:
    answerable: bool
    view_only: bool
    can_read: bool
    reason: RecoveryReason | None


def recovery_message(reason: RecoveryReason) -> str:
    if reason == "MATERIAL_CONTENT_CHANGED":
        return (
            "资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，"
            "不能继续作答。"
        )
    return "资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。"


def unit_review_state(
    conn: sqlite3.Connection,
    learning_unit_id: str,
    *,
    comparison_cache: ComparisonCache | None = None,
) -> UnitReviewState:
    unit = get_learning_unit(conn, learning_unit_id)
    if unit is None or unit["status"] in HIDDEN_UNIT_STATUSES:
        return UnitReviewState(False, False, False, None)
    document = get_document(conn, str(unit["document_id"]))
    if document is None:
        return UnitReviewState(False, False, False, None)
    unit_revision = str(unit["content_revision_id"] or "")
    current_revision = str(document["current_content_revision_id"] or "")
    if unit_revision == current_revision:
        return UnitReviewState(True, False, True, None)
    key = (str(unit["document_id"]), unit_revision, current_revision)
    comparison = None if comparison_cache is None else comparison_cache.get(key)
    if comparison is None:
        comparison = document_reading.compare_revision_contents(
            str(unit["document_id"]),
            unit_revision,
            current_revision,
            str(document["file_path"]),
        )
        if comparison_cache is not None:
            comparison_cache[key] = comparison
    if comparison == "equivalent":
        return UnitReviewState(True, False, True, None)
    if comparison == "different":
        return UnitReviewState(False, True, True, "MATERIAL_CONTENT_CHANGED")
    return UnitReviewState(False, True, False, "SOURCE_NOT_READABLE")


def unit_revision_is_equivalent(
    conn: sqlite3.Connection, learning_unit_id: str
) -> bool:
    """Whether a revision is current or provably same-content."""
    return unit_review_state(conn, learning_unit_id).answerable


def retained_allowed(
    conn: sqlite3.Connection, question_row: Any, review_preflight: Any
) -> bool:
    unit_id = question_row["learning_unit_id"]
    return (
        review_preflight is not None
        and unit_id is not None
        and unit_revision_is_equivalent(conn, str(unit_id))
    )


def recoverable_review(
    conn: sqlite3.Connection,
    *,
    card_id: str,
    unit_id: str,
    unit_title: str,
    due_at: str,
    state: UnitReviewState,
) -> RecoverableReview:
    unit = get_learning_unit(conn, unit_id)
    reason = state.reason or "SOURCE_NOT_READABLE"
    return RecoverableReview(
        card_id=card_id,
        target_kind="unit",
        learning_unit_id=unit_id,
        objective_version_id=None,
        unit_title=unit_title,
        due_at=due_at,
        document_id=str(unit["document_id"]) if unit is not None else None,
        content_revision_id=(
            str(unit["content_revision_id"]) if unit is not None else None
        ),
        can_read=state.can_read,
        reason=reason,
        message=recovery_message(reason),
    )
