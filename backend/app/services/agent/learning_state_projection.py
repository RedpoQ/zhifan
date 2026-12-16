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

import json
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
    recent_attempt_facts,
    thread_submission,
)
from app.services.agent.recent_attempt_facts import AttemptRef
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

#: The snapshot window's item count. It lives with the helpers that default to it
#: so they carry no dependency on the caller's module; ``MAX_SNAPSHOT_ITEMS`` is
#: this value, so there is exactly one definition.
DEFAULT_MAX_ITEMS = 5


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
RECENT_ATTEMPT_RESULTS = ("correct", "partial", "wrong", "unknown")
MAX_RECENT_ATTEMPT_CHARS = 6_400
MAX_RECENT_ATTEMPT_ITEMS = 5
RECENT_ATTEMPT_RECORDS = "records"
RECENT_ATTEMPT_NO_RECORDS = "no_records"
CONCEPT_ATTRIBUTION_SOURCE = (
    "app.services.agent.learning_state_projection (no concept attribution)"
)
SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT = (
    "thread_consecutive_errors_are_not_same_concept_errors"
)
MAX_EXTERNAL_PRACTICE_CHARS = 700
MAX_EXTERNAL_PRACTICE_ITEMS = 3
LOCAL_ATTEMPT_SOURCE = "storage.repositories.list_answer_attempts"
GLOBAL_ATTEMPT_SOURCE = "storage.activity_repository.list_legacy_attempt_refs"
EXTERNAL_PRACTICE_SOURCE = (
    "storage.activity_repository.list_external_learning_records"
)


def bounded_mapping(
    facts: dict[str, object], limit: int, label: str
) -> dict[str, object]:
    """Bound one fact group, preserving provenance and an honest omission count."""
    metadata = {key: facts[key] for key in ("source", "timestamp") if key in facts}
    visible = dict(facts)
    omitted = 0
    remaining = [key for key in facts if key not in metadata]
    while True:
        candidate: dict[str, object] = {
            **visible,
            "limitChars": limit,
            "chars": len(json.dumps(visible, ensure_ascii=False, sort_keys=True)),
            "omitted": omitted,
        }
        if omitted:
            candidate["truncation"] = f"{label}已截断，还有 {omitted} 条未显示"
        encoded_size = len(json.dumps(candidate, ensure_ascii=False, sort_keys=True))
        if encoded_size <= limit or not remaining:
            candidate["chars"] = encoded_size
            return candidate
        visible.pop(remaining.pop(), None)
        omitted += 1


def bounded_records(
    items: list[dict[str, object]],
    limit: int,
    label: str,
    *,
    max_items: int = DEFAULT_MAX_ITEMS,
) -> dict[str, object]:
    """Keep whole records in order until the item or character bound is reached."""
    visible: list[dict[str, object]] = []
    used = 0
    for item in items:
        size = len(json.dumps(item, ensure_ascii=False, sort_keys=True))
        if len(visible) >= max_items or used + size > limit:
            break
        visible.append(item)
        used += size
    omitted = len(items) - len(visible)
    result: dict[str, object] = {
        "items": visible,
        "limitChars": limit,
        "chars": used,
        # ``omitted`` is always a number: 0 is a real "nothing was cut", and a
        # missing value is never read as 0. ``truncation`` exists only when cut.
        "omitted": omitted,
    }
    if omitted:
        result["truncation"] = f"{label}已截断，还有 {omitted} 条未显示"
    return result

def resolve_learning_state(
    *,
    db_path: Path | str,
    goal: GoalContext | None,
    material: MaterialContext | None,
    as_of: str,
    thread: ThreadContext | None = None,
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
        weakness = unit_weaknesses(db_path=db_path, material=material)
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


def _result_counts(items: list[dict[str, object]]) -> dict[str, int]:
    counts = dict.fromkeys(RECENT_ATTEMPT_RESULTS, 0)
    for item in items:
        result = item.get("result")
        if isinstance(result, str) and result in counts:
            counts[result] += 1
    return counts


def _attempt_group(
    items: list[dict[str, object]],
    *,
    source: str,
    timestamp: str,
    scope: str,
    window_full: bool,
    limit_chars: int,
    label: str,
    max_items: int,
) -> dict[str, object]:
    """One bounded recent-attempt group with its honest state.

    ``state`` separates a queried group with records (``records``) from a queried
    group that found none (``no_records``); a group that was never queried keeps
    the caller's ``not_provided`` shape. ``conceptAttribution`` stays ``unknown``
    because a run of wrong answers in one thread carries question, stem and unit
    differences that this projection quotes rather than judges.
    """
    items.sort(
        key=lambda item: (
            str(item.get("occurredAt") or ""),
            str(item.get("attemptId") or ""),
        ),
        reverse=True,
    )
    visible_window = items[:SNAPSHOT_READ_WINDOW]
    full = window_full or len(items) > SNAPSHOT_READ_WINDOW
    return {
        "source": source,
        "timestamp": timestamp,
        "scope": scope,
        "state": RECENT_ATTEMPT_RECORDS if visible_window else RECENT_ATTEMPT_NO_RECORDS,
        "count": len(visible_window),
        "countComplete": not full,
        "resultCounts": _result_counts(visible_window),
        "conceptAttribution": {
            "state": "unknown",
            "reason": SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
            "source": CONCEPT_ATTRIBUTION_SOURCE,
            "timestamp": timestamp,
        },
        **bounded_records(
            visible_window, limit_chars, label, max_items=max_items
        ),
    }


def recent_unit_attempts(
    *, db_path: Path | str, document_id: str, learning_unit_id: str, as_of: str
) -> dict[str, object]:
    """Both correct and wrong Attempt outcomes of one selected unit.

    Reads the same answer owner rows as the weakness projection, so a correct
    answer is no longer invisible simply because it produced no weakness row.
    Each item carries the question, the learner's own text, the read-time
    verdict wording and the three-way hint state; the question's standard answer
    is never read here.
    """
    with closing(get_readonly_connection(db_path)) as conn:
        unit = storage_repositories.get_learning_unit(conn, learning_unit_id)
        revision = None if unit is None else unit["content_revision_id"]
        refs: list[AttemptRef] = []
        for question in storage_repositories.list_questions(conn, learning_unit_id):
            for attempt in storage_repositories.list_answer_attempts(
                conn, str(question["id"])
            ):
                refs.append(
                    AttemptRef(
                        attempt_id=str(attempt["id"]),
                        source=LOCAL_ATTEMPT_SOURCE,
                        question_id=str(attempt["question_id"]),
                        document_id=document_id,
                        learning_unit_id=learning_unit_id,
                        content_revision_id=revision,
                        result=str(attempt["result"]),
                        occurred_at=attempt["created_at"],
                    )
                )
        items = recent_attempt_facts.collect_attempt_items(
            conn, refs=refs, as_of=as_of
        )
    return _attempt_group(
        items,
        source=LOCAL_ATTEMPT_SOURCE,
        timestamp=as_of,
        scope="selected learning unit",
        window_full=False,
        limit_chars=MAX_RECENT_ATTEMPT_CHARS,
        label="近期作答",
        max_items=MAX_RECENT_ATTEMPT_ITEMS,
    )


def recent_document_attempts(
    *,
    db_path: Path | str,
    documents: list[dict[str, object]],
    as_of: str,
    documents_truncated: bool = False,
) -> dict[str, object]:
    """Bounded Attempt outcomes across the document window (global scope)."""
    refs: list[AttemptRef] = []
    window_full = documents_truncated
    with closing(get_readonly_connection(db_path)) as conn:
        for document in documents:
            document_id = str(document.get("documentId") or "")
            if not document_id:
                continue
            legacy = activity_repository.list_legacy_attempt_refs(
                conn, document_id=document_id, limit=SNAPSHOT_READ_WINDOW
            )
            if len(legacy) >= SNAPSHOT_READ_WINDOW:
                window_full = True
            for ref in legacy:
                observation = ref.get("observationRef")
                evaluation = ref.get("systemEvaluation")
                if not isinstance(observation, Mapping) or not isinstance(
                    evaluation, Mapping
                ):
                    continue
                occurred = ref.get("occurredAt")
                refs.append(
                    AttemptRef(
                        attempt_id=str(observation.get("attemptId") or ""),
                        source=GLOBAL_ATTEMPT_SOURCE,
                        question_id=observation.get("questionId"),
                        document_id=observation.get("documentId"),
                        learning_unit_id=observation.get("learningUnitId"),
                        content_revision_id=observation.get("contentRevisionId"),
                        result=evaluation.get("result"),
                        occurred_at=occurred,
                    )
                )
        items = recent_attempt_facts.collect_attempt_items(
            conn, refs=refs, as_of=as_of
        )
    return _attempt_group(
        items,
        source=GLOBAL_ATTEMPT_SOURCE,
        timestamp=as_of,
        scope="all documents",
        window_full=window_full,
        limit_chars=MAX_RECENT_ATTEMPT_CHARS,
        label="近期作答",
        max_items=MAX_RECENT_ATTEMPT_ITEMS,
    )


def external_practice_group(
    *, db_path: Path | str, as_of: str
) -> dict[str, object]:
    """Bounded user-reported external practice, never formal evidence."""
    with closing(get_readonly_connection(db_path)) as conn:
        rows = activity_repository.list_external_learning_records(
            conn, limit=SNAPSHOT_READ_WINDOW
        )
        total = activity_repository.count_external_learning_records(conn)
    items: list[dict[str, object]] = []
    for row in rows:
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
    *, db_path: Path | str, material: MaterialContext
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
            row for row in window if row["learning_unit_id"] == material.learning_unit_id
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


# The two character-budget helpers moved to ``bounded_projection`` so this module
# keeps its G11 file-size budget; the names stay here because the snapshot code
# (and its tests) read them from this module.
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
