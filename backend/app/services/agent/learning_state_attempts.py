"""Recent-attempt projection for the bounded learning-state snapshot.

Split out of ``learning_state_projection`` so that module keeps its G11 file-size
budget. This module **projects** Attempt facts through the existing owner readers
and decides none of them; every list is bounded and reports its honest state.

Revocation filtering happens on the owner's rows before bounding, so a revoked
Attempt never reaches any copy of the snapshot and the counts stay about the
rows that are actually allowed to be sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from app.services.agent import recent_attempt_facts
from app.services.agent.bounded_projection import (
    SNAPSHOT_READ_WINDOW,
    bounded_records,
)
from app.services.agent.recent_attempt_facts import AttemptRef
from app.storage import (
    activity_repository,
    get_readonly_connection,
    repositories as storage_repositories,
)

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
LOCAL_ATTEMPT_SOURCE = "storage.repositories.list_answer_attempts"
GLOBAL_ATTEMPT_SOURCE = "storage.activity_repository.list_legacy_attempt_refs"


def _scrub_revoked_thread_links(
    items: list[dict[str, object]], revoked_refs: frozenset[str]
) -> None:
    for item in items:
        thread_id = item.get("threadId")
        if isinstance(thread_id, str) and f"study_threads:{thread_id}" in revoked_refs:
            item["threadId"] = None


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
    differences that this projection quotes rather than judges. ``omitted`` counts
    records cut from the visible snapshot window by the item budget; a read that
    filled ``SNAPSHOT_READ_WINDOW`` reports ``countComplete: false`` because rows
    beyond the read window were never read and are not counted in ``omitted``.
    """
    items.sort(
        key=lambda item: (
            str(item.get("occurredAt") or ""),
            str(item.get("questionId") or ""),
            str(item.get("result") or ""),
            str(item.get("userAnswer") or ""),
            str(item.get("stem") or ""),
            str(item.get("threadId") or ""),
            str(item.get("attemptId") or ""),
        ),
        reverse=True,
    )
    visible_window = items[:SNAPSHOT_READ_WINDOW]
    window_truncated = window_full or len(items) > SNAPSHOT_READ_WINDOW
    return {
        "source": source,
        "timestamp": timestamp,
        "scope": scope,
        "state": (
            RECENT_ATTEMPT_RECORDS if visible_window else RECENT_ATTEMPT_NO_RECORDS
        ),
        "count": len(visible_window),
        "countComplete": not window_truncated,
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
    *,
    db_path: Path | str,
    document_id: str,
    learning_unit_id: str,
    as_of: str,
    revoked_refs: frozenset[str] = frozenset(),
) -> dict[str, object]:
    """Both correct and wrong Attempt outcomes of one selected unit.

    Reads the same answer owner rows as the weakness projection, so a correct
    answer is no longer invisible simply because it produced no weakness row.
    Each item carries the question, the learner's own text, the read-time
    verdict wording and the three-way hint state; the question's standard answer
    is never read here. Revoked Attempt rows are skipped before bounding.
    """
    with closing(get_readonly_connection(db_path)) as conn:
        unit = storage_repositories.get_learning_unit(conn, learning_unit_id)
        revision = None if unit is None else unit["content_revision_id"]
        refs: list[AttemptRef] = []
        for question in storage_repositories.list_questions(conn, learning_unit_id):
            for attempt in storage_repositories.list_answer_attempts(
                conn, str(question["id"])
            ):
                if f"answer_attempts:{attempt['id']}" in revoked_refs:
                    continue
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
    _scrub_revoked_thread_links(items, revoked_refs)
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
    revoked_refs: frozenset[str] = frozenset(),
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
                attempt_id = str(observation.get("attemptId") or "")
                if f"answer_attempts:{attempt_id}" in revoked_refs:
                    continue
                occurred = ref.get("occurredAt")
                refs.append(
                    AttemptRef(
                        attempt_id=attempt_id,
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
    _scrub_revoked_thread_links(items, revoked_refs)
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


__all__ = [
    "CONCEPT_ATTRIBUTION_SOURCE",
    "GLOBAL_ATTEMPT_SOURCE",
    "LOCAL_ATTEMPT_SOURCE",
    "MAX_RECENT_ATTEMPT_CHARS",
    "MAX_RECENT_ATTEMPT_ITEMS",
    "RECENT_ATTEMPT_NO_RECORDS",
    "RECENT_ATTEMPT_RECORDS",
    "RECENT_ATTEMPT_RESULTS",
    "SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT",
    "recent_document_attempts",
    "recent_unit_attempts",
]
