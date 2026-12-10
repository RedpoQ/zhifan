"""Product goals, intent versions, lifecycle and plans (application layer).

Why this exists next to ``goal_objective_service`` (plan §5.1, §5.2):

* the strict Slice-1A model keeps its semantics: a ``goal_version`` still needs a
  document scope and sealed ``ObjectiveVersion`` rows, and nothing here writes,
  relaxes or bypasses it;
* a product goal is the user-facing thing: a name, an optional short name, a
  kind, an optional deadline / weekly budget / completion criteria, a lifecycle
  and a plan. **It needs no document, no Objective and no task.**

Decisions this module owns:

* editing a semantic intent field appends the next intent version; versions are
  never updated or deleted (the database triggers enforce it);
* lifecycle is an event stream (``created``/``resumed``/``paused``/``completed``/
  ``archived``) with one allowed-transition table. Archiving never deletes
  activities or notes;
* a plan proposal is persisted, and accepting it inserts a **new** revision with
  its own task rows; earlier revisions and their task history stay readable;
* a task's ``done`` means "the user finished this task". It never changes the
  goal's lifecycle, never resolves a capability and never becomes an evidence or
  mastery claim. ``update_plan_task`` cannot even reach those tables.

All SQL lives in ``app/storage/goal_intent_repository.py``; this module owns the
decisions (what is valid, which version is next, which transition is allowed) and
the transaction boundaries.
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Iterable, Mapping
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.storage import database as storage_database
from app.storage.database import connection, get_readonly_connection
from app.storage.goal_intent_repository import (
    current_intent_version,
    current_plan_revision,
    find_adopted_revision,
    find_completion_confirmation,
    get_capability,
    get_phase,
    get_plan_revision,
    insert_capability,
    insert_completion_confirmation,
    insert_goal,
    insert_intent_version,
    insert_lifecycle_event,
    insert_phase,
    insert_plan_revision,
    insert_plan_task,
    latest_completion_confirmation,
    latest_lifecycle_event,
    list_capabilities,
    list_goal_rows,
    list_intent_versions,
    list_lifecycle_events,
    list_phases,
    list_plan_revisions,
    next_confirmation_no,
    next_intent_version_no,
    next_plan_revision_no,
    update_plan_task_details,
    update_plan_task_status,
)
from app.storage.goal_intent_repository import (
    get_goal as _get_goal_row,
)
from app.storage.goal_intent_repository import (
    get_plan_task as _get_plan_task_row,
)
from app.storage.goal_intent_repository import (
    list_plan_tasks as _list_plan_tasks,
)

logger = logging.getLogger(__name__)

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"
UNCHANGED = "unchanged"

#: Response status of ``POST /goals/{id}/completion-confirmation`` when the user
#: already confirmed exactly this intent version. Distinct from the derived
#: ``completionConfirmation.status`` values: it reports what this request did.
COMPLETION_CONFIRMATION_ALREADY_CONFIRMED = "already_confirmed"

GOAL_KINDS = frozenset({"exam", "project", "open_learning"})
LIFECYCLE_STATUSES = frozenset({"active", "paused", "completed", "archived"})
TASK_STATUSES = frozenset({"todo", "in_progress", "done", "skipped", "cancelled"})
PHASE_STATUSES = frozenset({"planned", "active", "completed", "skipped"})

#: ``None`` marks "not provided" so an omitted field keeps its current value while
#: an explicit ``None`` clears an optional one.
UNSET: Any = object()

#: Status -> the event that produces it. ``created`` is only used for the first
#: event, where ``from_status`` is NULL.
_EVENT_FOR_STATUS = {
    "active": "resumed",
    "paused": "paused",
    "completed": "completed",
    "archived": "archived",
}

ALLOWED_LIFECYCLE_TRANSITIONS: Mapping[str, frozenset[str]] = {
    "active": frozenset({"paused", "completed", "archived"}),
    "paused": frozenset({"active", "completed", "archived"}),
    "completed": frozenset({"archived"}),
    "archived": frozenset(),
}

#: Derived states of the completion confirmation. They are computed at read time
#: from the rows, never stored, and they never change ``lifecycleStatus``.
#:
#: * ``unknown``: no confirmation on record - a goal that is not completed yet, or
#:   a goal completed before ``goal_completion_confirmations`` existed. History is
#:   never backfilled, because which version was current then is not recoverable;
#: * ``confirmed``: the newest confirmation names the current intent version;
#: * ``reconfirm_required``: the criteria changed after the confirmation, so the
#:   assertion now refers to an older version.
COMPLETION_CONFIRMATION_UNKNOWN = "unknown"
COMPLETION_CONFIRMATION_CONFIRMED = "confirmed"
COMPLETION_CONFIRMATION_RECONFIRM_REQUIRED = "reconfirm_required"

#: Legal task moves. ``done``/``cancelled`` are terminal: a finished task is a
#: fact, and re-opening it would rewrite history instead of recording a new task.
ALLOWED_TASK_TRANSITIONS: Mapping[str, frozenset[str]] = {
    "todo": frozenset({"in_progress", "done", "skipped", "cancelled"}),
    "in_progress": frozenset({"todo", "done", "skipped", "cancelled"}),
    "skipped": frozenset({"todo"}),
    "done": frozenset(),
    "cancelled": frozenset(),
}


class GoalError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        self.code = code
        self.status = status
        super().__init__(message)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (architecture gate
    G10), so it asks the application layer instead. The attribute is read at call
    time so tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _text(value: object, *, message: str) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        raise GoalError("INVALID_GOAL_INPUT", message)
    return text


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _description(value: object) -> str:
    return "" if value is None else str(value)


def _goal_kind(value: object) -> str:
    kind = str(value if value is not None else "").strip()
    if kind not in GOAL_KINDS:
        raise GoalError(
            "INVALID_GOAL_KIND", "目标类型必须是考试、作品或开放学习之一。"
        )
    return kind


def _member(value: object, allowed: frozenset[str], *, code: str, message: str) -> str:
    text = str(value if value is not None else "").strip()
    if text not in allowed:
        raise GoalError(code, message)
    return text


def _calendar_date(value: object, *, message: str) -> str:
    """A local calendar date (``YYYY-MM-DD``); no UTC conversion, no day shift."""
    text = str(value if value is not None else "").strip()
    try:
        if len(text) != 10 or text[4] != "-" or text[7] != "-":
            raise ValueError("shape")
        if date.fromisoformat(text).isoformat() != text:
            raise ValueError("shape")
    except ValueError as exc:
        raise GoalError("INVALID_GOAL_INPUT", message) from exc
    return text


def _optional_date(value: object, *, message: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _calendar_date(value, message=message)


def _optional_budget(value: object) -> int | None:
    """Weekly budget in minutes; unknown stays ``None``, never ``0``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise GoalError("INVALID_GOAL_INPUT", "周预算必须是以分钟为单位的正整数。")
    if value <= 0:
        raise GoalError("INVALID_GOAL_INPUT", "周预算必须大于 0；未知时间请留空。")
    return value


def _optional_estimate(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise GoalError("INVALID_PLAN_TASK", "预计时长必须是以分钟为单位的正整数。")
    if value <= 0:
        raise GoalError("INVALID_PLAN_TASK", "预计时长必须大于 0；未知时间请留空。")
    return value


def _sort_order(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise GoalError("INVALID_GOAL_INPUT", "排序值必须是整数。")
    return value


def _expected_intent_version_no(value: object) -> int:
    """The version the user actually looked at (ADR 2026-11-08 §5).

    Required on purpose: allowing it to be omitted would let the server pick a
    version the user may never have seen and persist that as the user's own
    assertion, which is append-only and therefore not undoable.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise GoalError(
            "INVALID_COMPLETION_CONFIRMATION",
            "确认完成条件必须指定用户已查看的意图版本号 expectedIntentVersionNo。",
            422,
        )
    return value


def _expected_confirmation_no(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GoalError(
            "INVALID_COMPLETION_CONFIRMATION",
            "expectedConfirmationNo 必须是非负整数。",
            422,
        )
    return value


# ---------------------------------------------------------------------------
# Row dictionaries
# ---------------------------------------------------------------------------


def _intent_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goalId": row["goal_id"],
        "versionNo": row["version_no"],
        "name": row["name"],
        "shortName": row["short_name"],
        "description": row["description"],
        "goalKind": row["goal_kind"],
        "deadline": row["deadline"],
        "weeklyBudgetMinutes": row["weekly_budget_minutes"],
        "completionCriteria": row["completion_criteria"],
        "source": row["source"],
        "migrationVersion": row["migration_version"],
        "createdAt": row["created_at"],
    }


def _lifecycle_event_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "eventKind": row["event_kind"],
        "fromStatus": row["from_status"],
        "toStatus": row["to_status"],
        "note": row["note"],
        "occurredAt": row["occurred_at"],
        "createdAt": row["created_at"],
    }


def _capability_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goalId": row["goal_id"],
        "name": row["name"],
        "description": row["description"],
        "sortOrder": row["sort_order"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _phase_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goalId": row["goal_id"],
        "name": row["name"],
        "description": row["description"],
        "status": row["status"],
        "sortOrder": row["sort_order"],
        "startOn": row["start_on"],
        "endOn": row["end_on"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _plan_revision_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "goalId": row["goal_id"],
        "revisionNo": row["revision_no"],
        "proposalRevisionId": row["proposal_revision_id"],
        "title": row["title"],
        "summary": row["summary"],
        "createdAt": row["created_at"],
        "acceptedAt": row["accepted_at"],
        "status": "proposal" if row["revision_no"] is None else "accepted",
    }


def _plan_task_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "planRevisionId": row["plan_revision_id"],
        "goalId": row["goal_id"],
        "phaseId": row["phase_id"],
        "capabilityId": row["capability_id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "sortOrder": row["sort_order"],
        "dueOn": row["due_on"],
        "estimatedMinutes": row["estimated_minutes"],
        "completedAt": row["completed_at"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


# ---------------------------------------------------------------------------
# Lookups that raise the frozen errors
# ---------------------------------------------------------------------------


def _require_goal(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row:
    row = _get_goal_row(conn, goal_id)
    if row is None:
        raise GoalError("RESOURCE_NOT_FOUND", "目标不存在。", 404)
    return row


def _require_current_intent(conn: sqlite3.Connection, goal_id: str) -> sqlite3.Row:
    row = current_intent_version(conn, goal_id)
    if row is None:
        raise GoalError(
            "MIGRATION_REQUIRED", "该目标还没有产品意图版本，需先迁移。", 409
        )
    return row


def _lifecycle_status(conn: sqlite3.Connection, goal_id: str) -> str | None:
    """Current lifecycle status; ``None`` for a goal only the strict model knows."""
    event = latest_lifecycle_event(conn, goal_id)
    return None if event is None else event["to_status"]


def require_writable(conn: sqlite3.Connection, goal_id: str) -> None:
    if _lifecycle_status(conn, goal_id) == "archived":
        raise GoalError("GOAL_ARCHIVED", "目标已归档，不能再修改。", 409)


def _require_plan_revision(conn: sqlite3.Connection, revision_id: str) -> sqlite3.Row:
    row = get_plan_revision(conn, revision_id)
    if row is None:
        raise GoalError("RESOURCE_NOT_FOUND", "计划版本不存在。", 404)
    return row


def _require_plan_task(conn: sqlite3.Connection, task_id: str, goal_id: str | None = None) -> sqlite3.Row:
    """The task, or the frozen 404; ``goal_id`` also requires its ownership."""
    row = _get_plan_task_row(conn, task_id)
    if row is None or (goal_id is not None and row["goal_id"] != goal_id):
        raise GoalError("RESOURCE_NOT_FOUND", "计划任务不存在或不属于该目标。", 404)
    return row


def _translate_integrity_error(exc: sqlite3.IntegrityError) -> GoalError:
    """Turn a storage-level guard into the frozen domain code.

    The database owns a few invariants itself (next version number, adoption once
    per proposal, no duplicate names). They normally lose the race only when a
    concurrent writer got there first, which is a revision conflict, not a 500.
    """
    message = str(exc)
    if "next one" in message:
        return GoalError("REVISION_CONFLICT", "已有更新的版本，请重新读取后再保存。", 409)
    if "already" in message:
        return GoalError("IDEMPOTENCY_CONFLICT", "同一标识已存在。", 409)
    return GoalError("INVALID_GOAL_INPUT", "目标数据不合法。", 422)


# ---------------------------------------------------------------------------
# Projections
# ---------------------------------------------------------------------------


def _strict_model_projection(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    """What the strict Slice-1A model knows about this goal, read-only.

    A product goal with zero sealed versions is normal. The UI must say "no
    capability model yet" instead of inventing evidence, so the projection names
    the gap explicitly.
    """
    count = int(
        conn.execute(
            "SELECT COUNT(*) FROM goal_versions WHERE goal_id = ?;", (goal_id,)
        ).fetchone()[0]
    )
    return {
        "goalVersionCount": count,
        "capabilityModel": "not_established" if count == 0 else "sealed_versions_present",
        "intentBinding": "not_bound",
    }


def _completion_confirmation(
    conn: sqlite3.Connection, goal_id: str, *, current_intent: sqlite3.Row | None
) -> dict[str, Any]:
    """Which intent version the user confirmed at completion, derived per read.

    Read-only: the missing confirmation of a legacy goal is reported as
    ``unknown`` instead of being invented here (`ARCHITECTURE_CONTRACT` §6: read
    paths do not write). Ordering comes from ``confirmation_no``, so the answer
    does not depend on timestamp precision.
    """
    latest = latest_completion_confirmation(conn, goal_id)
    if latest is None:
        return {
            "intentVersionId": None,
            "confirmedAt": None,
            "status": COMPLETION_CONFIRMATION_UNKNOWN,
        }
    confirmed_version_id = latest["intent_version_id"]
    is_current = current_intent is not None and current_intent["id"] == confirmed_version_id
    return {
        "intentVersionId": confirmed_version_id,
        "confirmedAt": latest["confirmed_at"],
        "status": (
            COMPLETION_CONFIRMATION_CONFIRMED
            if is_current
            else COMPLETION_CONFIRMATION_RECONFIRM_REQUIRED
        ),
    }


def _completion_confirmation_dict(row: sqlite3.Row) -> dict[str, Any]:
    """The confirmation row as the write response reports it.

    A row projection, not the derived ``completionConfirmation``: the caller
    asked to append (or re-read) *this* confirmation, so the answer names the row
    even when a newer confirmation exists.
    """
    return {
        "id": row["id"],
        "goalId": row["goal_id"],
        "confirmationNo": row["confirmation_no"],
        "intentVersionId": row["intent_version_id"],
        "confirmedAt": row["confirmed_at"],
        "createdAt": row["created_at"],
    }


def _goal_detail(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    goal = _require_goal(conn, goal_id)
    intent = current_intent_version(conn, goal_id)
    current_plan = current_plan_revision(conn, goal_id)
    return {
        "id": goal["id"],
        "createdAt": goal["created_at"],
        "intentStatus": "current" if intent is not None else "missing",
        "intent": None if intent is None else _intent_dict(intent),
        "intentVersions": [
            _intent_dict(row) for row in list_intent_versions(conn, goal_id)
        ],
        "lifecycleStatus": _lifecycle_status(conn, goal_id) or "unspecified",
        "lifecycleEvents": [
            _lifecycle_event_dict(row) for row in list_lifecycle_events(conn, goal_id)
        ],
        "completionConfirmation": _completion_confirmation(
            conn, goal_id, current_intent=intent
        ),
        "capabilities": [_capability_dict(row) for row in list_capabilities(conn, goal_id)],
        "phases": [_phase_dict(row) for row in list_phases(conn, goal_id)],
        "planRevisions": [
            _plan_revision_dict(row) for row in list_plan_revisions(conn, goal_id)
        ],
        "plan": None
        if current_plan is None
        else {
            **_plan_revision_dict(current_plan),
            "tasks": [
                _plan_task_dict(row) for row in _list_plan_tasks(conn, current_plan["id"])
            ],
        },
        "strictModel": _strict_model_projection(conn, goal_id),
    }


def _goal_summary(conn: sqlite3.Connection, goal_id: str) -> dict[str, Any]:
    goal = _require_goal(conn, goal_id)
    intent = current_intent_version(conn, goal_id)
    plan = current_plan_revision(conn, goal_id)
    return {
        "id": goal["id"],
        "createdAt": goal["created_at"],
        "intentStatus": "current" if intent is not None else "missing",
        "name": None if intent is None else intent["name"],
        "shortName": None if intent is None else intent["short_name"],
        "goalKind": None if intent is None else intent["goal_kind"],
        "deadline": None if intent is None else intent["deadline"],
        "weeklyBudgetMinutes": None if intent is None else intent["weekly_budget_minutes"],
        "intentVersionNo": None if intent is None else intent["version_no"],
        "lifecycleStatus": _lifecycle_status(conn, goal_id) or "unspecified",
        "completionConfirmation": _completion_confirmation(
            conn, goal_id, current_intent=intent
        ),
        "planRevisionNo": None if plan is None else plan["revision_no"],
    }


def _revision_with_tasks(conn: sqlite3.Connection, revision: sqlite3.Row) -> dict[str, Any]:
    return {
        **_plan_revision_dict(revision),
        "tasks": [
            _plan_task_dict(row) for row in _list_plan_tasks(conn, revision["id"])
        ],
    }


# ---------------------------------------------------------------------------
# Create-request identity
# ---------------------------------------------------------------------------


def _create_fingerprint(
    *,
    name: str,
    short_name: str | None,
    description: str,
    goal_kind: str,
    deadline: str | None,
    weekly_budget_minutes: int | None,
    completion_criteria: str | None,
) -> tuple[Any, ...]:
    """Deterministic fingerprint of a create request's *normalized* intent.

    Every value passed in is already normalized for comparison by the helpers the
    write path uses (``_text`` / ``_optional_text`` / ``_goal_kind`` /
    ``_optional_date`` / ``_optional_budget``), so a request's fingerprint is
    directly comparable with the fingerprint of the intent version 1 row it
    created. Two requests count as "the same intent" only when all seven
    normalized values are equal, position by position.

    ``description`` is the one field the write path stores verbatim
    (``_description`` only turns ``None`` into ``""``), so it is stripped here to
    keep the *comparison* whitespace-insensitive: a retry that re-sends the same
    words with different padding is a replay, not a conflict. The stored value
    itself is never rewritten — the goal keeps the words the user first sent.

    The tuple order below is written out explicitly (not ``dict`` iteration
    order) and every element is a ``str``, ``int`` or ``None``: no float
    comparison, no ordering ambiguity.
    """
    return (
        name,
        short_name,
        description.strip(),
        goal_kind,
        deadline,
        weekly_budget_minutes,
        completion_criteria,
    )


def _creating_intent_fingerprint(
    conn: sqlite3.Connection, goal_id: str
) -> tuple[Any, ...] | None:
    """Fingerprint of intent version 1 — the immutable record of the create.

    Later edits append new versions and never rewrite version 1, so a replay of
    the original create request still matches even after the user has edited the
    goal. ``None`` means this goal was not created through this path (for
    example the strict Slice-1A model owns the identity and there is no product
    intent to compare), which the caller treats as a conflict.
    """
    for row in list_intent_versions(conn, goal_id):
        # ``UNIQUE(goal_id, version_no)`` makes version 1 unique per goal.
        if row["version_no"] == 1:
            return _create_fingerprint(
                name=row["name"],
                short_name=row["short_name"],
                description=row["description"],
                goal_kind=row["goal_kind"],
                deadline=row["deadline"],
                weekly_budget_minutes=row["weekly_budget_minutes"],
                completion_criteria=row["completion_criteria"],
            )
    return None


# ---------------------------------------------------------------------------
# Goals: create / update / lifecycle
# ---------------------------------------------------------------------------


def create_goal(
    *,
    db_path: Path | str,
    name: str,
    goal_kind: str,
    short_name: str | None = None,
    description: str | None = None,
    deadline: str | None = None,
    weekly_budget_minutes: int | None = None,
    completion_criteria: str | None = None,
    goal_id: str | None = None,
) -> dict[str, Any]:
    """Create a product goal from the minimum fields only.

    No document, Objective, deadline, budget or task is required: a goal can be
    created before any material exists, and the open-learning kind never has to
    invent a deadline (plan §5.1, acceptance A13).

    ``goal_id`` is the caller's *request identifier*: the same identifier with
    the same normalized intent is a replay and returns the goal that already
    exists (identical ``id`` and ``createdAt``), while the same identifier with
    a different intent is an ``IDEMPOTENCY_CONFLICT``. Without a ``goal_id`` a
    fresh identity is generated, exactly as before.
    """
    title = _text(name, message="目标名称不能为空。")
    kind = _goal_kind(goal_kind)
    alias = _optional_text(short_name)
    criteria = _optional_text(completion_criteria)
    due = _optional_date(deadline, message="截止日期必须是本地日历日 YYYY-MM-DD。")
    budget = _optional_budget(weekly_budget_minutes)
    described = _description(description)
    fingerprint = _create_fingerprint(
        name=title,
        short_name=alias,
        description=described,
        goal_kind=kind,
        deadline=due,
        weekly_budget_minutes=budget,
        completion_criteria=criteria,
    )
    identifier = (
        _text(goal_id, message="目标标识不能为空。")
        if goal_id
        else f"goal_{uuid.uuid4().hex}"
    )
    timestamp = _now()

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if _get_goal_row(conn, identifier) is not None:
            # The identity check and the insert share one ``BEGIN IMMEDIATE``
            # transaction, so two concurrent retries cannot both insert and a
            # replay can never write a second row. No write happens on this
            # branch: it either returns the existing goal or conflicts.
            if _creating_intent_fingerprint(conn, identifier) != fingerprint:
                raise GoalError(
                    "IDEMPOTENCY_CONFLICT",
                    "同一目标标识已存在，且创建意图不同。",
                    409,
                )
            detail = _goal_detail(conn, identifier)
            conn.commit()
            return detail
        # No ``IntegrityError`` handling here on purpose: the existence check
        # above and this insert share one ``BEGIN IMMEDIATE`` transaction, so the
        # write lock has already serialized every competing create for this id
        # and a primary-key collision is unreachable (``goals`` carries only the
        # ``id`` PK; no other constraint is involved in this INSERT). If a
        # refactor moves the check out of the transaction or weakens
        # ``BEGIN IMMEDIATE`` to ``BEGIN``, the failure surfaces as an uncaught
        # ``IntegrityError``/500 —
        # ``test_concurrent_creates_with_one_intent_create_exactly_one_goal`` and
        # ``test_concurrent_creates_with_different_intents_leave_one_goal`` in
        # ``tests/test_goal_create_idempotency.py`` fail first, so the regression
        # cannot pass silently.
        insert_goal(conn, id=identifier, created_at=timestamp)
        insert_intent_version(
            conn,
            id=f"goal_intent_{uuid.uuid4().hex}",
            goal_id=identifier,
            version_no=1,
            name=title,
            short_name=alias,
            description=described,
            goal_kind=kind,
            deadline=due,
            weekly_budget_minutes=budget,
            completion_criteria=criteria,
            source="user",
            migration_version=None,
            created_at=timestamp,
        )
        insert_lifecycle_event(
            conn,
            id=f"goal_lifecycle_{uuid.uuid4().hex}",
            goal_id=identifier,
            event_kind="created",
            from_status=None,
            to_status="active",
            note=None,
            occurred_at=timestamp,
            created_at=timestamp,
        )
        detail = _goal_detail(conn, identifier)
        conn.commit()
    return detail


def update_goal(
    goal_id: str,
    *,
    db_path: Path | str,
    name: Any = UNSET,
    short_name: Any = UNSET,
    description: Any = UNSET,
    goal_kind: Any = UNSET,
    deadline: Any = UNSET,
    weekly_budget_minutes: Any = UNSET,
    completion_criteria: Any = UNSET,
    expected_version_no: int | None = None,
) -> dict[str, Any]:
    """Edit intent fields; a real change appends the next intent version.

    The goal identity (``goals.id``) never changes, and an intent version is
    never rewritten: history keeps what the user asked for at the time.
    """
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        current = _require_current_intent(conn, goal_id)
        if expected_version_no is not None and current["version_no"] != expected_version_no:
            raise GoalError(
                "REVISION_CONFLICT", "目标意图已更新，请重新读取后再修改。", 409
            )
        next_values = {
            "name": current["name"]
            if name is UNSET
            else _text(name, message="目标名称不能为空。"),
            "short_name": current["short_name"]
            if short_name is UNSET
            else _optional_text(short_name),
            "description": current["description"]
            if description is UNSET
            else _description(description),
            "goal_kind": current["goal_kind"] if goal_kind is UNSET else _goal_kind(goal_kind),
            "deadline": current["deadline"]
            if deadline is UNSET
            else _optional_date(deadline, message="截止日期必须是本地日历日 YYYY-MM-DD。"),
            "weekly_budget_minutes": current["weekly_budget_minutes"]
            if weekly_budget_minutes is UNSET
            else _optional_budget(weekly_budget_minutes),
            "completion_criteria": current["completion_criteria"]
            if completion_criteria is UNSET
            else _optional_text(completion_criteria),
        }
        if all(next_values[key] == current[key] for key in next_values):
            detail = _goal_detail(conn, goal_id)
            conn.commit()
            return {"status": UNCHANGED, "goal": detail}

        try:
            insert_intent_version(
                conn,
                id=f"goal_intent_{uuid.uuid4().hex}",
                goal_id=goal_id,
                version_no=next_intent_version_no(conn, goal_id),
                name=next_values["name"],
                short_name=next_values["short_name"],
                description=next_values["description"],
                goal_kind=next_values["goal_kind"],
                deadline=next_values["deadline"],
                weekly_budget_minutes=next_values["weekly_budget_minutes"],
                completion_criteria=next_values["completion_criteria"],
                source="user",
                migration_version=None,
                created_at=_now(),
            )
        except sqlite3.IntegrityError as exc:
            raise _translate_integrity_error(exc) from exc
        detail = _goal_detail(conn, goal_id)
        conn.commit()
    return {"status": APPLIED, "goal": detail}


def _record_completion_confirmation(
    conn: sqlite3.Connection, goal_id: str, *, timestamp: str
) -> None:
    """Append the confirmation of the version that is current right now.

    Must be called from the only completion path, inside its transaction, so the
    assertion and the ``completed`` event are one write. A strict-model-only goal
    can have no intent version at all; there is then nothing to bind the
    completion to, so no row is written and the derived state stays ``unknown``
    instead of pointing at a version that does not exist.
    """
    intent = current_intent_version(conn, goal_id)
    if intent is None:
        return
    insert_completion_confirmation(
        conn,
        id=f"goal_confirmation_{uuid.uuid4().hex}",
        goal_id=goal_id,
        confirmation_no=next_confirmation_no(conn, goal_id),
        intent_version_id=intent["id"],
        confirmed_at=timestamp,
        created_at=timestamp,
    )


def change_lifecycle(
    goal_id: str,
    *,
    db_path: Path | str,
    target_status: str,
    note: str | None = None,
    expected_status: str | None = None,
) -> dict[str, Any]:
    """Append a lifecycle event (active / paused / completed / archived).

    Nothing is deleted and nothing cascades: activities, notes and plans keep
    their rows. Repeating the current target is a no-op, so a retried request
    cannot append a duplicate event.
    """
    target = _member(
        target_status,
        LIFECYCLE_STATUSES,
        code="INVALID_LIFECYCLE_TRANSITION",
        message="目标状态必须是进行、暂停、完成或归档。",
    )
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        current_status = _lifecycle_status(conn, goal_id)
        if expected_status is not None and expected_status != (current_status or "unspecified"):
            raise GoalError("REVISION_CONFLICT", "目标状态已变化，请重新读取。", 409)
        if current_status is None:
            # A strict-model-only goal gets its explicit origin event on first use.
            insert_lifecycle_event(
                conn,
                id=f"goal_lifecycle_{uuid.uuid4().hex}",
                goal_id=goal_id,
                event_kind="created",
                from_status=None,
                to_status="active",
                note=None,
                occurred_at=timestamp,
                created_at=timestamp,
            )
            current_status = "active"
        if current_status == target:
            detail = _goal_detail(conn, goal_id)
            conn.commit()
            return {"status": UNCHANGED, "goal": detail}

        if target not in ALLOWED_LIFECYCLE_TRANSITIONS[current_status]:
            raise GoalError(
                "INVALID_LIFECYCLE_TRANSITION",
                f"目标不能从 {current_status} 变更为 {target}。",
                422,
            )
        try:
            insert_lifecycle_event(
                conn,
                id=f"goal_lifecycle_{uuid.uuid4().hex}",
                goal_id=goal_id,
                event_kind=_EVENT_FOR_STATUS[target],
                from_status=current_status,
                to_status=target,
                note=_optional_text(note),
                occurred_at=timestamp,
                created_at=timestamp,
            )
            if target == "completed":
                # Same transaction, same decision point: the goal is completed
                # *and* the version it was completed against is recorded once.
                _record_completion_confirmation(conn, goal_id, timestamp=timestamp)
        except sqlite3.IntegrityError as exc:
            raise _translate_integrity_error(exc) from exc
        detail = _goal_detail(conn, goal_id)
        conn.commit()
    return {"status": APPLIED, "goal": detail}


def _is_duplicate_version_confirmation(exc: sqlite3.IntegrityError) -> bool:
    """True only for ``UNIQUE(goal_id, intent_version_id)``.

    The other guards are not idempotency signals: the next-number trigger
    (``UNIQUE(goal_id, confirmation_no)``), the composite foreign key, ``CHECK``
    and the primary key all mean "concurrent writer, bad parameter or bad data",
    so they stay failures instead of being reported as "already confirmed".
    """
    message = str(exc)
    return (
        "UNIQUE constraint failed" in message
        and "goal_completion_confirmations.intent_version_id" in message
    )


def confirm_completion(
    goal_id: str,
    *,
    db_path: Path | str,
    expected_intent_version_no: object,
    expected_confirmation_no: object = None,
) -> dict[str, Any]:
    """Append the assertion "this intent version is my completion criteria" (ADR 2026-11-08).

    The second (and only other) write point of
    ``goal_completion_confirmations``: ``change_lifecycle`` writes the first
    confirmation when the status really becomes ``completed``; this endpoint
    appends a confirmation the user asked for explicitly, so
    ``reconfirm_required`` is not a dead end. It writes no lifecycle event and
    never changes ``lifecycleStatus``.

    Decisions, in this exact order and inside one ``BEGIN IMMEDIATE`` transaction
    (ADR §4): existence (404) → ``completed`` (422) → has exactly this requested
    version already been confirmed? (200 ``already_confirmed``, and then the
    version/number preconditions are deliberately *not* checked, so a retried
    request whose ``expectedConfirmationNo`` has already advanced stays a legal
    replay) → requested version == current version (409) → ``expectedConfirmationNo``
    == ``MAX(confirmation_no)`` (409) → append ``MAX + 1``.

    A historical goal with zero confirmations (pre-0013, or simply never
    confirmed) may be confirmed here for the first time: ``confirmation_no = 1``,
    ``confirmed_at`` = now. That is a new assertion made now, not a backfilled
    one, and the old completion timestamp is left where it is.
    """
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # ADR §4 step 1 wins over parameter shape: a goal that does not exist is a
        # 404 even when the request body is also malformed, so the caller cannot
        # use 422-vs-404 to probe which goal ids exist.
        _require_goal(conn, goal_id)
        version_no = _expected_intent_version_no(expected_intent_version_no)
        expected_no = _expected_confirmation_no(expected_confirmation_no)
        if _lifecycle_status(conn, goal_id) != "completed":
            raise GoalError(
                "INVALID_LIFECYCLE_TRANSITION",
                "只有已完成的目标可以确认完成条件。",
                422,
            )
        current = current_intent_version(conn, goal_id)
        requested = next(
            (
                row
                for row in list_intent_versions(conn, goal_id)
                if row["version_no"] == version_no
            ),
            None,
        )
        # Identity first: a replay must not be mistaken for a conflict, even when
        # it still carries the confirmation number the first call consumed.
        confirmed_before = (
            None
            if requested is None
            else find_completion_confirmation(conn, goal_id, requested["id"])
        )
        if confirmed_before is not None:
            detail = _goal_detail(conn, goal_id)
            conn.commit()
            return {
                "status": COMPLETION_CONFIRMATION_ALREADY_CONFIRMED,
                "confirmation": _completion_confirmation_dict(confirmed_before),
                "goal": detail,
            }
        if current is None:
            # A strict-model-only goal has no completion criteria to confirm and
            # none is invented to make the request succeed.
            raise GoalError(
                "INVALID_LIFECYCLE_TRANSITION",
                "该目标没有完成条件版本，无法确认完成条件。",
                422,
            )
        if current["version_no"] != version_no:
            raise GoalError(
                "REVISION_CONFLICT", "完成条件已更新，请重新读取后再确认。", 409
            )
        if expected_no is not None:
            latest = latest_completion_confirmation(conn, goal_id)
            current_no = 0 if latest is None else latest["confirmation_no"]
            if current_no != expected_no:
                raise GoalError(
                    "REVISION_CONFLICT", "确认记录已更新，请重新读取后再确认。", 409
                )
        try:
            insert_completion_confirmation(
                conn,
                id=f"goal_confirmation_{uuid.uuid4().hex}",
                goal_id=goal_id,
                confirmation_no=next_confirmation_no(conn, goal_id),
                intent_version_id=current["id"],
                confirmed_at=timestamp,
                created_at=timestamp,
            )
        except sqlite3.IntegrityError as exc:
            # Whitelist, not a blanket catch: only "this version is already
            # confirmed" may answer ``already_confirmed``, and only after the row
            # is read back inside this same transaction while the goal still
            # qualifies. Lock waits surface as ``OperationalError`` and are never
            # reinterpreted here.
            raced = (
                find_completion_confirmation(conn, goal_id, current["id"])
                if _is_duplicate_version_confirmation(exc)
                else None
            )
            if raced is None or _lifecycle_status(conn, goal_id) != "completed":
                logger.exception(
                    "completion confirmation insert failed for goal %s", goal_id
                )
                raise
            detail = _goal_detail(conn, goal_id)
            conn.commit()
            return {
                "status": COMPLETION_CONFIRMATION_ALREADY_CONFIRMED,
                "confirmation": _completion_confirmation_dict(raced),
                "goal": detail,
            }
        written = find_completion_confirmation(conn, goal_id, current["id"])
        detail = _goal_detail(conn, goal_id)
        conn.commit()
    return {
        "status": APPLIED,
        "confirmation": _completion_confirmation_dict(written),
        "goal": detail,
    }


# ---------------------------------------------------------------------------
# Capabilities and phases (organisers, never Objective claims)
# ---------------------------------------------------------------------------


def create_capability(
    goal_id: str,
    *,
    db_path: Path | str,
    name: str,
    description: str | None = None,
    sort_order: int | None = 0,
) -> dict[str, Any]:
    """Add one user-visible capability dimension; it starts with no Objective."""
    title = _text(name, message="能力维度名称不能为空。")
    timestamp = _now()
    identifier = f"goal_capability_{uuid.uuid4().hex}"
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        require_writable(conn, goal_id)
        try:
            insert_capability(
                conn,
                id=identifier,
                goal_id=goal_id,
                name=title,
                description=_description(description),
                sort_order=_sort_order(sort_order),
                created_at=timestamp,
                updated_at=timestamp,
            )
        except sqlite3.IntegrityError as exc:
            raise GoalError("IDEMPOTENCY_CONFLICT", "该目标已有同名能力维度。", 409) from exc
        row = get_capability(conn, identifier)
        conn.commit()
    return _capability_dict(row)


def create_phase(
    goal_id: str,
    *,
    db_path: Path | str,
    name: str,
    description: str | None = None,
    status: str = "planned",
    sort_order: int | None = 0,
    start_on: str | None = None,
    end_on: str | None = None,
) -> dict[str, Any]:
    """Add a phase; phases group tasks and never become separate goals."""
    title = _text(name, message="阶段名称不能为空。")
    lifecycle = _member(
        status, PHASE_STATUSES, code="INVALID_PHASE_STATUS", message="不支持的阶段状态。"
    )
    starts = _optional_date(start_on, message="阶段开始日期必须是 YYYY-MM-DD。")
    ends = _optional_date(end_on, message="阶段结束日期必须是 YYYY-MM-DD。")
    if starts and ends and starts > ends:
        raise GoalError("INVALID_PHASE_STATUS", "阶段开始日期不能晚于结束日期。")
    timestamp = _now()
    identifier = f"goal_phase_{uuid.uuid4().hex}"
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        require_writable(conn, goal_id)
        try:
            insert_phase(
                conn,
                id=identifier,
                goal_id=goal_id,
                name=title,
                description=_description(description),
                status=lifecycle,
                sort_order=_sort_order(sort_order),
                start_on=starts,
                end_on=ends,
                created_at=timestamp,
                updated_at=timestamp,
            )
        except sqlite3.IntegrityError as exc:
            raise GoalError("IDEMPOTENCY_CONFLICT", "该目标已有同名阶段。", 409) from exc
        row = get_phase(conn, identifier)
        conn.commit()
    return _phase_dict(row)


# ---------------------------------------------------------------------------
# Plans: proposal, acceptance, task execution
# ---------------------------------------------------------------------------


def _normalize_task_input(task: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(task, Mapping):
        raise GoalError("INVALID_PLAN_TASK", "计划任务必须是对象。")
    return {
        "title": _text(task.get("title"), message="任务标题不能为空。"),
        "description": _description(task.get("description")),
        "phase_id": _optional_text(task.get("phaseId")),
        "capability_id": _optional_text(task.get("capabilityId")),
        "due_on": _optional_date(task.get("dueOn"), message="任务日期必须是 YYYY-MM-DD。"),
        "estimated_minutes": _optional_estimate(task.get("estimatedMinutes")),
        "sort_order": _sort_order(task.get("sortOrder")) if task.get("sortOrder") is not None else index,
    }


def _require_same_goal_reference(
    conn: sqlite3.Connection,
    *,
    goal_id: str,
    phase_id: str | None,
    capability_id: str | None,
) -> None:
    if phase_id is not None:
        phase = get_phase(conn, phase_id)
        if phase is None or phase["goal_id"] != goal_id:
            raise GoalError("RESOURCE_NOT_FOUND", "阶段不存在或不属于该目标。", 404)
    if capability_id is not None:
        capability = get_capability(conn, capability_id)
        if capability is None or capability["goal_id"] != goal_id:
            raise GoalError("RESOURCE_NOT_FOUND", "能力维度不存在或不属于该目标。", 404)


def propose_plan(
    goal_id: str,
    *,
    db_path: Path | str,
    title: str,
    summary: str | None = None,
    tasks: Iterable[Mapping[str, Any]] = (),
    proposal_revision_id: str | None = None,
) -> dict[str, Any]:
    """Persist a plan *proposal*. It changes nothing until it is accepted."""
    heading = _text(title, message="计划标题不能为空。")
    normalized = [_normalize_task_input(task, index) for index, task in enumerate(tasks)]
    timestamp = _now()
    identifier = proposal_revision_id or f"plan_revision_{uuid.uuid4().hex}"

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        require_writable(conn, goal_id)
        if get_plan_revision(conn, identifier) is not None:
            raise GoalError("IDEMPOTENCY_CONFLICT", "计划建议标识已存在。", 409)
        for task in normalized:
            _require_same_goal_reference(
                conn,
                goal_id=goal_id,
                phase_id=task["phase_id"],
                capability_id=task["capability_id"],
            )
        insert_plan_revision(
            conn,
            id=identifier,
            goal_id=goal_id,
            revision_no=None,
            proposal_revision_id=None,
            title=heading,
            summary=_description(summary),
            created_at=timestamp,
            accepted_at=None,
        )
        for task in normalized:
            insert_plan_task(
                conn,
                id=f"plan_task_{uuid.uuid4().hex}",
                plan_revision_id=identifier,
                goal_id=goal_id,
                phase_id=task["phase_id"],
                capability_id=task["capability_id"],
                title=task["title"],
                description=task["description"],
                status="todo",
                sort_order=task["sort_order"],
                due_on=task["due_on"],
                estimated_minutes=task["estimated_minutes"],
                completed_at=None,
                created_at=timestamp,
                updated_at=timestamp,
            )
        proposal = _revision_with_tasks(conn, _require_plan_revision(conn, identifier))
        detail = _goal_detail(conn, goal_id)
        conn.commit()
    return {"status": APPLIED, "proposal": proposal, "goal": detail}


def accept_plan(
    goal_id: str,
    *,
    db_path: Path | str,
    proposal_revision_id: str,
) -> dict[str, Any]:
    """Accept a proposal by inserting a **new** revision that copies its tasks.

    Earlier accepted revisions are untouched (their task statuses are history),
    so the previous plan stays readable after an adjustment. Accepting the same
    proposal twice returns the revision it already became.
    """
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_goal(conn, goal_id)
        require_writable(conn, goal_id)
        proposal = _require_plan_revision(conn, proposal_revision_id)
        if proposal["goal_id"] != goal_id:
            raise GoalError("RESOURCE_NOT_FOUND", "计划建议不属于该目标。", 404)
        if proposal["revision_no"] is not None:
            raise GoalError("INVALID_PLAN_TRANSITION", "只有计划建议可以采纳。", 422)
        adopted = find_adopted_revision(conn, proposal_revision_id)
        if adopted is not None:
            detail = _goal_detail(conn, goal_id)
            conn.commit()
            return {
                "status": ALREADY_APPLIED,
                "revision": _revision_with_tasks(conn, adopted),
                "goal": detail,
            }

        revision_id = f"plan_revision_{uuid.uuid4().hex}"
        try:
            insert_plan_revision(
                conn,
                id=revision_id,
                goal_id=goal_id,
                revision_no=next_plan_revision_no(conn, goal_id),
                proposal_revision_id=proposal_revision_id,
                title=proposal["title"],
                summary=proposal["summary"],
                created_at=timestamp,
                accepted_at=timestamp,
            )
            for task in _list_plan_tasks(conn, proposal_revision_id):
                insert_plan_task(
                    conn,
                    id=f"plan_task_{uuid.uuid4().hex}",
                    plan_revision_id=revision_id,
                    goal_id=goal_id,
                    phase_id=task["phase_id"],
                    capability_id=task["capability_id"],
                    title=task["title"],
                    description=task["description"],
                    status="todo",
                    sort_order=task["sort_order"],
                    due_on=task["due_on"],
                    estimated_minutes=task["estimated_minutes"],
                    completed_at=None,
                    created_at=timestamp,
                    updated_at=timestamp,
                )
        except sqlite3.IntegrityError as exc:
            raise _translate_integrity_error(exc) from exc
        revision = _revision_with_tasks(conn, _require_plan_revision(conn, revision_id))
        detail = _goal_detail(conn, goal_id)
        conn.commit()
    return {"status": APPLIED, "revision": revision, "goal": detail}


def update_plan_task(
    goal_id: str,
    task_id: str,
    *,
    db_path: Path | str,
    status: Any = UNSET,
    title: Any = UNSET,
    description: Any = UNSET,
    due_on: Any = UNSET,
    estimated_minutes: Any = UNSET,
    expected_status: str | None = None,
) -> dict[str, Any]:
    """Edit a task of the *accepted* plan, or move its status.

    A ``done`` task changes nothing else: the goal keeps its lifecycle, the
    capability stays unresolved and no observation/evidence row is written. Task
    completion is not goal completion (plan §5.1, §5.2, acceptance A14).
    """
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        task = _require_plan_task(conn, task_id, goal_id)
        revision = _require_plan_revision(conn, task["plan_revision_id"])
        if revision["revision_no"] is None:
            raise GoalError("INVALID_PLAN_TRANSITION", "计划建议中的任务需要先采纳计划。", 422)
        require_writable(conn, goal_id)

        if any(
            value is not UNSET
            for value in (title, description, due_on, estimated_minutes)
        ):
            updated_title = (
                task["title"] if title is UNSET else _text(title, message="任务标题不能为空。")
            )
            update_plan_task_details(
                conn,
                task_id=task_id,
                title=updated_title,
                description=task["description"] if description is UNSET else _description(description),
                due_on=task["due_on"]
                if due_on is UNSET
                else _optional_date(due_on, message="任务日期必须是 YYYY-MM-DD。"),
                estimated_minutes=task["estimated_minutes"]
                if estimated_minutes is UNSET
                else _optional_estimate(estimated_minutes),
                updated_at=timestamp,
            )
            task = _require_plan_task(conn, task_id)

        result: dict[str, Any] = {"task": _plan_task_dict(task)}
        if status is not UNSET:
            target = _member(
                status,
                TASK_STATUSES,
                code="INVALID_PLAN_TRANSITION",
                message="不支持的任务状态。",
            )
            current = task["status"]
            if expected_status is not None and expected_status != current:
                raise GoalError("REVISION_CONFLICT", "任务状态已变化，请重新读取。", 409)
            if target == current:
                result["status"] = UNCHANGED
            else:
                if target not in ALLOWED_TASK_TRANSITIONS[current]:
                    raise GoalError(
                        "INVALID_PLAN_TRANSITION",
                        f"任务不能从 {current} 变更为 {target}。",
                        422,
                    )
                updated = update_plan_task_status(
                    conn,
                    task_id=task_id,
                    status=target,
                    completed_at=timestamp if target == "done" else None,
                    updated_at=timestamp,
                    expected_status=current,
                )
                if updated != 1:
                    raise GoalError("REVISION_CONFLICT", "任务状态已变化，请重新读取。", 409)
                result = {"task": _plan_task_dict(_require_plan_task(conn, task_id)), "status": APPLIED}
        result.setdefault("status", UNCHANGED)
        status_now = _lifecycle_status(conn, task["goal_id"])
        # Explicit, machine-checkable statement of the invariant: finishing a
        # task is not finishing the goal and produces no capability claim.
        result["goal"] = {
            "id": task["goal_id"],
            "lifecycleStatus": status_now or "unspecified",
            "statusChanged": False,
            "capabilityConcluded": False,
        }
        conn.commit()
    return result


# ---------------------------------------------------------------------------
# Reads (read-only connections; never create, migrate or write the database)
# ---------------------------------------------------------------------------


def get_goal(goal_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        return _goal_detail(conn, goal_id)


def list_goals(
    *, db_path: Path | str, lifecycle_status: str | None = None
) -> dict[str, Any]:
    """Every goal gets equal weight, including ones with no material or plan."""
    wanted = None
    if lifecycle_status is not None:
        wanted = _member(
            lifecycle_status,
            LIFECYCLE_STATUSES,
            code="INVALID_GOAL_INPUT",
            message="目标状态必须是进行、暂停、完成或归档。",
        )
    with closing(get_readonly_connection(db_path)) as conn:
        goals = [_goal_summary(conn, row["id"]) for row in list_goal_rows(conn)]
    if wanted is not None:
        goals = [goal for goal in goals if goal["lifecycleStatus"] == wanted]
    return {"goals": goals, "total": len(goals)}


def get_plan_task(task_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        return _plan_task_dict(_require_plan_task(conn, task_id))


def list_plan_tasks(revision_id: str, *, db_path: Path | str) -> dict[str, Any]:
    with closing(get_readonly_connection(db_path)) as conn:
        revision = _require_plan_revision(conn, revision_id)
        return {
            "planRevisionId": revision["id"],
            "goalId": revision["goal_id"],
            "revisionNo": revision["revision_no"],
            "tasks": [
                _plan_task_dict(row) for row in _list_plan_tasks(conn, revision_id)
            ],
        }
