"""Retained-material review recovery classification for the daily queue."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import document_reading, fsrs_card_service, projection_identity
from app.storage import fsrs_repository
from app.storage.database import readonly_connection
from app.storage.repositories import get_document, get_learning_unit

if TYPE_CHECKING:
    from app.services.release_projection_service import TodayReviews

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


def recovery_message(reason: RecoveryReason, *, can_read: bool) -> str:
    if reason == "MATERIAL_CONTENT_CHANGED":
        if can_read:
            return (
                "资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，"
                "不能继续作答。"
            )
        return (
            "资料已重新解析，学习内容已变化；旧版章节已无法可靠读取，"
            "这张到期卡保留记录，不能继续作答。"
        )
    if can_read:
        return (
            "资料已重新解析，无法确认新旧内容一致；这张到期卡仅可回看旧版章节，"
            "不能继续作答。"
        )
    return "资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。"


def _connection_database_path(conn: sqlite3.Connection) -> Path | None:
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        if str(row[1]) == "main":
            value = str(row[2] or "")
            return Path(value) if value else None
    return None


def _unit_revision_readable(
    conn: sqlite3.Connection, unit: Any, document: Any
) -> bool:
    db_path = _connection_database_path(conn)
    if db_path is None:
        return False
    return document_reading.revision_blocks_are_readable(
        str(unit["document_id"]),
        str(unit["content_revision_id"] or ""),
        str(unit["source_refs_json"] or "[]"),
        str(document["file_path"]),
        db_path,
    )


def unit_revision_is_current(conn: sqlite3.Connection, learning_unit_id: str) -> bool:
    unit = get_learning_unit(conn, learning_unit_id)
    if unit is None:
        return False
    document = get_document(conn, str(unit["document_id"]))
    return document is not None and str(unit["content_revision_id"] or "") == str(
        document["current_content_revision_id"] or ""
    )


def unit_review_state(
    conn: sqlite3.Connection,
    learning_unit_id: str,
    *,
    comparison_cache: ComparisonCache | None = None,
    resolve_readability: bool = True,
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
        reason: RecoveryReason = "MATERIAL_CONTENT_CHANGED"
    else:
        reason = "SOURCE_NOT_READABLE"
    can_read = (
        _unit_revision_readable(conn, unit, document)
        if resolve_readability
        else False
    )
    return UnitReviewState(False, True, can_read, reason)


DueSlotDisposition = Literal[
    "current", "retained_same_content", "recoverable", "skip"
]


def classify_due_slot(
    conn: sqlite3.Connection,
    target: fsrs_card_service.ReviewTarget,
    unit_current: bool,
    comparison_cache: ComparisonCache | None = None,
) -> DueSlotDisposition:
    """The daily queue's single rule for one ranked due slot."""
    if target.kind != fsrs_card_service.TARGET_UNIT or unit_current:
        return "current"
    state = unit_review_state(
        conn, str(target.learning_unit_id),
        comparison_cache=comparison_cache, resolve_readability=False,
    )
    if state.view_only:
        return "recoverable"
    return "retained_same_content" if state.answerable else "skip"


def unit_revision_is_equivalent(
    conn: sqlite3.Connection, learning_unit_id: str
) -> bool:
    """Whether a revision is current or provably same-content."""
    return unit_review_state(
        conn, learning_unit_id, resolve_readability=False
    ).answerable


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
    can_read = state.can_read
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
        can_read=can_read,
        reason=reason,
        message=recovery_message(reason, can_read=can_read),
    )


def reviewed_targets_today(
    conn: sqlite3.Connection, current_utc: datetime
) -> set[str]:
    midnight = current_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    return fsrs_repository.reviewed_release_targets_since(
        conn, midnight.isoformat(), current_utc.isoformat()
    )


def read_recoverable_review_card(
    card_id: str,
    *,
    db_path: Path | str | None = None,
    now: datetime | None = None,
) -> RecoverableReview | None:
    """Read one view-only card directly; list truncation never hides its detail."""
    current = datetime.now(UTC) if now is None else now
    current_utc = current.astimezone(UTC)
    midnight = current_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        due_cards = fsrs_repository.list_due_cards(conn, current_utc.isoformat())
        card = next((row for row in due_cards if str(row["id"]) == card_id), None)
        if card is None:
            return None
        target = fsrs_card_service.review_target(card)
        if target.kind != fsrs_card_service.TARGET_UNIT:
            return None
        reviewed = fsrs_repository.reviewed_release_targets_since(
            conn, midnight.isoformat(), current_utc.isoformat()
        )
        if target.key in reviewed:
            return None
        canonical = next(
            (
                row
                for row in due_cards
                if fsrs_card_service.review_target(row).key == target.key
            ),
            None,
        )
        if canonical is None or str(canonical["id"]) != card_id:
            return None
        unit_id = str(target.learning_unit_id)
        state = unit_review_state(conn, unit_id)
        if not state.view_only:
            return None
        return recoverable_review(
            conn,
            card_id=card_id,
            unit_id=unit_id,
            unit_title=str(card["unit_title"] or ""),
            due_at=str(card["due_at"]),
            state=state,
        )


def queue_identity(
    reviews: TodayReviews, *, limit: int, as_of: datetime
) -> dict[str, Any]:
    """The identity of every row the queue read actually consumed.

    Three surfaces make up one queue: the ranked due cards, the recoverable
    retained-material cards, and the unit-less pack items needing review. They
    are stamped together because a surface that reads one of them has to be
    comparable with a surface that reads another. Titles, prompt summaries and
    the remaining-capacity arithmetic stay out: they are rendered or derived,
    and a model-written title must never move a fingerprint.
    """
    tokens: list[dict[str, Any]] = [
        {
            "kind": "due",
            "cardId": item.card_id,
            "targetKind": item.target_kind,
            "learningUnitId": item.learning_unit_id,
            "objectiveVersionId": item.objective_version_id,
            "dueAt": item.due_at,
            "materialState": item.material_state,
        }
        for item in reviews.items
    ]
    tokens.extend(
        {
            "kind": "recoverable",
            "cardId": entry.card_id,
            "targetKind": entry.target_kind,
            "learningUnitId": entry.learning_unit_id,
            "objectiveVersionId": entry.objective_version_id,
            "dueAt": entry.due_at,
            "contentRevisionId": entry.content_revision_id,
            "reason": entry.reason,
        }
        for entry in reviews.recoverable
    )
    tokens.extend(
        {
            "kind": "needs_review",
            "threadId": entry.thread_id,
            "itemId": entry.item_id,
            "lastRevealedAt": entry.last_revealed_at,
        }
        for entry in reviews.needs_review
    )
    from app.services import release_projection_service as service

    return projection_identity.descriptor(
        kind="release_today_queue",
        version=service.TodayReviews.QUEUE_PROJECTION_VERSION,
        identity=tokens,
        as_of=as_of.isoformat(),
        scope={"limit": limit, "reported": len(tokens)},
    )


def read_today_reviews(
    *,
    limit: int | None = None,
    db_path: Path | str | None = None,
    now: datetime | None = None,
):
    """Leave deferred cards due for a future ranked queue."""
    from app.services import release_projection_service as service

    current = datetime.now(UTC) if now is None else now
    resolved_limit = service.DAILY_REVIEW_LIMIT if limit is None else limit
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        reviews = service.select_today_reviews_in_connection(
            conn, limit=resolved_limit, now=current
        )
    return replace(
        reviews,
        identity=queue_identity(reviews, limit=resolved_limit, as_of=current),
    )


def read_due_review_card(
    card_id: str,
    *,
    db_path: Path | str | None = None,
    now: datetime | None = None,
):
    """Read one card from today's limited queue without writing anything."""
    from app.services import release_projection_service as service

    current = datetime.now(UTC) if now is None else now
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        today = service.select_today_reviews_in_connection(
            conn, limit=service.DAILY_REVIEW_LIMIT, now=current
        )
    return next((item for item in today.items if item.card_id == card_id), None)
