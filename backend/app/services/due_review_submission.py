"""Read-only question selection and pre-write guard for the new due-card entry."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.services.release_projection_service import review_card_eligible_in_connection
from app.storage.attempt_outcome_repository import list_attempt_outcomes_for_learning_unit
from app.storage.repositories import get_question, list_questions

Judgeable = Callable[[Any], bool]


@dataclass(frozen=True, slots=True)
class ReviewCardPreflight:
    """The GET snapshot a new-entry POST was built from, checked before writes."""

    card_id: str
    expected_due_at: str
    now: datetime


def select_locally_judgeable_question(
    conn: Any, learning_unit_id: str, judgeable: Judgeable
) -> tuple[Any | None, Literal["unseen", "retry", "redo"] | None]:
    """Unseen, then failed, then redo; a redo is not a fresh scenario claim."""
    candidates = [row for row in list_questions(conn, learning_unit_id) if judgeable(row)]
    if not candidates:
        return None, None
    latest: dict[str, str] = {}
    for outcome in list_attempt_outcomes_for_learning_unit(conn, learning_unit_id):
        latest.setdefault(str(outcome["question_id"]), str(outcome["result"]))
    for row in candidates:
        if str(row["id"]) not in latest:
            return row, "unseen"
    for row in candidates:
        if latest[str(row["id"])] in {"wrong", "partial", "unknown"}:
            return row, "retry"
    return candidates[0], "redo"


def review_card_allows_question_in_connection(
    conn: Any, card_id: str, question_id: str, judgeable: Judgeable,
    *, expected_due_at: str, now: datetime | None = None,
) -> bool:
    """The judge predicate is owned by Answer; the queue rule by Release."""
    question = get_question(conn, question_id)
    if question is None or not judgeable(question):
        return False
    return review_card_eligible_in_connection(
        conn, card_id, str(question["learning_unit_id"]),
        expected_due_at=expected_due_at,
        now=datetime.now(UTC) if now is None else now,
    )
