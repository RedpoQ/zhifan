"""Own release rules, formal review submission and the limited FSRS queue."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from app.models.answer_submission import (
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_MISSING_POINT,
    AnswerIdempotencyConflict,
)
from app.models.hint_state import hint_state_flag
from app.models.learning_unit_status import HIDDEN_UNIT_STATUSES
from app.services import evidence_aggregation_service, fsrs_card_service
from app.services.hint_state_projection import answer_attempt_hint_state
from app.services.review_recovery import (
    ComparisonCache,
    RecoverableReview,
    RecoveryReason as RecoveryReason,
    classify_due_slot,
    read_due_review_card as read_due_review_card,
    read_recoverable_review_card as read_recoverable_review_card,
    read_today_reviews as read_today_reviews,
    recoverable_review,
    retained_allowed as retained_allowed,
    reviewed_targets_today,
    unit_review_state,
    unit_revision_is_current,
)
from app.storage import fsrs_repository
from app.storage.database import readonly_connection
from app.storage.goal_objective_repository import get_objective_version
from app.storage.repositories import (
    get_answer_attempt,
    get_learning_unit,
    get_question,
    list_current_learning_units,
)
from app.storage.study_thread_repository import get_thread

ReleaseState = Literal["not_started", "learning", "consolidating", "released"]
ReviewMaterialState = Literal["current", "retained_same_content"]
REQUIRED_CROSS_DAY_PASSES = 1
MIN_RELEASE_DELAY = timedelta(days=1)
DAILY_REVIEW_LIMIT = 5
# Issue #218 defines a three-minute context-switch review window per unit.
REVIEW_WINDOW = timedelta(minutes=3)


@dataclass(frozen=True)
class AttemptFact:
    occurred_at: datetime
    result: str
    hint_used: bool | None = False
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
    """One queued card and the review target it schedules.

    ``unit_title`` is the display title of the target: the LearningUnit title, or
    the exact Objective version's ``action_text``. ``coverage`` is #286's Warranted
    Claim Profile for an Objective target, passed through verbatim, and ``None`` for
    a Unit target (that family makes no coverage claim to present).
    """

    card_id: str
    target_kind: fsrs_card_service.ReviewTargetKind
    learning_unit_id: str | None
    objective_version_id: str | None
    unit_title: str
    due_at: str
    coverage: dict[str, Any] | None
    material_state: ReviewMaterialState = "current"
    practice_question_id: str | None = None


@dataclass(frozen=True)
class TodayReviews:
    items: list[DueReview]
    remaining_today: int
    deferred_reason: Literal["daily_limit"] | None
    recoverable: list[RecoverableReview] = field(default_factory=list)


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
    """Count changed-context review passes at least one day after the first pass."""
    streak = 0
    initial_pass_at: datetime | None = None
    review_pass_days: set[date] = set()
    passed_in_window = False
    is_blind_spot = False
    for assessment in _assessments(attempts):
        attempt = assessment.attempt
        if assessment.starts_window:
            passed_in_window = False
        if attempt.result == "wrong":
            streak = 0
            initial_pass_at = None
            review_pass_days.clear()
            passed_in_window = False
            is_blind_spot = True
        elif (
            attempt.result == "correct"
            and attempt.hint_used is False
            and not passed_in_window
        ):
            streak += 1
            passed_in_window = True
            is_blind_spot = False
            occurred_at = attempt.occurred_at.astimezone(UTC)
            if initial_pass_at is None:
                initial_pass_at = occurred_at
            elif (
                attempt.review
                and assessment.changed_context
                and occurred_at - initial_pass_at >= MIN_RELEASE_DELAY
            ):
                review_pass_days.add(occurred_at.date())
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


def _used_hint(row: sqlite3.Row, context: dict[str, Any]) -> bool | None:
    return hint_state_flag(
        answer_attempt_hint_state(
            context,
            question_id=row["question_id"],
            attempt_id=row["id"],
            request_fingerprint=row["request_fingerprint"],
            has_hint_dependency=bool(row["has_hint_dependency"]),
        )
    )


def _attempt_facts(
    conn: sqlite3.Connection,
    ids: tuple[str, ...],
    *,
    scope: str = "unit",
) -> dict[str, list[AttemptFact]]:
    """Attempts grouped by review scope: a LearningUnit or an Objective version.

    The two scopes differ in one identifier only. The hint-dependency probe keeps
    its unit comparison in both: a material-free Question names no LearningUnit, so
    a unit-scoped WeaknessItem can neither exist for it nor be attributed to it.
    """
    scope_column = {"unit": "q.learning_unit_id", "objective": "q.objective_version_id"}[scope]
    placeholders = ", ".join("?" for _ in ids)
    attempts: dict[str, list[AttemptFact]] = defaultdict(list)
    for row in conn.execute(
        f"""SELECT {scope_column} AS scope_id, q.id AS question_id, q.stem, a.id,
                   a.result, a.created_at, a.observation_context_json,
                   i.request_fingerprint, r.attempt_id AS review_attempt_id,
                   EXISTS (
                       SELECT 1 FROM weakness_items w
                       WHERE w.learning_unit_id = q.learning_unit_id AND w.attempt_id = a.id
                         AND (w.evidence_type = ? OR (w.evidence_type IS NULL AND w.missing_point = ?))
                   ) AS has_hint_dependency
            FROM questions q
            JOIN answer_attempts a ON a.question_id = q.id
            LEFT JOIN answer_attempt_idempotency i ON i.attempt_id = a.id
            LEFT JOIN release_review_attempts r ON r.attempt_id = a.id
            WHERE {scope_column} IN ({placeholders})
            ORDER BY a.rowid""",
        (EVIDENCE_HINT_DEPENDENCY, HINT_DEPENDENCY_MISSING_POINT, *ids),
    ):
        context = json.loads(row["observation_context_json"] or "null") or {}
        stem = (context.get("deliveredInstrument") or {}).get("stem") or row["stem"]
        attempts[row["scope_id"]].append(
            AttemptFact(
                _attempt_time(row["created_at"]),
                row["result"],
                hint_used=(
                    _used_hint(row, context) if row["result"] == "correct" else False
                ),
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
            has_hint_history=any(
                attempt.hint_used is True for attempt in attempts[unit_id]
            ),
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
    question = get_question(conn, attempt["question_id"])
    if review_card_id is not None:
        _rate_answered_card(
            conn, attempt_id, review_card_id, question, result, hint_used, occurred_at
        )
        return
    unit_id = question["learning_unit_id"]
    if unit_id is None:
        # Release stays unit-derived, so a Question that names no Unit schedules
        # the Objective version's own practice card and nothing else (#288).
        if question["objective_version_id"] is not None:
            _schedule_practice(
                conn, str(question["objective_version_id"]), attempt_id, result,
                hint_used, occurred_at, scope="objective",
            )
        return
    if unit_review_state(conn, unit_id, resolve_readability=False).answerable:
        _schedule_practice(conn, unit_id, attempt_id, result, hint_used, occurred_at)


def record_objective_practice_in_connection(
    conn: sqlite3.Connection,
    attempt_id: str,
    *,
    objective_version_id: str,
    hint_used: bool,
    replayed: bool,
) -> None:
    """Schedule one practice Attempt on an Objective version's own card (#718).

    Why this entry exists: :func:`record_answer_for_release_in_connection`
    resolves the card from the Question (a Unit, else the version the Question
    was sealed for). A practice pack for a material-free Objective answers a
    Question that names neither — it practises the thread's target without
    claiming to be that version's sealed Instrument — so the submission states
    the version instead, and this function schedules it under the same identity
    and rating rules as every other practice path (#577, #393).

    An Attempt that no Question binds to the scope is not in the scope's timeline,
    so :func:`_starts_scope_window` treats it as opening its own window; the
    pack's own idempotency receipt is its retry boundary.
    """
    card_id = practice_card_id(objective_version_id=objective_version_id)
    if replayed:
        if fsrs_repository.get_release_review_card(conn, attempt_id) != card_id:
            raise AnswerIdempotencyConflict("相同幂等键已用于另一作答场景。")
        return
    attempt = get_answer_attempt(conn, attempt_id)
    _schedule_practice(
        conn,
        objective_version_id,
        attempt_id,
        attempt["result"],
        hint_used,
        _attempt_time(attempt["created_at"]),
        scope="objective",
    )


def _rate_answered_card(
    conn: sqlite3.Connection,
    attempt_id: str,
    card_id: str,
    question: Any,
    result: str,
    hint_used: bool,
    occurred_at: datetime,
) -> None:
    """Rate the card this Attempt answered, under #289's one identity rule.

    The card's :class:`~fsrs_card_service.ReviewTarget` decides whether the Question
    belongs to it, so this write guard and :func:`review_card_eligible_in_connection`
    cannot disagree about a pair. A Unit target also has to be visible; an Objective
    target makes no visibility claim, because release stays unit-derived (#286).
    """
    card = fsrs_repository.get_card(conn, card_id)
    if card is None:
        raise ReleaseReviewCardError("复查卡片与当前题目不匹配。")
    target = fsrs_card_service.review_target(card)
    if not target.matches(
        learning_unit_id=question["learning_unit_id"],
        objective_version_id=question["objective_version_id"],
    ):
        raise ReleaseReviewCardError("复查卡片与当前题目不匹配。")
    if target.kind == fsrs_card_service.TARGET_UNIT and not unit_review_state(
        conn, str(target.learning_unit_id), resolve_readability=False
    ).answerable:
        raise ReleaseReviewCardError("复查卡片与当前题目不匹配。")
    scope_id = str(
        target.objective_version_id
        if target.kind == fsrs_card_service.TARGET_OBJECTIVE
        else target.learning_unit_id
    )
    rated = _starts_scope_window(conn, target.kind, scope_id, attempt_id)
    _record_card_review(conn, attempt_id, card_id, occurred_at, rating=(
        practice_rating(result, hint_used) if rated else None
    ))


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
        fsrs_card_service.record_rating_in_connection(
            conn, card_id, rating, now=occurred_at, attempt_id=attempt_id
        )
    fsrs_repository.insert_release_review_attempt(
        conn,
        attempt_id=attempt_id,
        card_id=card_id,
        counts_toward_daily_limit=rating is not None,
    )


def _starts_scope_window(
    conn: sqlite3.Connection, scope: str, scope_id: str, attempt_id: str
) -> bool:
    """Whether this Attempt opens a new review window for its scope.

    An Attempt whose Question names neither a Unit nor a version for this scope
    (the Objective practice pack, #718) is not on this timeline at all, so it has
    no neighbours to share a window with: it opens one of its own rather than
    borrowing another Attempt's.
    """
    facts = _attempt_facts(conn, (scope_id,), scope=scope)[scope_id]
    for assessment in _assessments(facts):
        if assessment.attempt.attempt_id == attempt_id:
            return assessment.starts_window
    return True


def practice_rating(result: str, hint_used: bool) -> int:
    """The single practice-result -> FSRS rating rule.

    A used hint raises the cost of the same result but never turns a correct
    answer into a failure: wrong is Again, hinted or partial is Hard, an
    independent correct answer is Good. Every practice path calls this rule
    instead of restating the mapping (#393).
    """
    if result == "wrong":
        return 1  # Again
    if hint_used or result == "partial":
        return 2  # Hard
    return 3  # Good


def practice_card_id(
    *, learning_unit_id: str | None = None, objective_version_id: str | None = None
) -> str:
    """The stable card id of one practice target; the one identity rule (#577).

    A Unit target keeps its historical ``release:{unit}`` form and an Objective
    target names the exact sealed version, so the two never collide, an old card
    keeps its id, and no caller spells a card id of its own.
    """
    if objective_version_id is not None:
        return f"release:objective:{objective_version_id}"
    if not learning_unit_id:
        raise ValueError("a practice card needs a LearningUnit or an Objective version")
    return f"release:{learning_unit_id}"


def _schedule_practice(
    conn: sqlite3.Connection,
    scope_id: str,
    attempt_id: str,
    result: str,
    hint_used: bool,
    occurred_at: datetime,
    *,
    scope: str = "unit",
) -> None:
    """Lazily create or rate the stable card of one review scope.

    The card id comes from :func:`practice_card_id`, so this module is the only
    place that spells one: a practice pack answering the same Question writes the
    same card the standard answer path does (#577).
    """
    objective = scope == "objective"
    card_id = practice_card_id(
        learning_unit_id=None if objective else scope_id,
        objective_version_id=scope_id if objective else None,
    )
    card = fsrs_repository.get_card(conn, card_id)
    if card is None:
        fsrs_card_service.create_card_in_connection(
            conn,
            None if objective else scope_id,
            objective_version_id=scope_id if objective else None,
            card_id=card_id,
            now=occurred_at,
        )
    elif not (result == "wrong" or hint_used) or not _starts_scope_window(
        conn, scope, scope_id, attempt_id
    ):
        return
    fsrs_card_service.record_rating_in_connection(
        conn, card_id, practice_rating(result, hint_used), now=occurred_at,
        attempt_id=attempt_id,
    )


def _review_priority(projection: _UnitProjection) -> int:
    """Rank a Unit target inside the daily queue; every returned rank stays queued.

    A released Unit is no longer dropped for good (#760): it is reviewed last and
    keeps returning on the due date FSRS schedules, so the memory curve can run
    past the first cross-day pass instead of stopping there.
    """
    release = projection.release
    if release.is_blind_spot or projection.has_hint_history:
        return 0
    if release.state == "released":
        return 3
    passes_needed = (
        release.conditions.required_cross_day_independent_passes
        - release.conditions.cross_day_independent_passes
    )
    if release.state == "consolidating" and passes_needed == 1:
        return 1
    return 2


def _target_coverage(
    conn: sqlite3.Connection, target: fsrs_card_service.ReviewTarget
) -> dict[str, Any] | None:
    """#286's conclusion for an Objective target, read-only and verbatim.

    This module never derives coverageStatus, staleness or a pass claim: it asks
    ``evidence_aggregation_service`` and hands the result on unchanged, so a
    ``stale``/``unknown`` conclusion cannot be upgraded to a satisfied one here.
    A Unit target makes no coverage claim in that model, so it gets ``None``.
    """
    if target.kind != fsrs_card_service.TARGET_OBJECTIVE:
        return None
    return evidence_aggregation_service.claim_profile_in_connection(
        conn, objective_version_id=str(target.objective_version_id)
    )


def _target_title(conn: sqlite3.Connection, target: fsrs_card_service.ReviewTarget) -> str:
    """Display title only: a unit title, or the exact Objective version's action."""
    if target.kind == fsrs_card_service.TARGET_OBJECTIVE:
        version = get_objective_version(conn, str(target.objective_version_id))
        return " ".join(str(version["action_text"]).split()) if version is not None else ""
    unit = get_learning_unit(conn, str(target.learning_unit_id))
    return "" if unit is None else str(unit["title"] or "")


def _target_priority(
    target: fsrs_card_service.ReviewTarget,
    coverage: dict[str, Any] | None,
    projection: _UnitProjection | None,
) -> int | None:
    """Rank one queued target; ``None`` means it leaves the queue.

    Unit targets keep the release-derived ranking. Objective targets have no
    release state of their own (release stays unit-derived), so they rank on
    #286's conclusion only: anything not currently ``observed`` is presented
    before targets that already have a current observation. ``unknown`` — which is
    how a stale material set reports itself — is never treated as satisfied.
    """
    if target.kind == fsrs_card_service.TARGET_OBJECTIVE:
        return 0 if (coverage or {}).get("coverageStatus") != "observed" else 2
    if projection is None:
        return None
    return _review_priority(projection)


RankedDueSlot = tuple[
    int, str, str, sqlite3.Row, fsrs_card_service.ReviewTarget,
    dict[str, Any] | None, bool,
]


def _ranked_due_slots(
    conn: sqlite3.Connection, *, current: datetime, reviewed: set[str]
) -> list[RankedDueSlot]:
    """Rank due targets before any sidecar content is compared or parsed."""
    slots: list[tuple[sqlite3.Row, fsrs_card_service.ReviewTarget, bool]] = []
    seen: set[str] = set()
    for card in fsrs_repository.list_due_cards(conn, current.isoformat()):
        target = fsrs_card_service.review_target(card)
        unit_target = target.kind == fsrs_card_service.TARGET_UNIT
        if target.key in reviewed or target.key in seen:
            continue
        if unit_target and (
            card["unit_status"] is None or card["unit_status"] in HIDDEN_UNIT_STATUSES
        ):
            continue
        seen.add(target.key)
        slots.append((card, target, bool(unit_target and card["unit_current"])))
    unit_ids = [
        str(t.learning_unit_id)
        for _c, t, _ in slots
        if t.kind == fsrs_card_service.TARGET_UNIT
    ]
    projections = {
        p.release.learning_unit_id: p for p in _project_units(conn, unit_ids)
    }
    ranked = []
    for card, target, unit_current in slots:
        coverage = _target_coverage(conn, target)
        projection = (
            projections.get(str(target.learning_unit_id))
            if target.kind == fsrs_card_service.TARGET_UNIT else None
        )
        priority = _target_priority(target, coverage, projection)
        if priority is None:
            continue
        ranked.append(
            (priority, card["due_at"], card["id"], card, target, coverage, unit_current)
        )
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return ranked


def select_today_reviews_in_connection(
    conn: sqlite3.Connection, *, limit: int, now: datetime
) -> TodayReviews:
    """The single read-only ranked queue shared by the API and the write guard."""
    current = now.astimezone(UTC)
    reviewed = reviewed_targets_today(conn, current)
    comparison_cache: ComparisonCache = {}
    ranked: list[tuple[int, str, str, DueReview]] = []
    recoverable_slots: list[tuple[str, str, str, str]] = []
    slots = _ranked_due_slots(conn, current=current, reviewed=reviewed)
    for priority, due_at, card_id, card, target, coverage, unit_current in slots:
        material_state = classify_due_slot(
            conn, target, unit_current, comparison_cache)
        if material_state == "recoverable":
            recoverable_slots.append((due_at, card_id, str(target.learning_unit_id),
                                      str(card["unit_title"] or "")))
            continue
        if material_state == "skip":
            continue
        ranked.append((priority, due_at, card_id, DueReview(
            card_id=card_id, target_kind=target.kind,
            learning_unit_id=target.learning_unit_id,
            objective_version_id=target.objective_version_id,
            unit_title=str(card["unit_title"] or "") or _target_title(conn, target),
            due_at=due_at, coverage=coverage, material_state=material_state,
        )))
    capacity = max(0, min(limit, DAILY_REVIEW_LIMIT) - len(reviewed))
    items = [item[3] for item in ranked[:capacity]]
    practice_question_ids = fsrs_repository.latest_attempt_question_ids(
        conn, (item.card_id for item in items)
    )
    items = [
        replace(
            item,
            practice_question_id=practice_question_ids.get(item.card_id),
        )
        for item in items
    ]
    recoverable_slots.sort(key=lambda item: (item[0], item[1]))
    recoverable = [
        recoverable_review(
            conn, card_id=card_id, unit_id=unit_id, unit_title=unit_title,
            due_at=due_at,
            state=unit_review_state(conn, unit_id, comparison_cache=comparison_cache),
        )
        for due_at, card_id, unit_id, unit_title in recoverable_slots[
            : max(0, min(limit, DAILY_REVIEW_LIMIT))
        ]
    ]
    return TodayReviews(
        items, len(items), "daily_limit" if len(ranked) > capacity else None, recoverable
    )


_select_today_reviews = select_today_reviews_in_connection


def read_oldest_due_at(*, db_path: Path | str | None = None,
                       now: datetime | None = None) -> datetime | None:
    """Oldest due instant over today's answerable due set, before the daily cap."""
    current = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        reviewed = reviewed_targets_today(conn, current)
        slots = _ranked_due_slots(conn, current=current, reviewed=reviewed)
        cache: ComparisonCache = {}
        due = [
            _attempt_time(slot[1]) for slot in slots
            if classify_due_slot(conn, slot[4], slot[6], cache)
            in ("current", "retained_same_content")
        ]
    return min(due, default=None)


def review_card_eligible_in_connection(
    conn: sqlite3.Connection, card_id: str, question_learning_unit_id: str | None,
    *, expected_due_at: str, question_objective_version_id: str | None = None,
    now: datetime | None = None, require_current_material: bool = False,
) -> bool:
    """Check a new-entry submission against the same limited queue as the read."""
    card = fsrs_repository.get_card(conn, card_id)
    if card is None or str(card["due_at"]) != expected_due_at:
        return False
    target = fsrs_card_service.review_target(card)
    if not target.matches(
        learning_unit_id=question_learning_unit_id,
        objective_version_id=question_objective_version_id,
    ):
        return False
    if target.kind == fsrs_card_service.TARGET_UNIT:
        unit_id = str(target.learning_unit_id)
        if not unit_review_state(
            conn, unit_id, resolve_readability=False
        ).answerable:
            return False
        if require_current_material and not unit_revision_is_current(conn, unit_id):
            return False
    current = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    return any(
        item.card_id == card_id
        for item in select_today_reviews_in_connection(
            conn, limit=DAILY_REVIEW_LIMIT, now=current
        ).items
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
