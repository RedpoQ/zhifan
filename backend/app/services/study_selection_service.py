"""Read-only study selection over the existing daily review cap.

The daily queue already owns which due targets fit today, and the goal intent
already owns the deadline. This projection only adds an explainable choice
between training, retention and application for the current situation: an
imminent exam deadline or a backlog after a two-week interruption. It never
writes, never creates another schedule source or weight table, and stays in the
unknown state when there is no basis instead of inventing weights or scores.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.services import goal_intent_service, release_projection_service

SELECTION_VERSION = "zhifan_study_selection_v1"
EXAM_WINDOW_DAYS = 7
INTERRUPTION_DAYS = 14

TRAINING = "training"
RETENTION = "retention"
APPLICATION = "application"
ACTIVITY_KINDS = (TRAINING, RETENTION, APPLICATION)

MODE_EXAM = "exam_sprint"
MODE_BACKLOG = "backlog_recovery"
MODE_STEADY = "steady_state"
MODE_UNKNOWN = "unknown"

LIMITATIONS = (
    "selection_reorders_the_existing_daily_queue_only",
    "no_new_schedule_or_history_write",
    "no_fabricated_exam_weights_or_score_prediction",
    "unanswered_or_skipped_is_not_a_judgement",
)


def _oldest_overdue_days(
    oldest_due: datetime | None, current: datetime
) -> int | None:
    if oldest_due is None or oldest_due > current:
        return None
    return (current - oldest_due).days


def _local_moment(now: datetime | None) -> datetime:
    """The caller's local instant; an offset-free instant is UTC, as elsewhere."""
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.replace(tzinfo=UTC)


def _goal_summary(
    goal: dict[str, Any], today: date, *, source: str
) -> dict[str, Any]:
    intent = goal.get("intent") if isinstance(goal.get("intent"), dict) else {}
    kind = intent.get("goalKind", goal.get("goalKind"))
    deadline = intent.get("deadline", goal.get("deadline"))
    days: int | None = None
    if isinstance(deadline, str) and deadline.strip():
        try:
            days = (date.fromisoformat(deadline) - today).days
        except ValueError:
            days = None
    return {
        "goal_id": goal.get("id"),
        "goal_kind": kind,
        "deadline": deadline,
        "days_to_deadline": days,
        "lifecycle_status": goal.get("lifecycleStatus"),
        "source": source,
    }


def _resolve_goal(
    db_path: Path | str | None, goal_id: str | None, today: date
) -> tuple[dict[str, Any] | None, list[str]]:
    if goal_id is not None:
        # A missing goal_id is the goal owner's 404, never a known selection:
        # the sibling goals/release routes answer missing resources the same way.
        goal = goal_intent_service.get_goal(goal_id, db_path=db_path)
        return _goal_summary(goal, today, source="requested_goal"), []
    listing = goal_intent_service.list_goals(db_path=db_path)
    candidates = [
        goal
        for goal in listing.get("goals", [])
        if goal.get("lifecycleStatus") == "active" and goal.get("deadline")
    ]
    if len(candidates) == 1:
        return _goal_summary(candidates[0], today, source="single_active_goal"), []
    if len(candidates) > 1:
        exams = [goal for goal in candidates if goal.get("goalKind") == "exam"]
        if len(exams) == 1:
            return (
                _goal_summary(exams[0], today, source="single_active_exam_goal"),
                [],
            )
        return None, ["goal_context_ambiguous"]
    return None, []


def _classify_item(item: Any, releases: dict[str, Any]) -> tuple[str, list[str]]:
    if getattr(item, "target_kind", None) == "objective":
        coverage = getattr(item, "coverage", None) or {}
        code = {
            "observed": "objective_coverage_observed",
            "unobserved": "objective_coverage_unobserved",
        }.get(coverage.get("coverageStatus"), "objective_coverage_unknown")
        return APPLICATION, ["objective_target_application", code]
    unit_id = getattr(item, "learning_unit_id", None)
    release = releases.get(unit_id) if unit_id is not None else None
    if release is None:
        return TRAINING, ["release_projection_missing"]
    if getattr(release, "is_blind_spot", False):
        return TRAINING, ["blind_spot_evidence_gap"]
    if getattr(release, "state", None) == "released":
        return RETENTION, ["released_retention_review"]
    return TRAINING, ["unreleased_material_training"]


def _item_payload(item: Any, kind: str, reasons: list[str]) -> dict[str, Any]:
    data = asdict(item) if is_dataclass(item) else dict(item)
    data["activity_kind"] = kind
    data["reason_codes"] = list(reasons)
    if getattr(item, "material_state", None) == "retained_same_content":
        data["reason_codes"].append("material_retained_same_content")
    return data


def read_study_selection(
    *,
    db_path: Path | str | None = None,
    now: datetime | None = None,
    goal_id: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Choose training, retention or application without writing anything.

    The queue is read through ``release_projection_service.read_today_reviews``
    so the daily cap, the one-review-per-target rule and the ranking stay owned
    by the review domain. Reordering only moves the chosen activity kind to the
    front of that already limited queue; the backlog stays where it is.
    """
    local_now = _local_moment(now)
    current = local_now.astimezone(UTC)
    today = local_now.date()
    resolved_limit = (
        release_projection_service.DAILY_REVIEW_LIMIT if limit is None else limit
    )
    queue_kwargs: dict[str, Any] = {
        "limit": resolved_limit,
        "db_path": db_path,
    }
    if now is not None:
        queue_kwargs["now"] = current
    queue = release_projection_service.read_today_reviews(**queue_kwargs)
    goal, goal_reasons = _resolve_goal(db_path, goal_id, today)
    unit_ids = list(
        dict.fromkeys(
            item.learning_unit_id
            for item in queue.items
            if getattr(item, "target_kind", None) == "unit"
            and getattr(item, "learning_unit_id", None) is not None
        )
    )
    releases = (
        release_projection_service.read_units_release(unit_ids, db_path=db_path)
        if unit_ids
        else {}
    )
    classified = [
        _item_payload(item, *_classify_item(item, releases))
        for item in queue.items
    ]
    reasons = list(goal_reasons)
    if goal is not None and goal.get("lifecycle_status") != "active":
        reasons.append("goal_background_inactive")
    oldest_due = release_projection_service.read_oldest_due_at(
        db_path=db_path, now=current
    )
    oldest = _oldest_overdue_days(oldest_due, current)
    interrupted = oldest is not None and oldest >= INTERRUPTION_DAYS
    days_to_deadline = None if goal is None else goal.get("days_to_deadline")
    active_goal = goal is not None and goal.get("lifecycle_status") == "active"
    exam_active = bool(
        active_goal
        and goal.get("goal_kind") == "exam"
        and isinstance(days_to_deadline, int)
        and 0 <= days_to_deadline <= EXAM_WINDOW_DAYS
    )
    kinds = [entry["activity_kind"] for entry in classified]
    choice: str | None = None
    if not classified and not active_goal:
        mode = MODE_UNKNOWN
        reasons.append("insufficient_basis")
    elif interrupted:
        mode = MODE_BACKLOG
        choice = RETENTION if RETENTION in kinds else (kinds[0] if kinds else None)
        reasons.append("interruption_backlog_recovery")
        if exam_active:
            reasons.append("exam_deadline_also_imminent")
        if choice is not None and choice != RETENTION:
            reasons.append("conservative_first_available")
    elif exam_active:
        mode = MODE_EXAM
        for candidate in (TRAINING, APPLICATION, RETENTION):
            if candidate in kinds:
                choice = candidate
                break
        reasons.append("exam_deadline_imminent")
        reasons.append(
            f"{choice}_preferred" if choice is not None else "no_due_candidates"
        )
    else:
        mode = MODE_STEADY
        choice = kinds[0] if kinds else None
        reasons.append(
            "steady_state_existing_queue_order"
            if choice is not None
            else "no_due_candidates"
        )
    if queue.deferred_reason == "daily_limit":
        reasons.append("backlog_deferred_daily_limit")
    if choice is not None:
        classified.sort(key=lambda entry: 0 if entry["activity_kind"] == choice else 1)
    return {
        "selection_version": SELECTION_VERSION,
        "read_only": True,
        "status": "unknown" if mode == MODE_UNKNOWN else "known",
        "mode": mode,
        "choice": choice,
        "reason_codes": sorted(set(reasons)),
        "basis": {
            "goal": goal,
            "due_count": len(queue.items),
            "remaining_today": queue.remaining_today,
            "deferred_reason": queue.deferred_reason,
            "backlog_deferred": queue.deferred_reason == "daily_limit",
            "oldest_overdue_days": oldest,
            "interruption_days": INTERRUPTION_DAYS,
            "exam_window_days": EXAM_WINDOW_DAYS,
            "daily_review_limit": release_projection_service.DAILY_REVIEW_LIMIT,
            "recoverable_count": len(queue.recoverable),
        },
        "items": classified,
        "limitations": list(LIMITATIONS),
    }
