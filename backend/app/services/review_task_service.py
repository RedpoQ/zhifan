"""Persistent executable review tasks backed by WeaknessItem records."""

from __future__ import annotations

import json
import sqlite3
import uuid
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
    get_connection,
    get_readonly_connection,
    get_latest_review_validation_feedback,
    get_review_task,
    get_weakness_item,
    insert_review_task,
    sync_review_task_source_attempt,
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
    """Record one Attempt as a review task's current evidence.

    This is the Review domain's only in-transaction state transition for new
    evidence, and it is also where a failure observation creates the task. The
    caller owns the transaction: this function never begins, commits, or rolls
    back, and it lets exceptions propagate so the caller's rollback covers the
    whole write.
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

    existing = find_review_task_for_weakness(conn, weakness_item_id)
    task = ensure_review_task_for_weakness_in_connection(conn, weakness_item_id)
    if task is None:
        return ReopenOutcome(
            applied=False,
            task_id=None,
            previous_status=None,
            next_status=None,
            reason="no_task",
        )
    created = existing is None

    previous_status = str(task["status"])
    decision = reconcile_decision(previous_status, observed_result)
    rows = sync_review_task_source_attempt(
        conn,
        review_task_id=str(task["id"]),
        source_attempt_id=attempt_id,
        next_status=decision.next_status,
    )
    return ReopenOutcome(
        applied=rows == 1,
        task_id=str(task["id"]),
        previous_status=None if created else previous_status,
        next_status=decision.next_status,
        reason="created" if created else decision.reason,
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


def _insert_for_weakness(conn: sqlite3.Connection, weakness: sqlite3.Row) -> None:
    insert_review_task(
        conn,
        id=f"review-task-{uuid.uuid4().hex[:12]}",
        weakness_item_id=str(weakness["id"]),
        document_id=str(weakness["document_id"]),
        learning_unit_id=str(weakness["learning_unit_id"]),
        question_id=str(weakness["question_id"]),
        source_attempt_id=str(weakness["attempt_id"]),
        action_type=REVIEW_LEARNING_UNIT,
        status=PENDING,
        created_at=_now(),
    )


def ensure_review_task_for_weakness_in_connection(
    conn: sqlite3.Connection,
    weakness_item_id: str,
) -> sqlite3.Row | None:
    """Return the task for a WeaknessItem, creating it once if missing.

    Runs inside the caller's transaction so a failure observation and its task
    commit or roll back together. The UNIQUE(weakness_item_id) constraint is
    the final guard when two connections race.
    """
    if not conn.in_transaction:
        raise RuntimeError(
            "ensure_review_task_for_weakness_in_connection requires a caller-owned transaction"
        )
    weakness = get_weakness_item(conn, weakness_item_id)
    if weakness is None:
        return None
    require_current_unit(conn, str(weakness["learning_unit_id"]))
    row = find_review_task_for_weakness(conn, weakness_item_id)
    if row is None:
        try:
            _insert_for_weakness(conn, weakness)
        except sqlite3.IntegrityError:
            # Only a lost UNIQUE(weakness_item_id) race is benign, and only if
            # the winner's row is visible here. Otherwise the failure is real
            # (id collision, missing foreign key, ...) and must abort the
            # caller's transaction rather than look like "no task".
            row = find_review_task_for_weakness(conn, weakness_item_id)
            if row is None:
                raise
        else:
            row = find_review_task_for_weakness(conn, weakness_item_id)
    return row


def get_or_create_review_task(
    weakness_item_id: str,
    *,
    db_path: Path | str,
) -> ReviewTask | None:
    with closing(get_connection(Path(db_path))) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = ensure_review_task_for_weakness_in_connection(conn, weakness_item_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise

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
    """Idempotently give current WeaknessItems the review task they own.

    Repair path for facts written before tasks were created on the write path.
    It only creates what is missing: it never rewrites an existing task and
    never materializes a task for a superseded revision.
    """
    if dry_run:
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
            dry_run=True,
            documents=1,
        )

    scanned = 0
    created = 0
    skipped = []
    with closing(get_connection(Path(db_path))) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            for weakness in list_weakness_items(conn, document_id):
                scanned += 1
                weakness_id = str(weakness["id"])
                if find_review_task_for_weakness(conn, weakness_id) is not None:
                    continue
                try:
                    row = ensure_review_task_for_weakness_in_connection(conn, weakness_id)
                except SupersededScopeError:
                    skipped.append(ReconcileSkip(weakness_id, "superseded_scope"))
                    continue
                if row is None:
                    skipped.append(ReconcileSkip(weakness_id, "weakness_missing"))
                    continue
                created += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return ReconcileResult(
        scanned=scanned,
        created=created,
        skipped=tuple(skipped),
        dry_run=False,
        documents=1,
    )


def reconcile_all_review_tasks(
    *,
    db_path: Path | str,
    dry_run: bool = False,
) -> ReconcileResult:
    """Repair scan across every document that owns WeaknessItems."""
    if dry_run:
        with closing(get_readonly_connection(db_path)) as conn:
            conn.execute("BEGIN;")
            document_ids = list_document_ids_with_weakness_items(conn)
    else:
        with closing(get_connection(Path(db_path))) as conn:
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
