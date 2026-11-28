"""Read-only release policy for a learning unit and its document project."""
from __future__ import annotations

import json
import os
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from app.services.answer_service import (
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_MISSING_POINT,
    submission_fingerprint,
)
from app.services.learning_unit_service import HIDDEN_UNIT_STATUSES
from app.storage.database import readonly_connection
from app.storage.repositories import get_learning_unit, list_current_learning_units
from app.storage.study_thread_repository import get_thread

ReleaseState = Literal["not_started", "learning", "consolidating", "released"]
CROSS_DAY_PASSES_ENV = "ZHIFAN_RELEASE_CROSS_DAY_PASSES"


@dataclass(frozen=True)
class ReleasePolicy:
    required_cross_day_passes: int = 1

    def __post_init__(self) -> None:
        if self.required_cross_day_passes not in (1, 2):
            raise ValueError(f"{CROSS_DAY_PASSES_ENV} must be 1 or 2")

    @classmethod
    def from_environment(cls) -> ReleasePolicy:
        value = os.getenv(CROSS_DAY_PASSES_ENV)
        return cls() if value is None else cls(required_cross_day_passes=int(value))


@dataclass(frozen=True)
class AttemptFact:
    occurred_at: datetime
    result: str
    hint_used: bool = False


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
class ReleaseSummary:
    released: int
    total: int


def derive_release(
    learning_unit_id: str,
    attempts: Sequence[AttemptFact],
    *,
    has_fsrs_reviews: bool,
    policy: ReleasePolicy,
) -> UnitRelease:
    """Use UTC calendar days and keep same-timestamp attempts in append order."""
    streak = 0
    pass_days: set[date] = set()
    is_blind_spot = False
    for attempt in sorted(attempts, key=lambda attempt: attempt.occurred_at):
        if attempt.result == "wrong":
            streak = 0
            pass_days.clear()
            is_blind_spot = True
        elif attempt.result == "correct" and not attempt.hint_used:
            streak += 1
            pass_days.add(attempt.occurred_at.astimezone(UTC).date())
            is_blind_spot = False

    cross_day_passes = max(0, len(pass_days) - 1)
    state: ReleaseState = "not_started"
    if cross_day_passes >= policy.required_cross_day_passes:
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
            required_cross_day_independent_passes=policy.required_cross_day_passes,
        ),
    )


def _attempt_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    # Older SQLite timestamps were stored without an offset and denote UTC.
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _used_hint(row: sqlite3.Row) -> bool:
    if row["has_hint_dependency"]:
        return True
    context = json.loads(row["observation_context_json"] or "null") or {}
    if (context.get("appDeliveryFacts") or {}).get("assistance") == "hint":
        return True
    raw = context.get("rawSubmission")
    if row["request_fingerprint"] is None or not raw:
        return False
    # A weakness row can retain an older failure or move to a newer attempt.
    # The answer owner's fingerprint still records the original hint flag for
    # this exact submission, including closed-option answers.
    return row["request_fingerprint"] == submission_fingerprint(
        raw["answer"], raw["answerPayload"], raw["action"], hint_used=True
    )


def _project_units(
    conn: sqlite3.Connection, unit_ids: Iterable[str], policy: ReleasePolicy
) -> list[UnitRelease]:
    ids = tuple(unit_ids)
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    attempts: dict[str, list[AttemptFact]] = defaultdict(list)
    for row in conn.execute(
        f"""SELECT q.learning_unit_id, a.result, a.created_at,
                   a.observation_context_json, i.request_fingerprint,
                   EXISTS (
                       SELECT 1 FROM weakness_items w
                       WHERE w.learning_unit_id = q.learning_unit_id AND w.attempt_id = a.id
                         AND (w.evidence_type = ? OR (w.evidence_type IS NULL AND w.missing_point = ?))
                   ) AS has_hint_dependency
            FROM questions q
            JOIN answer_attempts a ON a.question_id = q.id
            LEFT JOIN answer_attempt_idempotency i ON i.attempt_id = a.id
            WHERE q.learning_unit_id IN ({placeholders})
            ORDER BY a.rowid""",
        (EVIDENCE_HINT_DEPENDENCY, HINT_DEPENDENCY_MISSING_POINT, *ids),
    ):
        attempts[row["learning_unit_id"]].append(
            AttemptFact(
                _attempt_time(row["created_at"]),
                row["result"],
                hint_used=row["result"] == "correct" and _used_hint(row),
            )
        )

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
        derive_release(
            unit_id, attempts[unit_id], has_fsrs_reviews=unit_id in reviewed_units, policy=policy
        )
        for unit_id in ids
    ]


def read_unit_release(
    learning_unit_id: str, *, db_path: Path | str | None = None
) -> UnitRelease | None:
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        if get_learning_unit(conn, learning_unit_id) is None:
            return None
        return _project_units(conn, [learning_unit_id], ReleasePolicy.from_environment())[0]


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
        if source is None:
            return ReleaseSummary(released=0, total=0)
        units = list_current_learning_units(conn, source["documentId"])
        projections = _project_units(
            conn,
            (unit["id"] for unit in units if unit["status"] not in HIDDEN_UNIT_STATUSES),
            ReleasePolicy.from_environment(),
        )
        return ReleaseSummary(
            released=sum(unit.state == "released" for unit in projections),
            total=len(projections),
        )
