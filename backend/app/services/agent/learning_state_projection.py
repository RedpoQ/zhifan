"""The bounded, read-only learning-state snapshot one Agent run may carry.

Extracted from ``learning_context`` when that module outgrew its file-size budget
(`docs/ARCHITECTURE_GATE.md` G11). The behaviour is unchanged: this module
**projects** facts that existing owners decide and never decides any of them.

* every group carries its ``source`` and ``timestamp``;
* a fact that is not provided is explicitly ``not_provided``, never 0 or empty;
* each group is bounded by a stated character count and reports the exact
  ``omitted`` number it could not send.

The two study-thread facts (#743) - the open question and whether a review is due
- are read from the thread bundle, which is the Agent's one agreed read of that
owner (`docs/architecture/STUDY_THREAD_AGENT_READ_CONTRACT.md`). The due answer
there is ``study_thread_due_review.due_review_for_thread``'s, so no calendar and
no card ordering happens here.

The ``GoalContext`` / ``MaterialContext`` / ``ThreadContext`` inputs are read by
attribute only, so this module takes no runtime dependency on ``learning_context``
and the two cannot form an import cycle (G6).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.models.choice_criterion import display_verdict_texts
from app.models.hint_state import hint_state_flag
from app.services import (
    goal_intent_service,
    goal_progress_service,
    note_service,
    review_session_service,
)
from app.services.agent import (
    objective_evidence_projection,
    thread_submission,
)
from app.services.agent.bounded_projection import (
    DEFAULT_MAX_ITEMS,
    bounded_mapping,
    bounded_records,
)
from app.services.agent.learning_state_attempts import (
    CONCEPT_ATTRIBUTION_SOURCE,
    GLOBAL_ATTEMPT_SOURCE,
    LOCAL_ATTEMPT_SOURCE,
    MAX_RECENT_ATTEMPT_CHARS,
    MAX_RECENT_ATTEMPT_ITEMS,
    RECENT_ATTEMPT_NO_RECORDS,
    RECENT_ATTEMPT_RECORDS,
    RECENT_ATTEMPT_RESULTS,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
    recent_document_attempts,
    recent_unit_attempts,
)
from app.services.hint_state_projection import review_hint_state
from app.storage import (
    activity_repository,
    get_readonly_connection,
    repositories as storage_repositories,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.services.agent.learning_context import (
        GoalContext,
        MaterialContext,
        ThreadContext,
    )

#: ``MAX_SNAPSHOT_ITEMS`` is ``DEFAULT_MAX_ITEMS``, so there is one definition.
MAX_SNAPSHOT_GOAL_CHARS = 1_000
MAX_SNAPSHOT_JUDGMENT_CHARS = 1_000
MAX_SNAPSHOT_NOTES_CHARS = 2_000
MAX_SNAPSHOT_REVIEW_CHARS = 1_200
MAX_SNAPSHOT_WEAKNESS_CHARS = 1_200
MAX_SNAPSHOT_ITEMS = DEFAULT_MAX_ITEMS
#: Rows read from an owner whose query has no scope parameter. A read that fills
#: the window is a lower bound, never "complete" (that is what ``countComplete``
#: and ``windowFull`` report).
SNAPSHOT_READ_WINDOW = 200
#: Explicit "this fact is not provided" state. It is never rendered as 0 or empty.
NOT_PROVIDED = "not_provided"
DUE_NOT_PROVIDED_REASON = "owned_by_overview_local_calendar"
THREAD_DUE_SOURCE = "app.services.study_thread_bundle (due_review_for_thread)"
ACTIVE_CHALLENGE_SOURCE = (
    "app.services.study_thread_challenge_projection.challenge_dict"
)
MAX_ACTIVE_STEM_CHARS = thread_submission.MAX_SUBMISSION_PROMPT_CHARS
STEM_TRUNCATION_MARK = thread_submission.PROMPT_TRUNCATION_MARK
MAX_EXTERNAL_PRACTICE_CHARS = 700
MAX_EXTERNAL_PRACTICE_ITEMS = 3
EXTERNAL_PRACTICE_SOURCE = (
    "storage.activity_repository.list_external_learning_records"
)


def _state_revoked_refs(
    db_path: Path | str, revoked_refs: frozenset[str] | None
) -> frozenset[str]:
    if revoked_refs is not None:
        return revoked_refs
    from app.services.agent import memory_control

    return memory_control.read_global_revoked_refs(db_path=db_path)


def resolve_learning_state(
    *,
    db_path: Path | str,
    goal: GoalContext | None,
    material: MaterialContext | None,
    as_of: str,
    thread: ThreadContext | None = None,
    revoked_refs: frozenset[str] | None = None,
) -> dict[str, object]:
    """Build a bounded, read-only projection from the existing domain readers.

    Ownership notes (docs/ARCHITECTURE_CONTRACT.md §5): this function **projects**
    facts and never decides them. Weaknesses come from the live owner
    (``weakness_items`` via ``list_current_weakness_items``); the open challenge
    and the due answer come from the thread bundle, which carries the challenge
    owner's pre-answer card and ``due_review_for_thread``'s own answer. A context
    with no thread states both as ``not_provided``: the backend has no thread's
    due rule to quote, and the Overview's local-calendar bucket stays its owner.
    """
    now = as_of
    revoked = _state_revoked_refs(db_path, revoked_refs)
    goal_detail = goal_intent_service.get_goal(goal.id, db_path=db_path) if goal else None
    progress = goal_progress_service.read_goal_progress(goal.id, db_path=db_path) if goal else None
    intent = goal_detail.get("intent") if isinstance(goal_detail, Mapping) else None
    criteria = intent.get("completionCriteria") if isinstance(intent, Mapping) else None
    if not isinstance(criteria, str) or not criteria.strip():
        criteria = None
    progress_facts = progress.get("progress", {}) if isinstance(progress, Mapping) else {}
    plan_facts = progress_facts.get("taskCompletion", {}) if isinstance(progress_facts, Mapping) else {}
    report_facts = progress_facts.get("selfReport", {}) if isinstance(progress_facts, Mapping) else {}
    judgment_facts = progress_facts.get("evidenceConclusion", {}) if isinstance(progress_facts, Mapping) else {}
    if isinstance(report_facts, Mapping):
        report_facts = {
            **report_facts,
            "source": "goal_progress_service.read_goal_progress (sourceType=user_report)",
            "timestamp": now,
        }
    goal_timestamp = str(intent.get("updatedAt") or now) if isinstance(intent, Mapping) else now
    user_reported_facts: dict[str, object] = {
        "source": "goal_intent_service.get_goal",
        "timestamp": goal_timestamp,
        "completionCriteria": criteria,
        "planTaskProgress": plan_facts,
        "selfReport": report_facts,
    } if goal is not None else {}
    system_judged_facts: dict[str, object] = {
        "source": "goal_progress_service.read_goal_progress",
        "timestamp": now,
        "evidenceConclusion": judgment_facts,
    } if goal is not None else {}
    observed: dict[str, object] = {
        "source": "goal_progress_service.read_goal_progress; review_session_service; note_service; storage.repositories.list_current_weakness_items",
        "timestamp": now,
    }
    thread_objective_version_id = (
        None if thread is None else thread.objective_version_id
    )
    observed["objectiveEvidence"] = (
        objective_evidence_projection.project_objective_evidence(
            db_path=db_path,
            objective_version_id=thread_objective_version_id,
            as_of=now,
        )
    )
    if goal is not None:
        observed["activityCompletion"] = (
            progress_facts.get("activityCompletion")
            if isinstance(progress_facts, Mapping)
            else None
        )

    sessions = review_session_service.list_sessions(
        db_path=db_path, limit=SNAPSHOT_READ_WINDOW
    )
    relevant_sessions = []
    for row in sessions:
        scope = row.get("scope") or {}
        matches_goal = goal is not None and scope.get("goalId") == goal.id
        matches_unit = material is not None and scope.get("documentId") == material.document_id and scope.get("unitId") == material.learning_unit_id
        if matches_goal or matches_unit:
            relevant_sessions.append(row)
    session_ids = {str(row["id"]) for row in relevant_sessions}
    responses = []
    for row in relevant_sessions:
        detail = review_session_service.get_session(str(row["id"]), db_path=db_path)
        responses.extend(detail.get("records", {}).get("responses", []))
    responses.sort(key=lambda row: (str(row.get("occurredAt") or ""), str(row.get("id") or "")), reverse=True)
    latest_assessment = next((row for row in responses if row.get("selfAssessment") in {"understood", "partial", "unsure"}), None)
    # The newest answer in scope, whatever its self-assessment (the learner may
    # not have reported one). It is what a continuing run starts from, so whether
    # it was written after looking at a hint - "passed with help" vs "passed
    # alone" - is the fact to carry. Projected only: the hint *dependency* rule
    # (hint + wrong/partial) is owned by ``weakness_items`` and already travels in
    # ``observed.weaknesses``; counting hints again here would be a second owner.
    latest_answer = responses[0] if responses else None
    raw_schedules = review_session_service.list_schedules(
        db_path=db_path, limit=SNAPSHOT_READ_WINDOW
    )
    schedules = [row for row in raw_schedules if str(row.get("sessionId")) in session_ids]
    # The owner returns schedules ascending by due time, unknown dates last. The
    # earliest scheduled one is therefore the first ``scheduled`` row: selected
    # by state and passed through verbatim, with no date comparison here.
    next_schedule = next(
        (
            row
            for row in schedules
            if row.get("state") == "scheduled" and isinstance(row.get("dueAt"), str)
        ),
        None,
    )
    window_full = (
        len(raw_schedules) >= SNAPSHOT_READ_WINDOW
        or len(sessions) >= SNAPSHOT_READ_WINDOW
    )
    next_scheduled: object
    if next_schedule is not None:
        next_scheduled = {
            "value": next_schedule["dueAt"],
            "timestamp": next_schedule.get("updatedAt") or next_schedule.get("createdAt"),
            "source": "review_session_service.list_schedules",
        }
    elif window_full:
        # The read window is full: a later page may hold the earliest schedule.
        next_scheduled = {"state": NOT_PROVIDED, "reason": "schedule_window_full"}
    else:
        next_scheduled = None
    last_hint_state = None if latest_answer is None else review_hint_state(
        latest_answer,
        session_id=latest_answer.get("sessionId"),
        prompt_id=latest_answer.get("promptId"),
        response_id=latest_answer.get("id"),
    )
    review = {
        "source": "review_session_service.list_schedules/get_session",
        "timestamp": now,
        "due": thread_due(thread, now=now),
        "windowFull": window_full,
        "lastSelfAssessment": None if latest_assessment is None else {
            "value": latest_assessment["selfAssessment"],
            "timestamp": latest_assessment.get("occurredAt"),
            "source": "review_session_service.get_session",
        },
        # ``None`` is "no answer yet", never ``false`` (that would claim an
        # independent answer happened). The response row is the owner's own
        # recorded fact, so no hint level is looked up for it: levels live on the
        # separate hint rows and re-reading them here would give this projection a
        # second source for one number.
        "lastAnswerHintUsed": None if latest_answer is None else {
            "value": hint_state_flag(last_hint_state),
            "timestamp": latest_answer.get("occurredAt"),
            "source": "review_session_service.get_session",
        },
        "lastAnswerHintState": last_hint_state,
        "nextScheduledAt": next_scheduled,
        "schedules": _bounded_records([
            {**row, "source": "review_session_service.list_schedules", "timestamp": row.get("updatedAt") or row.get("createdAt")}
            for row in schedules
        ], MAX_SNAPSHOT_REVIEW_CHARS - 400, "复习排期"),
    }
    observed["review"] = review
    observed["activeChallenge"] = active_challenge(thread)

    notes_result = note_service.list_notes(db_path=db_path, limit=SNAPSHOT_READ_WINDOW)
    notes: list[dict[str, object]] = []
    linked_note_ids = {
        str((row.get("scope") or {}).get("noteId"))
        for row in relevant_sessions if row.get("scopeKind") == "note"
    }
    for row in notes_result["items"]:
        if f"notes:{row['id']}" in revoked:
            continue
        by_goal = goal is not None and goal.id in row.get("goalIds", [])
        by_review = str(row["id"]) in linked_note_ids
        if not (by_goal or by_review):
            continue
        body = str(row.get("bodyMarkdown") or "")
        summary = next((line.strip(" #\\t") for line in body.splitlines() if line.strip()), "")[:180]
        notes.append(
            {
                "noteId": str(row["id"]), "title": row["title"], "summary": summary,
                "association": "goal" if by_goal else "review_scope",
                "source": "note_service.list_notes", "timestamp": row.get("updatedAt"),
            }
        )
    notes.sort(key=lambda row: (str(row.get("timestamp") or ""), str(row["title"])), reverse=True)
    observed["relatedNotes"] = {
        "source": "note_service.list_notes",
        "timestamp": now,
        "sourceLimitReached": notes_result["total"] > len(notes_result["items"]),
        **_bounded_records(notes, MAX_SNAPSHOT_NOTES_CHARS - 250, "笔记"),
    }

    scorer_results: list[dict[str, object]] = []
    if material is None:
        # Weaknesses are scoped to one learning unit. Without a selected unit the
        # fact is not provided, which is different from "0 weaknesses".
        observed["weaknesses"] = {
            "source": WEAKNESS_SOURCE,
            "timestamp": now,
            "state": NOT_PROVIDED,
            "reason": "requires_selected_learning_unit",
        }
    else:
        weakness = unit_weaknesses(
            db_path=db_path, material=material, revoked_refs=revoked
        )
        scorer_results = weakness.scorer_results
        observed["weaknesses"] = {
            "source": WEAKNESS_SOURCE,
            "timestamp": now,
            "scope": "selected learning unit",
            "count": weakness.count,
            "countComplete": weakness.complete,
            **_bounded_records(
                weakness.items,
                MAX_SNAPSHOT_WEAKNESS_CHARS - 350,
                "弱点摘要",
                max_items=3,
            ),
        }
    if material is None:
        observed["recentAttempts"] = {
            "source": LOCAL_ATTEMPT_SOURCE,
            "timestamp": now,
            "state": NOT_PROVIDED,
            "reason": "requires_selected_learning_unit",
        }
    else:
        observed["recentAttempts"] = recent_unit_attempts(
            db_path=db_path,
            document_id=material.document_id,
            learning_unit_id=material.learning_unit_id,
            as_of=now,
            revoked_refs=revoked,
        )
    if scorer_results:
        system_judged_facts["scorerResults"] = _bounded_records(
            scorer_results,
            MAX_SNAPSHOT_JUDGMENT_CHARS - 300,
            "判分结果",
        )
    user_reported = _bounded_mapping(
        user_reported_facts, MAX_SNAPSHOT_GOAL_CHARS, "目标事实"
    )
    system_judged = _bounded_mapping(
        system_judged_facts, MAX_SNAPSHOT_JUDGMENT_CHARS, "判分事实"
    )
    return {"user_reported": user_reported, "system_judged": system_judged, "observed": observed}


WEAKNESS_SOURCE = "storage.repositories.list_current_weakness_items"


def external_practice_group(
    *,
    db_path: Path | str,
    as_of: str,
    revoked_refs: frozenset[str] = frozenset(),
) -> dict[str, object]:
    """Bounded user-reported external practice, never formal evidence."""
    with closing(get_readonly_connection(db_path)) as conn:
        rows = activity_repository.list_external_learning_records(
            conn, limit=SNAPSHOT_READ_WINDOW
        )
        total = activity_repository.count_external_learning_records(conn)
    items: list[dict[str, object]] = []
    for row in rows:
        if f"external_learning_records:{row['id']}" in revoked_refs:
            continue
        raw = str(row["raw_text"] or "")
        items.append(
            {
                "recordId": row["id"],
                "summary": raw[:180],
                "summaryTruncated": len(raw) > 180,
                "occurredOn": row["occurred_on"],
                "reportedAt": row["reported_at"],
                "platform": row["platform"],
                "sourceType": "user_report",
                "verification": "not_verified",
                "source": EXTERNAL_PRACTICE_SOURCE,
                "timestamp": row["reported_at"] or row["created_at"] or as_of,
            }
        )
    window_full = total > len(rows)
    return {
        "source": EXTERNAL_PRACTICE_SOURCE,
        "timestamp": as_of,
        "scope": "external learning records (user reported)",
        "count": total,
        "countComplete": not window_full,
        "windowFull": window_full,
        **bounded_records(
            items,
            MAX_EXTERNAL_PRACTICE_CHARS,
            "外部实践记录",
            max_items=MAX_EXTERNAL_PRACTICE_ITEMS,
        ),
    }


def thread_due(thread: ThreadContext | None, *, now: str) -> dict[str, object]:
    """The thread's due answer, or an explicit ``not_provided`` without a thread.

    ``dueReviewCount`` and ``nextDueAt`` are ``due_review_for_thread``'s own field
    names, copied as the thread bundle carries them. ``earliestDueAt`` is the
    first of that owner's ``dueItems``, which arrive ordered by due time - so no
    date is compared and nothing is re-sorted here. ``nextDueAt`` is that owner's
    next FSRS card and is a different fact from ``nextScheduledAt``, which the
    review-session owner schedules.
    """

    facts = None if thread is None else thread.due_review
    if facts is None:
        return {"state": NOT_PROVIDED, "reason": DUE_NOT_PROVIDED_REASON}
    items = facts.get("dueItems")
    earliest = items[0] if isinstance(items, list) and items else None
    return {
        "source": THREAD_DUE_SOURCE,
        "timestamp": now,
        "dueReviewCount": facts.get("dueReviewCount"),
        "earliestDueAt": (
            earliest.get("dueAt") if isinstance(earliest, Mapping) else None
        ),
        "nextDueAt": facts.get("nextDueAt"),
    }


def active_challenge(thread: ThreadContext | None) -> dict[str, object] | None:
    """The question the learner is on, or ``None`` when the thread has none.

    The card is the challenge owner's pre-answer projection, so its fields are
    listed one by one: the prompt, its interaction mode, the declared options and
    the frozen question id. The correct keys live on the question row and are not
    copied here, which is what makes the open card safe to send before the
    learner answers.

    A context without a thread says ``not_provided`` rather than ``None``: "no
    thread is in scope" and "this thread has no open question" are different
    facts, and a coach must not read one as the other.
    """

    if thread is None:
        return {"state": NOT_PROVIDED, "reason": "requires_study_thread"}
    card = thread.active_challenge
    if card is None:
        return None
    return {
        "source": ACTIVE_CHALLENGE_SOURCE,
        "timestamp": card.get("createdAt"),
        "challengeId": card.get("id"),
        "promptId": card.get("promptId"),
        "reviewSessionId": card.get("reviewSessionId"),
        "state": card.get("state"),
        "stem": _bounded_stem(card.get("promptBody")),
        "interaction": card.get("interaction"),
        "practiceQuestionId": card.get("practiceQuestionId"),
        "practiceChoice": card.get("practiceChoice"),
    }


def _bounded_stem(body: object) -> str | None:
    """The question text as one run may send it, with the cut stated in the text."""

    if not isinstance(body, str):
        return None
    if len(body) <= MAX_ACTIVE_STEM_CHARS:
        return body
    return body[:MAX_ACTIVE_STEM_CHARS] + STEM_TRUNCATION_MARK


@dataclass(frozen=True, slots=True)
class UnitWeaknesses:
    count: int
    complete: bool
    items: list[dict[str, object]]
    scorer_results: list[dict[str, object]]


def weakness_summary(conn: sqlite3.Connection, row: Mapping[str, object]) -> str:
    """Read-time weakness summary through the choice verdict owner projection."""

    question = storage_repositories.get_question(conn, str(row["question_id"]))
    points, error_reason = display_verdict_texts(
        question,
        missing_points=[row["missing_point"]],
        error_reason=row["error_reason"],
    )
    summary = (
        (points[0] if points else "")
        or row["concept"]
        or error_reason
        or ""
    )
    return str(summary).strip()[:180]


def unit_weaknesses(
    *,
    db_path: Path | str,
    material: MaterialContext,
    revoked_refs: frozenset[str] = frozenset(),
) -> UnitWeaknesses:
    """Weaknesses of one unit from the live owner (read-only, current revision).

    ``list_current_weakness_items`` is document-scoped, newest first, without a
    limit. The window is applied here: when it is full, ``count`` is a lower
    bound and ``complete`` is false. ``unknown`` never becomes a weakness - the
    writer (``answer_service``) only records ``wrong``/``partial``.
    """

    with closing(get_readonly_connection(db_path)) as conn:
        rows = storage_repositories.list_current_weakness_items(
            conn, material.document_id
        )
        window = rows[:SNAPSHOT_READ_WINDOW]
        matching = [
            row
            for row in window
            if row["learning_unit_id"] == material.learning_unit_id
            and f"weakness_items:{row['id']}" not in revoked_refs
        ]
        items: list[dict[str, object]] = []
        scorer_results: list[dict[str, object]] = []
        for row in matching:
            items.append(
                {
                    "summary": weakness_summary(conn, row),
                    "sourceRef": f"weakness_items:{row['id']}",
                    "timestamp": row["created_at"],
                    "source": WEAKNESS_SOURCE,
                }
            )
        for row in matching[:3]:
            for attempt in storage_repositories.list_answer_attempts(
                conn, row["question_id"]
            ):
                if f"answer_attempts:{attempt['id']}" in revoked_refs:
                    continue
                if attempt["id"] == row["attempt_id"]:
                    scorer_results.append(
                        {
                            "attemptId": attempt["id"],
                            "result": attempt["result"],
                            "timestamp": attempt["created_at"],
                            "source": "storage.repositories.list_answer_attempts",
                        }
                    )
                    break
    return UnitWeaknesses(
        count=len(matching),
        complete=len(rows) < SNAPSHOT_READ_WINDOW,
        items=items,
        scorer_results=scorer_results,
    )


# Re-exported from ``bounded_projection`` so existing callers keep one import.
_bounded_mapping = bounded_mapping
_bounded_records = bounded_records

__all__ = [
    "ACTIVE_CHALLENGE_SOURCE",
    "DEFAULT_MAX_ITEMS",
    "DUE_NOT_PROVIDED_REASON",
    "EXTERNAL_PRACTICE_SOURCE",
    "GLOBAL_ATTEMPT_SOURCE",
    "LOCAL_ATTEMPT_SOURCE",
    "CONCEPT_ATTRIBUTION_SOURCE",
    "MAX_ACTIVE_STEM_CHARS",
    "MAX_EXTERNAL_PRACTICE_CHARS",
    "MAX_EXTERNAL_PRACTICE_ITEMS",
    "MAX_RECENT_ATTEMPT_CHARS",
    "MAX_RECENT_ATTEMPT_ITEMS",
    "MAX_SNAPSHOT_GOAL_CHARS",
    "MAX_SNAPSHOT_ITEMS",
    "MAX_SNAPSHOT_JUDGMENT_CHARS",
    "MAX_SNAPSHOT_NOTES_CHARS",
    "MAX_SNAPSHOT_REVIEW_CHARS",
    "MAX_SNAPSHOT_WEAKNESS_CHARS",
    "NOT_PROVIDED",
    "RECENT_ATTEMPT_NO_RECORDS",
    "RECENT_ATTEMPT_RECORDS",
    "RECENT_ATTEMPT_RESULTS",
    "SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT",
    "SNAPSHOT_READ_WINDOW",
    "STEM_TRUNCATION_MARK",
    "THREAD_DUE_SOURCE",
    "WEAKNESS_SOURCE",
    "UnitWeaknesses",
    "active_challenge",
    "bounded_mapping",
    "bounded_records",
    "external_practice_group",
    "recent_document_attempts",
    "recent_unit_attempts",
    "resolve_learning_state",
    "thread_due",
    "unit_weaknesses",
    "weakness_summary",
]
