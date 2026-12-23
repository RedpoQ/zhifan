"""Retained-material review recovery classification for the daily queue."""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import (
    document_reading,
    fsrs_card_service,
    projection_identity,
    today_needs_review,
)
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
    conn: sqlite3.Connection,
    unit: Any,
    document: Any,
    cache: document_reading.SidecarCache | None = None,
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
        cache,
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
    readability_cache: document_reading.SidecarCache | None = None,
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
        _unit_revision_readable(conn, unit, document, readability_cache)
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


def cut_recoverable_tokens(
    conn: sqlite3.Connection, slots: Sequence[tuple]
) -> list[dict[str, Any]]:
    """Identity of the retained-material rows the page cut removed.

    Readability is deliberately not resolved here: ``canRead`` and ``reason``
    follow from the revision the token already names, and resolving them for
    every retained card costs one evidence read per block per card on the text
    formats. The token shape is the same one a reported row uses, so the page
    size never moves the stamp.
    """
    tokens: list[dict[str, Any]] = []
    for due_at, card_id, unit_id, _unit_title in slots:
        unit = get_learning_unit(conn, unit_id)
        tokens.append(
            {
                "kind": "recoverable",
                "cardId": card_id,
                "learningUnitId": unit_id,
                "documentId": None if unit is None else str(unit["document_id"]),
                "contentRevisionId": (
                    None if unit is None else str(unit["content_revision_id"])
                ),
                "dueAt": due_at,
            }
        )
    return tokens


def queue_tokens(
    *,
    ranked: Sequence[tuple],
    recoverable: Sequence[RecoverableReview],
    needs_review: Sequence[Any],
    cut_recoverable: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """The identity of every row the queue read consumed, reported or not.

    ``ranked`` and ``recoverable_slots`` are the sets the read built before the
    daily capacity cut, so a card that the page never shows still moves the
    fingerprint: dropping it changes ``deferred_reason`` and ``remaining_today``,
    and a stamp that ignored it would report "same inputs" for two different
    reads. Each due token also carries the rank the page was cut on: the cut is
    ``ranked[:capacity]``, so a card that outranks another moves the page
    membership without changing any of its own fields. Titles, unit titles and
    prompt summaries stay out; a written title must never move a fingerprint.

    ``needs_review`` is the one surface that arrives already cut to its page by
    its owner (``today_needs_review``) and has no daily capacity of its own, so
    its tokens describe that page; unlike the due rows, a hidden extra item
    changes nothing else in the payload.

    Every retained-material row carries the same identity token whether the
    page reports it or cuts it, so ``scope.limit`` stays outside the hash and
    readability stays in the payload rather than in the fingerprint.

    Two facts stay out and are declared instead: how many targets were already
    reviewed today (``scope.reviewedCount``), which moves the capacity and so the
    page without being an identity of a row, and the order the caller ranked the
    rows in, which ``ranked`` decides by the keys this function does tokenise.
    """
    tokens: list[dict[str, Any]] = [
        {
            "kind": "due",
            "priority": priority,
            "cardId": due.card_id,
            "targetKind": due.target_kind,
            "learningUnitId": due.learning_unit_id,
            "objectiveVersionId": due.objective_version_id,
            "dueAt": due.due_at,
            "materialState": due.material_state,
            "coverage": (
                None
                if due.coverage is None
                else projection_identity.digest(due.coverage)
            ),
        }
        for priority, _due_at, _card_id, due in ranked
    ]
    tokens.extend(
        {
            "kind": "recoverable",
            "cardId": entry.card_id,
            "learningUnitId": entry.learning_unit_id,
            "documentId": entry.document_id,
            "dueAt": entry.due_at,
            "contentRevisionId": entry.content_revision_id,
        }
        for entry in recoverable
    )
    tokens.extend(dict(token) for token in cut_recoverable)
    tokens.extend(
        {
            "kind": "needs_review",
            "threadId": entry.thread_id,
            "itemId": entry.item_id,
            "lastRevealedAt": entry.last_revealed_at,
        }
        for entry in needs_review
    )
    return tokens


def assemble_today_queue(
    conn: sqlite3.Connection,
    *,
    ranked: Sequence[tuple],
    recoverable_slots: Sequence[tuple],
    comparison_cache: ComparisonCache,
    reviewed_count: int,
    limit: int,
    now: datetime,
) -> TodayReviews:
    """Cut the ranked rows to the daily page and stamp the read as one identity.

    The cut lives here rather than beside the ranking because the page and its
    fingerprint have to be decided together: a caller that trimmed afterwards
    would publish a stamp describing rows it had already thrown away.
    """
    from app.services import release_projection_service as service

    capacity = max(0, min(limit, service.DAILY_REVIEW_LIMIT) - reviewed_count)
    window = max(0, min(limit, service.DAILY_REVIEW_LIMIT))
    items = [row[3] for row in ranked[:capacity]]
    ordered_slots = sorted(recoverable_slots, key=lambda item: (item[0], item[1]))
    readability_cache: document_reading.SidecarCache = {}
    recoverable = [
        recoverable_review(
            conn, card_id=card_id, unit_id=unit_id, unit_title=unit_title,
            due_at=due_at,
            state=unit_review_state(
                conn,
                unit_id,
                comparison_cache=comparison_cache,
                readability_cache=readability_cache,
            ),
        )
        for due_at, card_id, unit_id, unit_title in ordered_slots[:window]
    ]
    cut_recoverable = cut_recoverable_tokens(conn, ordered_slots[window:])
    needs_review = today_needs_review.read_today_needs_review(conn, limit=limit)
    identity = projection_identity.descriptor(
        kind="release_today_queue",
        version=service.TodayReviews.QUEUE_PROJECTION_VERSION,
        identity=queue_tokens(
            ranked=ranked,
            recoverable=recoverable,
            cut_recoverable=cut_recoverable,
            needs_review=needs_review,
        ),
        as_of=now.astimezone(UTC).isoformat(),
        scope={
            "limit": limit,
            "capacity": capacity,
            "reviewedCount": reviewed_count,
            "eligibleDue": len(ranked),
            "recoverableConsumed": len(ordered_slots),
            "reported": len(items) + len(recoverable) + len(needs_review),
        },
    )
    return service.TodayReviews(
        items,
        len(items),
        "daily_limit" if len(ranked) > capacity else None,
        identity,
        recoverable,
        needs_review,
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
        return service.select_today_reviews_in_connection(
            conn, limit=resolved_limit, now=current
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
