"""Read-only question selection and pre-write guard for the new due-card entry."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.models.answer_submission import (
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_MISSING_POINT,
)
from app.services.release_projection_service import review_card_eligible_in_connection
from app.storage.attempt_outcome_repository import list_attempt_outcomes_for_learning_unit
from app.storage.objective_review_repository import (
    list_attempt_outcomes_for_objective_version,
    list_questions_for_objective_version,
)
from app.storage.repositories import get_question, list_questions

Judgeable = Callable[[Any], bool]
TRANSFER_GENERATION_PATH = "due_review_transfer_v1"


def variant_question_id(card_id: str, due_at: str) -> str:
    identity = json.dumps([card_id, due_at], ensure_ascii=False, separators=(",", ":"))
    return "transfer-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def is_due_review_variant_question(row: object) -> bool:
    snapshot = _json_object(row["instrument_snapshot_json"])
    generation = _json_object(snapshot.get("generation"))
    return (
        str(row["id"]).startswith("transfer-")
        or generation.get("path") == TRANSFER_GENERATION_PATH
    )


def due_review_variant_matches_card(row: object, card_id: str, due_at: str) -> bool:
    if not is_due_review_variant_question(row):
        return True
    snapshot = _json_object(row["instrument_snapshot_json"])
    generation = _json_object(snapshot.get("generation"))
    criterion = _json_object(snapshot.get("evaluationCriterion"))
    transfer = _json_object(criterion.get("transfer"))
    return (
        str(row["id"]) == variant_question_id(card_id, due_at)
        and generation.get("path") == TRANSFER_GENERATION_PATH
        and transfer == {"cardId": card_id, "reviewDueAt": due_at}
    )


@dataclass(frozen=True, slots=True)
class ReviewCardPreflight:
    """The GET snapshot a new-entry POST was built from, checked before writes."""

    card_id: str
    expected_due_at: str
    now: datetime


def _rank_locally_judgeable_question(
    candidates: list[Any], outcomes: list[Any], judgeable: Judgeable
) -> tuple[Any | None, Literal["unseen", "retry", "redo"] | None]:
    """Unseen, then failed, then redo; a redo is not a fresh scenario claim.

    The one ranking shape for every review target: the callers differ only in how
    they scope the candidate Questions and the Attempt outcomes.
    """
    candidates = [
        row for row in candidates
        if judgeable(row) and not is_due_review_variant_question(row)
    ]
    if not candidates:
        return None, None
    latest: dict[str, str] = {}
    for outcome in outcomes:
        latest.setdefault(str(outcome["question_id"]), str(outcome["result"]))
    for row in candidates:
        if str(row["id"]) not in latest:
            return row, "unseen"
    for row in candidates:
        if latest[str(row["id"])] in {"wrong", "partial", "unknown"}:
            return row, "retry"
    return candidates[0], "redo"


def select_locally_judgeable_question(
    conn: Any, learning_unit_id: str, judgeable: Judgeable
) -> tuple[Any | None, Literal["unseen", "retry", "redo"] | None]:
    """A Unit target's next question, ranked by the one shared rule."""
    return _rank_locally_judgeable_question(
        list_questions(conn, learning_unit_id),
        list_attempt_outcomes_for_learning_unit(conn, learning_unit_id),
        judgeable,
    )


def select_locally_judgeable_question_for_objective(
    conn: Any, objective_version_id: str, judgeable: Judgeable
) -> tuple[Any | None, Literal["unseen", "retry", "redo"] | None]:
    """An Objective target's next question; it names no LearningUnit."""
    return _rank_locally_judgeable_question(
        list_questions_for_objective_version(conn, objective_version_id),
        list_attempt_outcomes_for_objective_version(conn, objective_version_id),
        judgeable,
    )


def select_transfer_anchor(conn: Any, learning_unit_id: str) -> Any | None:
    """Prefer the newest wrong/hint-dependent attempt, then the newest judged one."""
    rows = list(conn.execute(
        """SELECT q.*, a.result,
                  EXISTS (
                      SELECT 1 FROM weakness_items w
                      WHERE w.attempt_id = a.id
                        AND (w.evidence_type = ? OR (w.evidence_type IS NULL AND w.missing_point = ?))
                  ) AS has_hint_dependency
           FROM answer_attempts a
           JOIN questions q ON q.id = a.question_id
           WHERE q.learning_unit_id = ?
           ORDER BY a.created_at DESC, a.rowid DESC""",
        (EVIDENCE_HINT_DEPENDENCY, HINT_DEPENDENCY_MISSING_POINT, learning_unit_id),
    ))
    for row in rows:
        if row["result"] == "wrong" or row["has_hint_dependency"]:
            return row
    for row in rows:
        if row["result"] != "unknown":
            return row
    return None


def review_card_allows_question_in_connection(
    conn: Any, card_id: str, question_id: str, judgeable: Judgeable,
    *, expected_due_at: str, now: datetime | None = None,
) -> bool:
    """The judge predicate is owned by Answer; the queue rule by Release."""
    question = get_question(conn, question_id)
    if question is None or not judgeable(question):
        return False
    if not due_review_variant_matches_card(question, card_id, expected_due_at):
        return False
    return review_card_eligible_in_connection(
        conn, card_id, question["learning_unit_id"],
        expected_due_at=expected_due_at,
        question_objective_version_id=question["objective_version_id"],
        now=datetime.now(UTC) if now is None else now,
        require_current_material=is_due_review_variant_question(question),
    )
