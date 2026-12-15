"""One recent-answer fact per Attempt, complete enough for a coach (#800).

This module **projects** facts that existing owners already decide and decides
none of them. Every field comes from a row an owner wrote:

* the Attempt row (``answer_attempts``) owns the learner's text, the frozen
  result and the recorded submission context;
* the Question row (``questions``) owns the stem and the declared type. Its
  standard answer is never read here, so an open question's answer cannot leak;
* ``choice_criterion.display_verdict_texts`` owns the read-time wording of the
  stored verdict (#796) - quoted, never written back;
* ``hint_state_projection.answer_attempt_hint_state`` owns the three-way hint
  state (#797); this module only passes that owner's own inputs;
* the study-thread rows own which thread an Attempt was submitted in.

Deduplication is by the Attempt id, which is the answer owner's stable
submission identity: a row observed through two readers is one item whose
``sources`` lists both, so no answer is ever counted twice.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from app.models.answer_submission import (
    ACTION_ANSWER,
    ACTION_SKIP,
    ACTION_UNKNOWN_DECLARED,
)
from app.models.choice_criterion import display_verdict_texts
from app.services.agent import thread_submission
from app.services.answer_service import HINT_ONLY_PROVENANCE
from app.services.hint_state_projection import answer_attempt_hint_state
from app.storage import activity_repository, repositories as storage_repositories

#: Question text and the learner's own words are bounded; the cut is stated in
#: the value and flagged, so a coach never reads an excerpt as the whole text.
MAX_RECENT_ATTEMPT_STEM_CHARS = 240
MAX_RECENT_ATTEMPT_ANSWER_CHARS = 240
#: Recorded context limitations quoted per item (the list is short by design).
MAX_RECENT_ATTEMPT_LIMITATIONS = 4
ANSWER_TRUNCATION_MARK = "…（作答已截断）"
STEM_TRUNCATION_MARK = thread_submission.PROMPT_TRUNCATION_MARK

ANSWERED = "answered"
SKIPPED = "skipped"
UNKNOWN_DECLARED = "unknown_declared"
NOT_JUDGED = "not_judged"
HINT_EVIDENCE_ONLY = "hint_evidence_only"
UNKNOWN_SUBMISSION = "unknown"
SUBMISSION_KINDS = (
    ANSWERED,
    SKIPPED,
    UNKNOWN_DECLARED,
    NOT_JUDGED,
    HINT_EVIDENCE_ONLY,
    UNKNOWN_SUBMISSION,
)
VERDICT_UNKNOWN_LABEL = "未判定"
VERDICT_SOURCE = "app.models.choice_criterion.display_verdict_texts"


@dataclass(frozen=True, slots=True)
class AttemptRef:
    """One reader's pointer at an Attempt, with that reader's own source label."""

    attempt_id: str
    source: str
    sources: tuple[str, ...] = ()
    question_id: str | None = None
    document_id: str | None = None
    learning_unit_id: str | None = None
    content_revision_id: str | None = None
    result: str | None = None
    occurred_at: str | None = None


def merge_attempt_refs(refs: Sequence[AttemptRef]) -> list[AttemptRef]:
    """One reference per Attempt id, with every reader's source kept."""

    merged: dict[str, AttemptRef] = {}
    order: list[str] = []
    for ref in refs:
        if not ref.attempt_id:
            continue
        sources = tuple(sorted({*ref.sources, ref.source} - {""}))
        prior = merged.get(ref.attempt_id)
        if prior is None:
            merged[ref.attempt_id] = replace(ref, sources=sources)
            order.append(ref.attempt_id)
            continue
        merged[ref.attempt_id] = replace(
            prior, sources=tuple(sorted({*prior.sources, *sources}))
        )
    return [merged[attempt_id] for attempt_id in order]


def collect_attempt_items(
    conn: sqlite3.Connection,
    *,
    refs: Sequence[AttemptRef],
    as_of: str,
) -> list[dict[str, object]]:
    """Enrich deduplicated Attempt references into coach-visible items."""

    merged = merge_attempt_refs(refs)
    attempt_ids = [ref.attempt_id for ref in merged]
    support = activity_repository.attempt_support_facts(conn, attempt_ids)
    links = activity_repository.attempt_thread_links(conn, attempt_ids)
    items = [
        _attempt_item(
            conn,
            ref,
            as_of=as_of,
            support=support.get(ref.attempt_id, {}),
            link=links.get(ref.attempt_id, {}),
        )
        for ref in merged
    ]
    items.sort(
        key=lambda item: (
            str(item.get("occurredAt") or ""),
            str(item.get("attemptId") or ""),
        ),
        reverse=True,
    )
    return items


def _attempt_item(
    conn: sqlite3.Connection,
    ref: AttemptRef,
    *,
    as_of: str,
    support: Mapping[str, Any],
    link: Mapping[str, Any],
) -> dict[str, object]:
    attempt = storage_repositories.get_answer_attempt(conn, ref.attempt_id)
    context = _context_of(attempt)
    question_id = (
        str(attempt["question_id"])
        if attempt is not None and attempt["question_id"]
        else ref.question_id
    )
    question = (
        None
        if question_id is None
        else storage_repositories.get_question(conn, question_id)
    )
    result = (
        str(attempt["result"])
        if attempt is not None and attempt["result"]
        else str(ref.result or "unknown")
    )
    occurred_at = (
        attempt["created_at"]
        if attempt is not None and attempt["created_at"]
        else ref.occurred_at
    )
    limitations = _limitations_of(context)
    missing: list[str] = []
    if attempt is None:
        missing.append("attemptRow")
    if question is None:
        missing.append("question")
    raw_stem = _delivered_stem(context)
    if raw_stem is None and question is not None:
        raw_stem = str(question["stem"]) if question["stem"] is not None else None
    stem, stem_truncated = _bounded_text(
        raw_stem, MAX_RECENT_ATTEMPT_STEM_CHARS, STEM_TRUNCATION_MARK
    )
    if stem is None:
        missing.append("stem")
    if _context_missing(attempt):
        missing.append("observationContext")
    answer_text = "" if attempt is None else str(attempt["user_answer"] or "")
    user_answer, answer_truncated = _bounded_text(
        answer_text, MAX_RECENT_ATTEMPT_ANSWER_CHARS, ANSWER_TRUNCATION_MARK
    )
    points, error_reason = display_verdict_texts(
        question,
        missing_points=_json_list(
            None if attempt is None else attempt["missing_points_json"]
        ),
        error_reason=None if attempt is None else attempt["error_reason"],
    )
    kind, not_judged_reason = _submission_kind(
        context, result=result, limitations=limitations, attempt=attempt
    )
    hint_state = answer_attempt_hint_state(
        context if attempt is not None else None,
        question_id=question_id,
        attempt_id=ref.attempt_id,
        request_fingerprint=support.get("requestFingerprint"),
        has_hint_dependency=bool(support.get("hasHintDependency")),
    )
    link_sources = tuple(str(item) for item in link.get("sources", ()) or ())
    thread_id = None if link.get("ambiguous") else link.get("threadId")
    item: dict[str, object] = {
        "attemptId": ref.attempt_id,
        "questionId": question_id,
        "documentId": ref.document_id,
        "learningUnitId": ref.learning_unit_id,
        "contentRevisionId": ref.content_revision_id,
        "threadId": thread_id,
        "stem": stem,
        "stemTruncated": stem_truncated,
        "questionType": (
            None if question is None else str(question["type"] or "")
        ),
        "interactionMode": (
            str(attempt["interaction_mode"] or "text")
            if attempt is not None
            else None
        ),
        "userAnswer": user_answer,
        "userAnswerTruncated": answer_truncated,
        "result": result,
        "verdict": {
            "label": _verdict_label(result),
            "missingPoints": list(points),
            "errorReason": error_reason,
            "source": VERDICT_SOURCE,
        },
        "submissionKind": kind,
        "notJudgedReason": not_judged_reason,
        "limitations": limitations[:MAX_RECENT_ATTEMPT_LIMITATIONS],
        "hintState": hint_state,
        "occurredAt": occurred_at,
        "missing": missing,
        "sources": sorted({*ref.sources, *link_sources}),
        "source": ref.source,
        "timestamp": occurred_at or as_of,
    }
    return item


def _context_of(attempt: sqlite3.Row | None) -> dict[str, Any]:
    if attempt is None:
        return {}
    raw = attempt["observation_context_json"]
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _context_missing(attempt: sqlite3.Row | None) -> bool:
    return attempt is not None and not attempt["observation_context_json"]


def _limitations_of(context: Mapping[str, Any]) -> list[str]:
    raw = context.get("limitations")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, str)]


def _delivered_stem(context: Mapping[str, Any]) -> str | None:
    """The stem the learner was actually shown, when delivery froze it."""

    delivered = context.get("deliveredInstrument")
    if isinstance(delivered, Mapping) and isinstance(delivered.get("stem"), str):
        return delivered["stem"]
    return None


def _json_list(raw: object) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if item is not None]


def _bounded_text(
    value: str | None, limit: int, mark: str
) -> tuple[str | None, bool]:
    if not isinstance(value, str):
        return None, False
    if len(value) <= limit:
        return value, False
    return value[:limit] + mark, True


def _verdict_label(result: str) -> str:
    if result == "unknown":
        return VERDICT_UNKNOWN_LABEL
    return thread_submission.VERDICT_LABELS.get(result, VERDICT_UNKNOWN_LABEL)


def _submission_kind(
    context: Mapping[str, Any],
    *,
    result: str,
    limitations: Sequence[str],
    attempt: sqlite3.Row | None,
) -> tuple[str, str | None]:
    """Separate a stated limit, an unjudged answer and a real verdict."""

    if HINT_ONLY_PROVENANCE in limitations or str(
        context.get("provenance") or ""
    ).endswith(HINT_ONLY_PROVENANCE):
        return HINT_EVIDENCE_ONLY, HINT_ONLY_PROVENANCE
    raw = context.get("rawSubmission")
    action = raw.get("action") if isinstance(raw, Mapping) else None
    observation_kind = context.get("observationKind")
    if action == ACTION_SKIP or observation_kind == "skip":
        return SKIPPED, None
    if action == ACTION_UNKNOWN_DECLARED or observation_kind == "unknown_declared":
        return UNKNOWN_DECLARED, None
    if result == "unknown":
        return NOT_JUDGED, _not_judged_reason(context, limitations, attempt)
    if action in (None, ACTION_ANSWER):
        return ANSWERED, None
    return UNKNOWN_SUBMISSION, "submission_action_unknown"


def _not_judged_reason(
    context: Mapping[str, Any],
    limitations: Sequence[str],
    attempt: sqlite3.Row | None,
) -> str | None:
    criterion = context.get("evaluationCriterion")
    if isinstance(criterion, str) and criterion:
        return criterion
    evaluation = {}
    if attempt is not None:
        try:
            parsed = json.loads(str(attempt["evaluation_json"] or "{}"))
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict):
            evaluation = parsed
    criterion_result = evaluation.get("criterionResult")
    if isinstance(criterion_result, str) and criterion_result:
        return criterion_result
    if "criterion_could_not_evaluate_submission" in limitations:
        return "criterion_could_not_evaluate_submission"
    if isinstance(criterion, Mapping):
        nested = criterion.get("criterionResult")
        if isinstance(nested, str) and nested:
            return nested
    return None


__all__ = [
    "ANSWERED",
    "ANSWER_TRUNCATION_MARK",
    "AttemptRef",
    "HINT_EVIDENCE_ONLY",
    "MAX_RECENT_ATTEMPT_ANSWER_CHARS",
    "MAX_RECENT_ATTEMPT_LIMITATIONS",
    "MAX_RECENT_ATTEMPT_STEM_CHARS",
    "NOT_JUDGED",
    "SKIPPED",
    "STEM_TRUNCATION_MARK",
    "SUBMISSION_KINDS",
    "UNKNOWN_DECLARED",
    "UNKNOWN_SUBMISSION",
    "VERDICT_SOURCE",
    "VERDICT_UNKNOWN_LABEL",
    "collect_attempt_items",
    "merge_attempt_refs",
]
