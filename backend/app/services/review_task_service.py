"""Persistent executable review tasks backed by WeaknessItem records."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage.history import SupersededScopeError, require_current_unit
from app.storage.repositories import (
    list_current_review_tasks,
    list_document_ids_with_weakness_items,
    list_weakness_items,
)

from app.storage import (
    connection,
    find_review_task_for_weakness,
    get_readonly_connection,
    get_latest_review_validation_feedback,
    get_review_task,
    update_review_task_completed,
    update_review_task_started,
)

REVIEW_LEARNING_UNIT = "review_learning_unit"
PENDING = "pending"
IN_PROGRESS = "in_progress"
AWAITING_VALIDATION = "awaiting_validation"
VALIDATED = "validated"

FAILURE_RESULTS = frozenset({"wrong", "partial"})


class ReviewTaskTransitionError(ValueError):
    def __init__(self, *, current_status: str, action: str) -> None:
        self.current_status = current_status
        self.action = action
        super().__init__(f"cannot {action} review task from {current_status}")


class LegacyWeaknessReviewTaskReadOnlyError(ValueError):
    """R1-005 phase 1: WeaknessItem-backed review tasks are frozen.

    Historical rows and their validation columns stay readable forever, but no
    new write may move them: the weakness queue is retired, so a client still
    holding an old link gets a stable, explainable refusal instead of a
    half-applied transition.
    """

    code = "LEGACY_WEAKNESS_READ_ONLY"

    def __init__(self, *, review_task_id: str) -> None:
        self.review_task_id = review_task_id
        super().__init__(
            "legacy weakness review tasks are read-only; use the weakness list instead"
        )


def _assert_weakness_task_writable(row: sqlite3.Row, *, review_task_id: str) -> None:
    """Refuse writes to the retired shape, keeping the recall shape working."""
    if row["weakness_item_id"] is not None:
        raise LegacyWeaknessReviewTaskReadOnlyError(review_task_id=review_task_id)


@dataclass(frozen=True, slots=True)
class ReopenDecision:
    """Review-domain decision for a task that just gained new evidence."""

    next_status: str
    reopen: bool
    reason: str


@dataclass(frozen=True, slots=True)
class ReopenOutcome:
    """What actually happened when new evidence reached a review task."""

    applied: bool
    task_id: str | None
    previous_status: str | None
    next_status: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ReconcileSkip:
    """One WeaknessItem that the repair scan did not turn into a task."""

    weakness_item_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    """Outcome of an idempotent ReviewTask repair scan."""

    scanned: int = 0
    created: int = 0
    skipped: tuple[ReconcileSkip, ...] = ()
    candidates: tuple[str, ...] = ()
    dry_run: bool = False
    documents: int = 0

    def merged(self, other: "ReconcileResult") -> "ReconcileResult":
        return ReconcileResult(
            scanned=self.scanned + other.scanned,
            created=self.created + other.created,
            skipped=self.skipped + other.skipped,
            candidates=self.candidates + other.candidates,
            dry_run=self.dry_run,
            documents=self.documents + other.documents,
        )


def reconcile_decision(current_status: str, observed_result: str) -> ReopenDecision:
    """Decide the review-task status for one new observation.

    Only a real failure observation can move a task, and only a previously
    validated task reopens. Every other state keeps its status while the task's
    source evidence still advances to the newest Attempt.
    """
    if observed_result not in FAILURE_RESULTS:
        return ReopenDecision(
            next_status=current_status,
            reopen=False,
            reason="not_a_failure_observation",
        )
    if current_status == VALIDATED:
        return ReopenDecision(next_status=PENDING, reopen=True, reason="reopened_from_validated")
    return ReopenDecision(
        next_status=current_status,
        reopen=False,
        reason="status_preserved",
    )


def sync_review_task_evidence_in_connection(
    conn: sqlite3.Connection,
    *,
    weakness_item_id: str | None,
    attempt_id: str,
    observed_result: str,
) -> ReopenOutcome:
    """Report that new evidence arrived, without touching the retired shape.

    R1-005 phase 1 retired the WeaknessItem-backed review task: a failure
    observation still creates the Attempt and the WeaknessItem (the caller's
    transaction owns those), but it no longer creates, advances, or reopens a
    review task. Historical rows keep every column they already had.

    The call is kept as an explicit no-op instead of being deleted so the two
    callers state "the weakness queue is retired" at the point where they used
    to write, rather than silently dropping a step.
    """
    if not conn.in_transaction:
        raise RuntimeError(
            "sync_review_task_evidence_in_connection requires a caller-owned transaction"
        )
    if not weakness_item_id:
        return ReopenOutcome(
            applied=False,
            task_id=None,
            previous_status=None,
            next_status=None,
            reason="no_task",
        )
    return ReopenOutcome(
        applied=False,
        task_id=None,
        previous_status=None,
        next_status=None,
        reason="legacy_weakness_retired",
    )


@dataclass(slots=True)
class ReviewTask:
    id: str
    weakness_item_id: str
    document_id: str
    learning_unit_id: str
    learning_unit_title: str
    question_id: str
    question_stem: str
    source_attempt_id: str
    action_type: str
    status: str
    concept: str
    missing_point: str
    error_reason: str
    source_refs: list[dict[str, Any]]
    created_at: str
    started_at: str | None
    action_completed_at: str | None
    validation_attempt_id: str | None
    validation_count: int
    validation_result: str | None
    validated_at: str | None
    validation_feedback: "ReviewTaskValidationFeedback | None"


@dataclass(slots=True)
class ReviewTaskValidationFeedback:
    result: str
    missing_points: list[str]
    error_reason: str
    explanation: str
    source_refs: list[dict[str, Any]]
    created_at: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _json_list(value: object) -> list[dict[str, Any]]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _json_string_list(value: object) -> list[str]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _to_review_task(
    row: sqlite3.Row,
    validation_feedback_row: sqlite3.Row | None = None,
) -> ReviewTask:
    feedback = None
    if validation_feedback_row is not None:
        feedback = ReviewTaskValidationFeedback(
            result=str(validation_feedback_row["result"]),
            missing_points=_json_string_list(validation_feedback_row["missing_points_json"]),
            error_reason=str(validation_feedback_row["error_reason"] or ""),
            explanation=str(validation_feedback_row["explanation"] or ""),
            source_refs=_json_list(validation_feedback_row["source_refs_json"]),
            created_at=str(validation_feedback_row["created_at"]),
        )
    return ReviewTask(
        id=str(row["id"]),
        weakness_item_id=str(row["weakness_item_id"]),
        document_id=str(row["document_id"]),
        learning_unit_id=str(row["learning_unit_id"]),
        learning_unit_title=str(row["learning_unit_title"] or ""),
        question_id=str(row["question_id"]),
        question_stem=str(row["question_stem"] or ""),
        source_attempt_id=str(row["source_attempt_id"]),
        action_type=str(row["action_type"]),
        status=str(row["status"]),
        concept=str(row["concept"] or ""),
        missing_point=str(row["missing_point"] or ""),
        error_reason=str(row["error_reason"] or ""),
        source_refs=_json_list(row["source_refs_json"]),
        created_at=str(row["created_at"]),
        started_at=str(row["started_at"]) if row["started_at"] else None,
        action_completed_at=(
            str(row["action_completed_at"]) if row["action_completed_at"] else None
        ),
        validation_attempt_id=(
            str(row["validation_attempt_id"]) if row["validation_attempt_id"] else None
        ),
        validation_count=int(row["validation_count"] or 0),
        validation_result=(
            str(row["validation_result"]) if row["validation_result"] else None
        ),
        validated_at=str(row["validated_at"]) if row["validated_at"] else None,
        validation_feedback=feedback,
    )


def ensure_review_task_for_weakness_in_connection(
    conn: sqlite3.Connection,
    weakness_item_id: str,
) -> sqlite3.Row | None:
    """Return the existing task for a WeaknessItem. Never creates one.

    R1-005 phase 1 retired the weakness queue, so the name is kept only for its
    remaining read semantics: callers that used to rely on "ensure" now get
    ``None`` when the weakness never had a task (the normal case for new data)
    and the untouched historical row when it did.
    """
    if not conn.in_transaction:
        raise RuntimeError(
            "ensure_review_task_for_weakness_in_connection requires a caller-owned transaction"
        )
    return find_review_task_for_weakness(conn, weakness_item_id)


def get_or_create_review_task(
    weakness_item_id: str,
    *,
    db_path: Path | str,
) -> ReviewTask | None:
    """Read the historical task for a WeaknessItem; the "create" half is gone.

    Kept as a read-only lookup because other modules still ask "is there a task
    for this weakness?". It opens a read-only connection: a read must not write.
    """
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        row = find_review_task_for_weakness(conn, weakness_item_id)
    return _to_review_task(row) if row is not None else None


def list_review_tasks_for_document(
    document_id: str,
    *,
    db_path: Path | str,
) -> list[ReviewTask]:
    """Pure read of persisted tasks; task creation happens on the write path."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        rows = list_current_review_tasks(conn, document_id)
        tasks = [
            _to_review_task(
                row,
                get_latest_review_validation_feedback(conn, review_task_id=str(row["id"])),
            )
            for row in rows
        ]
    return tasks


def reconcile_review_tasks_for_document(
    document_id: str,
    *,
    db_path: Path | str,
    dry_run: bool = False,
) -> ReconcileResult:
    """Report which WeaknessItems lack a task, without ever creating one.

    R1-005 phase 1 froze task creation, so this repair scan is now a read-only
    report: both the dry run and the normal run return ``created=0`` and only
    list missing candidates. Kept as a stable entry point so startup and
    operators get an explicit "nothing was created" answer instead of an
    ImportError.
    """
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        weaknesses = list_weakness_items(conn, document_id)
        candidates: list[str] = []
        skipped: list[ReconcileSkip] = []
        for weakness in weaknesses:
            weakness_id = str(weakness["id"])
            if find_review_task_for_weakness(conn, weakness_id) is not None:
                continue
            if not _is_current_weakness(conn, weakness):
                skipped.append(ReconcileSkip(weakness_id, "superseded_scope"))
                continue
            candidates.append(weakness_id)
    return ReconcileResult(
        scanned=len(weaknesses),
        created=0,
        skipped=tuple(skipped),
        candidates=tuple(candidates),
        dry_run=dry_run,
        documents=1,
    )


def reconcile_all_review_tasks(
    *,
    db_path: Path | str,
    dry_run: bool = False,
) -> ReconcileResult:
    """Read-only repair scan across every document that owns WeaknessItems."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        document_ids = list_document_ids_with_weakness_items(conn)

    total = ReconcileResult(dry_run=dry_run)
    for document_id in document_ids:
        total = total.merged(
            reconcile_review_tasks_for_document(document_id, db_path=db_path, dry_run=dry_run)
        )
    return total


def _is_current_weakness(conn: sqlite3.Connection, weakness: sqlite3.Row) -> bool:
    try:
        require_current_unit(conn, str(weakness["learning_unit_id"]))
    except SupersededScopeError:
        return False
    return True


def get_review_task_by_id(
    review_task_id: str,
    *,
    db_path: Path | str,
) -> ReviewTask | None:
    # Detail reads follow the same contract as the document list: a read must
    # never create or migrate storage, so a missing database is an error.
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        row = get_review_task(conn, review_task_id)
        if row is not None:
            require_current_unit(conn, str(row["learning_unit_id"]))
        feedback = (
            get_latest_review_validation_feedback(conn, review_task_id=review_task_id)
            if row is not None
            else None
        )
    return _to_review_task(row, feedback) if row is not None else None


def start_review_task(
    review_task_id: str,
    *,
    db_path: Path | str,
) -> ReviewTask | None:
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        row = get_review_task(conn, review_task_id)
        if row is None:
            conn.rollback()
            return None

        try:
            _assert_weakness_task_writable(row, review_task_id=review_task_id)
        except LegacyWeaknessReviewTaskReadOnlyError:
            conn.rollback()
            raise

        require_current_unit(conn, str(row["learning_unit_id"]))
        status = str(row["status"])
        if status not in (PENDING, IN_PROGRESS):
            conn.rollback()
            raise ReviewTaskTransitionError(current_status=status, action="start")
        if status not in (IN_PROGRESS, AWAITING_VALIDATION):
            update_review_task_started(
                conn,
                review_task_id=review_task_id,
                started_at=_now(),
            )
        row = get_review_task(conn, review_task_id)
        conn.commit()
    return _to_review_task(row) if row is not None else None


def complete_review_task_action(
    review_task_id: str,
    *,
    db_path: Path | str,
) -> ReviewTask | None:
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        row = get_review_task(conn, review_task_id)
        if row is None:
            conn.rollback()
            return None

        try:
            _assert_weakness_task_writable(row, review_task_id=review_task_id)
        except LegacyWeaknessReviewTaskReadOnlyError:
            conn.rollback()
            raise

        require_current_unit(conn, str(row["learning_unit_id"]))
        status = str(row["status"])
        if status not in (IN_PROGRESS, AWAITING_VALIDATION):
            conn.rollback()
            raise ReviewTaskTransitionError(current_status=status, action="complete")
        if status == IN_PROGRESS:
            update_review_task_completed(
                conn,
                review_task_id=review_task_id,
                action_completed_at=_now(),
            )
        row = get_review_task(conn, review_task_id)
        conn.commit()
    return _to_review_task(row) if row is not None else None
