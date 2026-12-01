"""Own release rules, formal review submission and the limited FSRS queue."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from app.models.answer_submission import (
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_MISSING_POINT,
    AnswerIdempotencyConflict,
    submission_fingerprint,
)
from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import fsrs_card_service
from app.storage import fsrs_repository
from app.storage.database import readonly_connection
from app.storage.history import is_current_unit
from app.storage.repositories import (
    get_answer_attempt,
    get_learning_unit,
    get_question,
    list_current_learning_units,
)
from app.storage.study_thread_repository import get_thread

ReleaseState = Literal["not_started", "learning", "consolidating", "released"]
REQUIRED_CROSS_DAY_PASSES = 1
DAILY_REVIEW_LIMIT = 5
# Issue #218 defines a three-minute context-switch review window per unit.
REVIEW_WINDOW = timedelta(minutes=3)


@dataclass(frozen=True)
class AttemptFact:
    occurred_at: datetime
    result: str
    hint_used: bool = False
    question_id: str = ""
    stem: str = ""
    review: bool = False
    attempt_id: str = ""


@dataclass(frozen=True)
class ReleaseConditions:
    in_session_independent_pass: bool
    cross_day_independent_passes: int
    required_cross_day_independent_passes: int


@dataclass(frozen=True)
class UnitRelease:
    learning_unit_id: str
    state: ReleaseState
    consecutive_independent_passes: int
    is_blind_spot: bool
    conditions: ReleaseConditions


@dataclass(frozen=True)
class _UnitProjection:
    release: UnitRelease
    has_hint_history: bool


@dataclass(frozen=True)
class ReleaseSummary:
    released: int
    total: int


@dataclass(frozen=True)
class DueReview:
    card_id: str
    learning_unit_id: str
    unit_title: str
    due_at: str


@dataclass(frozen=True)
class TodayReviews:
    items: list[DueReview]
    remaining_today: int
    deferred_reason: Literal["daily_limit"] | None


class ReleaseReviewCardError(ValueError):
    """The chosen card cannot be reviewed with this question."""


@dataclass(frozen=True)
class _Assessment:
    attempt: AttemptFact
    starts_window: bool
    changed_context: bool


def _assessments(attempts: Sequence[AttemptFact]) -> Iterator[_Assessment]:
    """Group by unit and elapsed time, keeping equal timestamps in append order."""
    anchor = None
    for attempt in sorted(attempts, key=lambda attempt: attempt.occurred_at):
        if attempt.result == "unknown":
            yield _Assessment(attempt, starts_window=False, changed_context=False)
            continue
        starts_window = anchor is None or attempt.occurred_at - anchor.occurred_at >= REVIEW_WINDOW
        changed_context = bool(
            starts_window and anchor is not None and attempt.question_id != anchor.question_id
            and attempt.stem and anchor.stem and attempt.stem != anchor.stem
        )
        if starts_window:
            anchor = attempt
        yield _Assessment(attempt, starts_window, changed_context)


def derive_release(
    learning_unit_id: str,
    attempts: Sequence[AttemptFact],
    *,
    has_fsrs_reviews: bool,
) -> UnitRelease:
    """Derive release from formal, judged attempts using UTC calendar days."""
    streak = 0
    initial_pass_day: date | None = None
    review_pass_days: set[date] = set()
    passed_in_window = False
    is_blind_spot = False
    for assessment in _assessments(attempts):
        attempt = assessment.attempt
        if assessment.starts_window:
            passed_in_window = False
        if attempt.result == "wrong":
            streak = 0
            initial_pass_day = None
            review_pass_days.clear()
            passed_in_window = False
            is_blind_spot = True
        elif attempt.result == "correct" and not attempt.hint_used and not passed_in_window:
            streak += 1
            passed_in_window = True
            is_blind_spot = False
            day = attempt.occurred_at.astimezone(UTC).date()
            if initial_pass_day is None:
                initial_pass_day = day
            elif attempt.review and assessment.changed_context and day > initial_pass_day:
                review_pass_days.add(day)

    cross_day_passes = len(review_pass_days)
    state: ReleaseState = "not_started"
    if cross_day_passes >= REQUIRED_CROSS_DAY_PASSES:
        state = "released"
    elif streak:
        state = "consolidating"
    elif attempts or has_fsrs_reviews:
        state = "learning"

    return UnitRelease(
        learning_unit_id=learning_unit_id,
        state=state,
        consecutive_independent_passes=streak,
        is_blind_spot=is_blind_spot,
        conditions=ReleaseConditions(
            in_session_independent_pass=streak > 0,
            cross_day_independent_passes=cross_day_passes,
            required_cross_day_independent_passes=REQUIRED_CROSS_DAY_PASSES,
        ),
    )


def _attempt_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    # Older SQLite timestamps were stored without an offset and denote UTC.
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _used_hint(row: sqlite3.Row, context: dict[str, Any]) -> bool:
    if row["has_hint_dependency"]:
        return True
    if (context.get("appDeliveryFacts") or {}).get("assistance") == "hint":
        return True
    raw = context.get("rawSubmission")
    if row["request_fingerprint"] is None or not raw:
        return False
    # A weakness row can retain an older failure or move to a newer attempt.
    # The answer owner's fingerprint still records the original hint flag for
    # this exact submission, including closed-option answers.
    return row["request_fingerprint"] == submission_fingerprint(
        raw["answer"], raw["answerPayload"], raw["action"], hint_used=True,
        review_context=context.get("reviewContext"),
    )


def _attempt_facts(conn: sqlite3.Connection, ids: tuple[str, ...]) -> dict[str, list[AttemptFact]]:
    placeholders = ", ".join("?" for _ in ids)
    attempts: dict[str, list[AttemptFact]] = defaultdict(list)
    for row in conn.execute(
        f"""SELECT q.learning_unit_id, q.id AS question_id, q.stem, a.id, a.result, a.created_at,
                   a.observation_context_json, i.request_fingerprint, r.attempt_id AS review_attempt_id,
                   EXISTS (
                       SELECT 1 FROM weakness_items w
                       WHERE w.learning_unit_id = q.learning_unit_id AND w.attempt_id = a.id
                         AND (w.evidence_type = ? OR (w.evidence_type IS NULL AND w.missing_point = ?))
                   ) AS has_hint_dependency
            FROM questions q
            JOIN answer_attempts a ON a.question_id = q.id
            LEFT JOIN answer_attempt_idempotency i ON i.attempt_id = a.id
            LEFT JOIN release_review_attempts r ON r.attempt_id = a.id
            WHERE q.learning_unit_id IN ({placeholders})
            ORDER BY a.rowid""",
        (EVIDENCE_HINT_DEPENDENCY, HINT_DEPENDENCY_MISSING_POINT, *ids),
    ):
        context = json.loads(row["observation_context_json"] or "null") or {}
        stem = (context.get("deliveredInstrument") or {}).get("stem") or row["stem"]
        attempts[row["learning_unit_id"]].append(
            AttemptFact(
                _attempt_time(row["created_at"]),
                row["result"],
                hint_used=row["result"] == "correct" and _used_hint(row, context),
                question_id=row["question_id"],
                stem=" ".join(stem.split()).casefold(),
                review=row["review_attempt_id"] is not None,
                attempt_id=row["id"],
            )
        )
    return attempts


def _project_units(conn: sqlite3.Connection, unit_ids: Iterable[str]) -> list[_UnitProjection]:
    ids = tuple(unit_ids)
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    attempts = _attempt_facts(conn, ids)

    # FSRS ratings can show review activity, but only judged attempts can pass.
    reviewed_units = {
        row["learning_unit_id"]
        for row in conn.execute(
            f"""SELECT DISTINCT learning_unit_id FROM fsrs_cards
                WHERE learning_unit_id IN ({placeholders}) AND review_count > 0""",
            ids,
        )
    }
    return [
        _UnitProjection(
            release=derive_release(
                unit_id, attempts[unit_id], has_fsrs_reviews=unit_id in reviewed_units
            ),
            has_hint_history=any(attempt.hint_used for attempt in attempts[unit_id]),
        )
        for unit_id in ids
    ]


def record_answer_for_release_in_connection(
    conn: sqlite3.Connection,
    attempt_id: str,
    *,
    hint_used: bool,
    review_card_id: str | None,
    replayed: bool,
) -> None:
    """Schedule a recorded Attempt on the Answer owner's transaction."""
    if replayed:
        if fsrs_repository.get_release_review_card(conn, attempt_id) != review_card_id:
            raise AnswerIdempotencyConflict("相同幂等键已用于另一作答场景。")
        return

    attempt = get_answer_attempt(conn, attempt_id)
    result = attempt["result"]
    if review_card_id is None and result == "unknown":
        return
    occurred_at = _attempt_time(attempt["created_at"])
    unit_id = get_question(conn, attempt["question_id"])["learning_unit_id"]
    if unit_id is None:
        # A material-free Instrument (#286) names no LearningUnit, so there is no
        # release/FSRS scope to schedule. The Attempt and its Evidence are the
        # whole record; a card naming this Question is the inconsistent pairing.
        if review_card_id is not None:
            raise ReleaseReviewCardError("复查卡片与当前题目不匹配。")
        return
    unit = get_learning_unit(conn, unit_id)
    visible = unit["status"] not in HIDDEN_UNIT_STATUSES and is_current_unit(conn, unit_id)
    if review_card_id is not None:
        card = fsrs_repository.get_card(conn, review_card_id)
        if not visible or card is None or card["learning_unit_id"] != unit_id:
            raise ReleaseReviewCardError("复查卡片与当前题目不匹配。")
        rated = _starts_review_window(conn, unit_id, attempt_id)
        _record_card_review(conn, attempt_id, review_card_id, occurred_at, rating=(
            _practice_rating(result, hint_used) if rated else None
        ))
    elif visible:
        _schedule_practice(conn, unit_id, attempt_id, result, hint_used, occurred_at)


def record_due_recall_in_connection(
    conn: sqlite3.Connection, attempt_id: str, card_id: str, occurred_at: datetime,
) -> None:
    """Count a saved, ungraded recall in the daily queue and retry it conservatively."""
    _record_card_review(conn, attempt_id, card_id, occurred_at, rating=2)  # Hard


def _record_card_review(
    conn: sqlite3.Connection, attempt_id: str, card_id: str, occurred_at: datetime,
    *, rating: int | None,
) -> None:
    if rating is not None:
        fsrs_card_service.record_rating_in_connection(conn, card_id, rating, now=occurred_at)
    fsrs_repository.insert_release_review_attempt(
        conn,
        attempt_id=attempt_id,
        card_id=card_id,
        counts_toward_daily_limit=rating is not None,
    )


def _starts_review_window(conn: sqlite3.Connection, unit_id: str, attempt_id: str) -> bool:
    facts = _attempt_facts(conn, (unit_id,))[unit_id]
    return next(assessment.starts_window for assessment in _assessments(facts)
                if assessment.attempt.attempt_id == attempt_id)


def _practice_rating(result: str, hint_used: bool) -> int:
    if result == "wrong":
        return 1  # Again
    if hint_used or result == "partial":
        return 2  # Hard
    return 3  # Good


def _schedule_practice(
    conn: sqlite3.Connection,
    unit_id: str,
    attempt_id: str,
    result: str,
    hint_used: bool,
    occurred_at: datetime,
) -> None:
    card_id = f"release:{unit_id}"
    card = fsrs_repository.get_card(conn, card_id)
    if card is None:
        fsrs_card_service.create_card_in_connection(conn, unit_id, card_id=card_id, now=occurred_at)
    elif not (result == "wrong" or hint_used) or not _starts_review_window(conn, unit_id, attempt_id):
        return
    fsrs_card_service.record_rating_in_connection(
        conn, card_id, _practice_rating(result, hint_used), now=occurred_at
    )


def _review_priority(projection: _UnitProjection) -> int:
    release = projection.release
    if release.is_blind_spot or projection.has_hint_history:
        return 0
    passes_needed = (
        release.conditions.required_cross_day_independent_passes
        - release.conditions.cross_day_independent_passes
    )
    if release.state == "consolidating" and passes_needed == 1:
        return 1
    return 2


def _select_today_reviews(
    conn: sqlite3.Connection,
    *,
    limit: int,
    now: datetime,
) -> TodayReviews:
    """The single read-only ranked queue shared by the API and the write guard."""
    current = now.astimezone(UTC)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    reviewed = fsrs_repository.reviewed_release_units_since(conn, midnight.isoformat(), current.isoformat())
    cards_by_unit: dict[str, sqlite3.Row] = {}
    for card in fsrs_repository.list_due_cards(conn, current.isoformat()):
        unit_id = card["learning_unit_id"]
        if unit_id not in reviewed and card["unit_status"] not in HIDDEN_UNIT_STATUSES:
            cards_by_unit.setdefault(unit_id, card)
    projections = {
        projection.release.learning_unit_id: projection
        for projection in _project_units(conn, cards_by_unit)
    }
    available = [
        card
        for unit_id, card in cards_by_unit.items()
        if projections[unit_id].release.state != "released"
    ]
    available.sort(key=lambda card: (
        _review_priority(projections[card["learning_unit_id"]]),
        card["due_at"],
        card["id"],
    ))
    capacity = max(0, min(limit, DAILY_REVIEW_LIMIT) - len(reviewed))
    items = [
        DueReview(card["id"], card["learning_unit_id"], card["unit_title"], card["due_at"])
        for card in available[:capacity]
    ]
    return TodayReviews(items, len(items), "daily_limit" if len(available) > capacity else None)


def read_today_reviews(
    *,
    limit: int = DAILY_REVIEW_LIMIT,
    db_path: Path | str | None = None,
    now: datetime | None = None,
) -> TodayReviews:
    """Leave deferred cards due for a future ranked queue."""
    current = datetime.now(UTC) if now is None else now
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        return _select_today_reviews(conn, limit=limit, now=current)


def read_due_review_card(
    card_id: str,
    *,
    db_path: Path | str | None = None,
    now: datetime | None = None,
) -> DueReview | None:
    """Read one card from today's limited queue without writing anything."""
    current = datetime.now(UTC) if now is None else now
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        today = _select_today_reviews(conn, limit=DAILY_REVIEW_LIMIT, now=current)
    return next((item for item in today.items if item.card_id == card_id), None)


def review_card_eligible_in_connection(
    conn: sqlite3.Connection,
    card_id: str,
    question_unit_id: str,
    *,
    expected_due_at: str,
    now: datetime | None = None,
) -> bool:
    """Check a new-entry submission against the same limited queue as the read.

    Both the target read and this write guard call :func:`_select_today_reviews`,
    so due time, visibility, release state and the daily quota have one owner.
    The client's expected due_at must still match the card: a card that moved
    after the GET is stale and cannot be answered with the old context.
    """
    card = fsrs_repository.get_card(conn, card_id)
    if (
        card is None
        or card["learning_unit_id"] != question_unit_id
        or str(card["due_at"]) != expected_due_at
    ):
        return False
    unit = get_learning_unit(conn, question_unit_id)
    if unit is None or unit["status"] in HIDDEN_UNIT_STATUSES:
        return False
    if not is_current_unit(conn, question_unit_id):
        return False
    current = datetime.now(UTC) if now is None else now
    return any(
        item.card_id == card_id
        for item in _select_today_reviews(conn, limit=DAILY_REVIEW_LIMIT, now=current).items
    )


def read_unit_release(
    learning_unit_id: str, *, db_path: Path | str | None = None
) -> UnitRelease | None:
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        if get_learning_unit(conn, learning_unit_id) is None:
            return None
        return _project_units(conn, [learning_unit_id])[0].release


def read_units_release(
    unit_ids: Sequence[str], *, db_path: Path | str | None = None
) -> dict[str, UnitRelease]:
    """Project existing unit IDs within one read snapshot, including historical units."""
    if not unit_ids:
        return {}
    placeholders = ", ".join("?" for _ in unit_ids)
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        existing_ids = [
            row["id"] for row in conn.execute(
                f"SELECT id FROM learning_units WHERE id IN ({placeholders})", unit_ids
            )
        ]
        return {
            projection.release.learning_unit_id: projection.release
            for projection in _project_units(conn, existing_ids)
        }


def read_thread_release_summary(
    thread_id: str, *, db_path: Path | str | None = None
) -> ReleaseSummary | None:
    """Count the source document's visible units at its current revision."""
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        thread = get_thread(conn, thread_id)
        if thread is None:
            return None
        source = json.loads(thread["source_json"] or "null")
        # A thread may start from a conversation context or from nothing at all;
        # neither names a document, so there are no units to count.
        document_id = None if source is None else source.get("documentId")
        if document_id is None:
            return ReleaseSummary(released=0, total=0)
        units = list_current_learning_units(conn, document_id)
        projections = _project_units(
            conn,
            (unit["id"] for unit in units if unit["status"] not in HIDDEN_UNIT_STATUSES),
        )
        return ReleaseSummary(
            released=sum(unit.release.state == "released" for unit in projections),
            total=len(projections),
        )
