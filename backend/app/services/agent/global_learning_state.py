"""Bounded, read-only learning-state projection for the global coach scope.

Extracted from ``learning_state_projection`` so that module keeps its G11 file-size
budget. It **projects** facts owned by existing readers and never decides any of
them, never writes a row, and reuses the same budgets/bounding helpers as the
scoped snapshot.

When no goal, material or study thread is selected (Today's global navigation),
the coach still sees the learner's existing record: active goals and deadlines,
recent study threads (titles, next actions, source units), recent review answers
and schedules, recent notes and current weaknesses. Every list is bounded by a
stated budget and reports its own omission count. The scope is stated in
``observed.scope``; a thread's open question is explicitly ``not_provided``
because global scope is not a binding to any thread.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from app.models.hint_state import hint_state_flag
from app.services import (
    goal_intent_service,
    note_service,
    review_session_service,
)
from app.services.agent.learning_state_projection import (
    MAX_SNAPSHOT_GOAL_CHARS,
    MAX_SNAPSHOT_ITEMS,
    MAX_SNAPSHOT_JUDGMENT_CHARS,
    MAX_SNAPSHOT_NOTES_CHARS,
    MAX_SNAPSHOT_REVIEW_CHARS,
    MAX_SNAPSHOT_WEAKNESS_CHARS,
    NOT_PROVIDED,
    SNAPSHOT_READ_WINDOW,
    WEAKNESS_SOURCE,
    bounded_mapping,
    bounded_records,
    external_practice_group,
    recent_document_attempts,
    thread_due,
    weakness_summary,
)
from app.services.hint_state_projection import review_hint_state
from app.storage import get_readonly_connection, repositories as storage_repositories

GLOBAL_SCOPE_SOURCE = (
    "app.services.agent.global_learning_state.resolve_global_learning_state"
)
GLOBAL_THREADS_SOURCE = "study_thread_service.list_threads"
GLOBAL_GOALS_SOURCE = "goal_intent_service.list_goals"
GLOBAL_ANSWERS_SOURCE = "review_session_service.list_sessions/get_session"


def _global_hint_state(view: Mapping[str, object] | None) -> dict[str, object] | None:
    if not isinstance(view, Mapping):
        return None
    scope = view.get("scope")
    kind = scope.get("kind") if isinstance(scope, Mapping) else None
    return {
        "state": view.get("state"),
        "label": view.get("label"),
        "source": view.get("source"),
        "scope": {"kind": kind},
    }


def _note_summary(row: Mapping[str, object]) -> str:
    body = str(row.get("bodyMarkdown") or "")
    return next(
        (line.strip(" #\\t") for line in body.splitlines() if line.strip()), ""
    )[:180]


def _revoked_refs(
    db_path: Path | str, revoked_refs: frozenset[str] | None
) -> frozenset[str]:
    if revoked_refs is not None:
        return revoked_refs
    from app.services.agent import memory_control

    return memory_control.read_global_revoked_refs(db_path=db_path)


def resolve_global_learning_state(
    *,
    db_path: Path | str,
    as_of: str,
    revoked_refs: frozenset[str] | None = None,
) -> dict[str, object]:
    """Bounded read-only facts for the global coach scope (no binding).

    Today's global navigation has no selected goal, material or study thread. It
    still carries the learner's existing record: active goals and their deadlines,
    recent study threads (titles, next actions, source units), recent review
    answers and schedules, recent notes and current weaknesses. Each list is
    bounded by the same stated budgets as the scoped snapshot and reports its own
    omission count, so a truncated projection is never read as complete.

    The scope is stated inside the snapshot (``observed.scope``) and a thread's
    open question is explicitly ``not_provided``: global scope is not a binding
    to any thread, and a coach must not read the thread list as one.
    """

    from app.services import document_query_service, study_thread_service

    now = as_of
    revoked = _revoked_refs(db_path, revoked_refs)
    goal_rows = goal_intent_service.list_goals(db_path=db_path).get("goals", [])
    goals: list[dict[str, object]] = []
    for row in goal_rows:
        if not isinstance(row, Mapping) or row.get("lifecycleStatus") == "archived":
            continue
        goals.append(
            {
                "id": row.get("id"),
                "name": row.get("name"),
                "shortName": row.get("shortName"),
                "goalKind": row.get("goalKind"),
                "deadline": row.get("deadline"),
                "weeklyBudgetMinutes": row.get("weeklyBudgetMinutes"),
                "lifecycleStatus": row.get("lifecycleStatus"),
                "intentVersionNo": row.get("intentVersionNo"),
                "source": GLOBAL_GOALS_SOURCE,
                "timestamp": row.get("createdAt") or now,
            }
        )
    user_reported_facts: dict[str, object] = {
        "source": GLOBAL_GOALS_SOURCE,
        "timestamp": now,
        "goals": bounded_records(
            goals,
            MAX_SNAPSHOT_GOAL_CHARS - 300,
            "学习目标",
            max_items=MAX_SNAPSHOT_ITEMS,
        ),
    }
    system_judged_facts: dict[str, object] = {
        "source": "goal_progress_service.read_goal_progress (requires selected goal)",
        "timestamp": now,
        "evidenceConclusion": {
            "state": NOT_PROVIDED,
            "reason": "requires_selected_goal",
        },
    }

    thread_page = study_thread_service.list_threads(
        db_path=db_path, limit=SNAPSHOT_READ_WINDOW
    )
    raw_threads = (
        thread_page.get("threads") if isinstance(thread_page, Mapping) else None
    )
    raw_thread_rows = raw_threads if isinstance(raw_threads, list) else []
    # Revocation filters the owner's rows once, before every copy of a thread
    # (threads, reviewPressure and any later projection) is built from them.
    thread_rows = [
        row
        for row in raw_thread_rows
        if not (
            isinstance(row, Mapping)
            and f"study_threads:{row.get('id')}" in revoked
        )
    ]
    threads: list[dict[str, object]] = []
    for row in thread_rows:
        if not isinstance(row, Mapping):
            continue
        source_ref = row.get("sourceRef")
        ref = source_ref if isinstance(source_ref, Mapping) else {}
        problem = str(row.get("problemStatement") or "")
        due_count = row.get("dueReviewCount")
        threads.append(
            {
                "id": row.get("id"),
                "title": row.get("title"),
                "problemStatement": problem[:200],
                "problemStatementTruncated": len(problem) > 200,
                "checkpointSummary": row.get("checkpointSummary"),
                "nextAction": row.get("nextAction"),
                "documentId": ref.get("documentId"),
                "learningUnitId": ref.get("learningUnitId"),
                "dueReviewCount": (
                    due_count
                    if isinstance(due_count, int) and not isinstance(due_count, bool)
                    else None
                ),
                "nextDueAt": row.get("nextDueAt"),
                "updatedAt": row.get("updatedAt"),
                "source": GLOBAL_THREADS_SOURCE,
                "timestamp": row.get("updatedAt") or row.get("createdAt") or now,
            }
        )
    threads_full = len(raw_thread_rows) >= SNAPSHOT_READ_WINDOW or bool(
        thread_page.get("nextCursor") if isinstance(thread_page, Mapping) else False
    )
    thread_due_rows: list[dict[str, object]] = []
    for row in thread_rows:
        if not isinstance(row, Mapping):
            continue
        due_count = row.get("dueReviewCount")
        if isinstance(due_count, bool) or not isinstance(due_count, int):
            continue
        thread_due_rows.append(
            {
                "threadId": row.get("id"),
                "title": row.get("title"),
                "dueReviewCount": due_count,
                "nextDueAt": row.get("nextDueAt"),
                "source": GLOBAL_THREADS_SOURCE,
                "timestamp": row.get("updatedAt") or row.get("createdAt") or now,
            }
        )

    sessions = review_session_service.list_sessions(
        db_path=db_path, limit=SNAPSHOT_READ_WINDOW
    )
    responses: list[dict[str, object]] = []
    for session in sessions:
        detail = review_session_service.get_session(
            str(session["id"]), db_path=db_path
        )
        scope = session.get("scope")
        scope_map = dict(scope) if isinstance(scope, Mapping) else {}
        records = detail.get("records")
        rows = records.get("responses") if isinstance(records, Mapping) else None
        if not isinstance(rows, list):
            continue
        for response in rows:
            if not isinstance(response, Mapping):
                continue
            responses.append(
                {
                    "sessionId": session.get("id"),
                    "scopeKind": session.get("scopeKind"),
                    "scope": scope_map,
                    "responseId": response.get("id"),
                    "selfAssessment": response.get("selfAssessment"),
                    "hintUsed": response.get("hintUsed"),
                    "hintState": _global_hint_state(
                        review_hint_state(
                            response,
                            session_id=str(session.get("id") or ""),
                            prompt_id=response.get("promptId"),
                            response_id=response.get("id"),
                        )
                    ),
                    "occurredAt": response.get("occurredAt"),
                    "source": GLOBAL_ANSWERS_SOURCE,
                    "timestamp": response.get("occurredAt") or now,
                }
            )
    responses.sort(
        key=lambda row: (
            str(row.get("occurredAt") or ""),
            str(row.get("responseId") or ""),
        ),
        reverse=True,
    )
    latest_assessment = next(
        (
            row
            for row in responses
            if row.get("selfAssessment") in {"understood", "partial", "unsure"}
        ),
        None,
    )
    latest_answer = responses[0] if responses else None
    raw_schedules = review_session_service.list_schedules(
        db_path=db_path, limit=SNAPSHOT_READ_WINDOW
    )
    schedules_full = len(raw_schedules) >= SNAPSHOT_READ_WINDOW
    next_schedule = next(
        (
            row
            for row in raw_schedules
            if row.get("state") == "scheduled" and isinstance(row.get("dueAt"), str)
        ),
        None,
    )
    next_scheduled: object
    if next_schedule is not None:
        next_scheduled = {
            "value": next_schedule["dueAt"],
            "timestamp": (
                next_schedule.get("updatedAt") or next_schedule.get("createdAt")
            ),
            "source": "review_session_service.list_schedules",
        }
    elif schedules_full:
        next_scheduled = {"state": NOT_PROVIDED, "reason": "schedule_window_full"}
    else:
        next_scheduled = None
    review = {
        "source": "review_session_service.list_schedules/get_session",
        "timestamp": now,
        "due": thread_due(None, now=now),
        "windowFull": bool(
            len(sessions) >= SNAPSHOT_READ_WINDOW or schedules_full or threads_full
        ),
        "lastSelfAssessment": None
        if latest_assessment is None
        else {
            "value": latest_assessment["selfAssessment"],
            "timestamp": latest_assessment.get("occurredAt"),
            "source": GLOBAL_ANSWERS_SOURCE,
        },
        "lastAnswerHintUsed": None
        if latest_answer is None
        else {
            "value": hint_state_flag(latest_answer.get("hintState")),
            "timestamp": latest_answer.get("occurredAt"),
            "source": GLOBAL_ANSWERS_SOURCE,
        },
        "lastAnswerHintState": _global_hint_state(
            None if latest_answer is None else latest_answer.get("hintState")
        ),
        "nextScheduledAt": next_scheduled,
        "recentResponses": bounded_records(
            responses, 600, "近期作答", max_items=3
        ),
        "schedules": bounded_records(
            [
                {
                    **row,
                    "source": "review_session_service.list_schedules",
                    "timestamp": row.get("updatedAt") or row.get("createdAt"),
                }
                for row in raw_schedules
                if isinstance(row, Mapping)
            ],
            150,
            "复习排期",
            max_items=2,
        ),
    }

    notes_result = note_service.list_notes(db_path=db_path, limit=SNAPSHOT_READ_WINDOW)
    note_items = notes_result.get("items") or []
    notes = [
        {
            "title": row["title"],
            "summary": _note_summary(row),
            "noteId": str(row["id"]),
            "association": "recent",
            "source": "note_service.list_notes",
            "timestamp": row.get("updatedAt"),
        }
        for row in note_items
        if isinstance(row, Mapping)
        and f"notes:{row['id']}" not in revoked
    ]
    notes.sort(
        key=lambda row: (str(row.get("timestamp") or ""), str(row["title"])),
        reverse=True,
    )

    documents = document_query_service.list_documents(db_path=db_path)
    docs_window = documents[:SNAPSHOT_READ_WINDOW]
    weakness_window_full = len(documents) > len(docs_window)
    weakness_rows: list[Mapping[str, object]] = []
    weakness_items: list[dict[str, object]] = []
    with closing(get_readonly_connection(db_path)) as conn:
        for document in docs_window:
            document_id = str(document.get("documentId") or "")
            if not document_id:
                continue
            rows = storage_repositories.list_current_weakness_items(conn, document_id)
            if len(rows) >= SNAPSHOT_READ_WINDOW:
                weakness_window_full = True
            allowed = [
                row
                for row in rows
                if f"weakness_items:{row['id']}" not in revoked
            ]
            weakness_rows.extend(allowed[:SNAPSHOT_READ_WINDOW])
        weakness_rows.sort(
            key=lambda row: (str(row["created_at"] or ""), str(row["id"] or "")),
            reverse=True,
        )
        for row in weakness_rows[:SNAPSHOT_READ_WINDOW]:
            weakness_items.append(
                {
                    "summary": weakness_summary(conn, row),
                    "sourceRef": f"weakness_items:{row['id']}",
                    "documentId": row["document_id"],
                    "learningUnitId": row["learning_unit_id"],
                    "source": WEAKNESS_SOURCE,
                    "timestamp": row["created_at"],
                }
            )

    observed: dict[str, object] = {
        "source": GLOBAL_SCOPE_SOURCE,
        "timestamp": now,
        "scope": {
            "kind": "global",
            "binding": "none",
            "label": "全局学习导航",
        },
        "threads": {
            "source": GLOBAL_THREADS_SOURCE,
            "timestamp": now,
            "windowFull": threads_full,
            **bounded_records(
                threads,
                MAX_SNAPSHOT_NOTES_CHARS - 350,
                "学习线程",
                max_items=MAX_SNAPSHOT_ITEMS,
            ),
        },
        "review": bounded_mapping(
            review, MAX_SNAPSHOT_REVIEW_CHARS + 400, "复习事实"
        ),
        "activeChallenge": {
            "state": NOT_PROVIDED,
            "reason": "requires_study_thread",
        },
        "reviewPressure": {
            "source": "study_thread_service.list_threads (due_review_for_thread)",
            "timestamp": now,
            "scope": "per-thread due answers; no cross-thread calendar",
            "windowFull": threads_full,
            **bounded_records(
                thread_due_rows,
                400,
                "线程复习到期",
                max_items=3,
            ),
        },
        "recentAttempts": recent_document_attempts(
            db_path=db_path,
            documents=docs_window,
            as_of=now,
            documents_truncated=len(documents) > len(docs_window),
            revoked_refs=revoked,
        ),
        "externalPractice": external_practice_group(
            db_path=db_path, as_of=now, revoked_refs=revoked
        ),
        "relatedNotes": {
            "source": "note_service.list_notes",
            "timestamp": now,
            "sourceLimitReached": notes_result.get("total", 0) > len(note_items),
            **bounded_records(
                notes, MAX_SNAPSHOT_NOTES_CHARS - 250, "笔记"
            ),
        },
        "weaknesses": {
            "source": WEAKNESS_SOURCE,
            "timestamp": now,
            "scope": "all documents (current revisions)",
            "count": len(weakness_rows),
            "countComplete": not weakness_window_full,
            **bounded_records(
                weakness_items,
                MAX_SNAPSHOT_WEAKNESS_CHARS - 350,
                "弱点摘要",
                max_items=MAX_SNAPSHOT_ITEMS,
            ),
        },
    }
    return {
        "user_reported": bounded_mapping(
            user_reported_facts, MAX_SNAPSHOT_GOAL_CHARS, "目标事实"
        ),
        "system_judged": bounded_mapping(
            system_judged_facts, MAX_SNAPSHOT_JUDGMENT_CHARS, "判分事实"
        ),
        "observed": observed,
    }
