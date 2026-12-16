"""What happens after an interactive (OpenUI) card is answered.

One submission is one piece of learner evidence. This module decides what the
rest of the app may say about it, and it decides it by **calling the existing
owners** instead of writing their state:

* the correctness verdict and the ``weakness_items`` row come from
  :func:`app.services.answer_service.submit_answer` - the single writer of
  weakness evidence. Nothing here re-judges an answer, and nothing here invents
  a performance result: an unjudgeable card is reported as ``not_judged``;
* two answer shapes reach that owner. A ``short-answer`` card submits the
  learner's own words and is judged by the question's text contract. A
  ``choice`` card submits the *option keys* the learner picked, which
  ``artifact_service`` already checked against the card's stored option binding;
  the answer service then compares those keys with the question's own option set.
  Client text and bare option indices are never a selection: text is not a member
  of an option set, and an index means "the n-th option this client rendered",
  which the server did not see. Both keep being recorded as claims only;
* the review follow-up comes from :mod:`app.services.review_session_service`
  (``review_sessions`` + ``review_schedules``). The weakness-backed
  ``review_tasks`` queue is retired and read-only (decision 2026-11-13), so a
  new task row is never created here, not even for a brand-new blind spot;
* ``due_at`` is always ``None``. There is no scheduling model in the product
  yet and FSRS is explicitly out of scope, so "when to check again" stays
  "no explicit date" (``review_session_service._suggestion`` already reports
  that reason plus ``hint_was_used``) rather than an invented interval.

Idempotency: every write below is keyed to the submission identity
(``artifact`` + ``revision`` + ``component``), and the caller reaches this
module only after the observation row was accepted. A retried submission
therefore replays the same attempt, the same weakness item, the same review
session and the same schedule instead of creating a second of each.

Failure semantics: a missing/unjudgeable question or a review-domain refusal
does not fail the request - the observation is already committed and is the
fact that must survive. The refusal is reported in ``notes`` so the client can
say honestly what did *not* happen ("未自动判定", "复习排期未建立").
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.models.choice_criterion import ChoiceInstrument, instrument_from_metadata
from app.models.question_delivery import LearnerTextContractError
from app.models.question_types import counts_toward_review
from app.services import answer_service, review_session_service
from app.storage.database import readonly_connection
from app.storage.repositories import get_question
from app.storage.review_session_repository import find_response_by_dedupe_key

#: Verdicts that already mean "this answer failed a criterion". Only the answer
#: service may produce them, and only for a question with a real text contract.
FAILURE_RESULTS = frozenset({"wrong", "partial"})

#: The review scope a card belongs to. ``concept`` is the only scope kind whose
#: identity is not verified against a document/note row, which is what an
#: interactive card needs: a bound card reviews its practice question, an
#: unbound one reviews the card itself.
REVIEW_SCOPE_KIND = "concept"
OPENUI_RESPONSE_KEY_PREFIX = "openui-response:"


def record_practice_followup(
    *,
    artifact: Mapping[str, Any],
    component_id: str,
    answer_kind: str,
    answer_text: str,
    selected_option_keys: tuple[str, ...] | None,
    hint_used: bool | None,
    observation_id: str,
    revision: int,
    db_path: Any,
) -> dict[str, Any]:
    """Turn one accepted submission into verdict + blind spot + review follow-up.

    ``artifact`` is the stored view (so the binding and the title are the ones
    the store holds), never the request body. ``answer_text`` and
    ``selected_option_keys`` are values ``artifact_service`` resolved from stored
    facts (the card's verified option binding); a client's free text is never one
    of them.
    """
    notes: list[str] = []
    artifact_id = str(artifact["artifactId"])
    practice_question_id = _optional_text(artifact.get("practiceQuestionId"))
    reviewable = _counts_toward_review(db_path, practice_question_id)

    judgement = _judge(
        practice_question_id=practice_question_id,
        answer_kind=answer_kind,
        answer_text=answer_text,
        selected_option_keys=selected_option_keys,
        practice_choice=instrument_from_metadata(artifact.get("practiceChoice")),
        hint_used=hint_used,
        artifact_id=artifact_id,
        component_id=component_id,
        revision=revision,
        db_path=db_path,
        notes=notes,
        reviewable=reviewable,
    )

    if not reviewable:
        # An open discussion prompt is not a blind spot and not a pending
        # diagnosis: it has no criterion at all, so nothing was measured and
        # nothing is scheduled. The observation above is the whole record.
        notes.append("open_discussion_not_counted")
        return _feedback(
            judgement, blind_spot=None, review=None, notes=notes, reviewable=False
        )

    blind_spot = _blind_spot(judgement=judgement, hint_used=hint_used)
    if blind_spot is None:
        return _feedback(judgement, blind_spot=None, review=None, notes=notes)

    review = _review_followup(
        artifact_id=artifact_id,
        artifact_title=str(artifact.get("title") or ""),
        practice_question_id=practice_question_id,
        component_id=component_id,
        revision=revision,
        answer_text=answer_text,
        hint_used=hint_used,
        observation_id=observation_id,
        db_path=db_path,
        notes=notes,
    )
    return _feedback(
        judgement, blind_spot=blind_spot, review=review, notes=notes
    )


#: Whether an answer on this card is counted in review. A field rather than a
#: convention: the client says "不计入复习" only when the server said so here,
#: never because the response happens to be missing a review row (#518).
REVIEW_POLICY_SCHEDULED = "scheduled"
REVIEW_POLICY_NOT_COUNTED = "not_counted"


def _feedback(
    judgement: Mapping[str, Any],
    *,
    blind_spot: Mapping[str, Any] | None,
    review: Mapping[str, Any] | None,
    notes: list[str],
    reviewable: bool = True,
) -> dict[str, Any]:
    """One response shape for every outcome, so no caller has to infer the policy."""

    return {
        "judgement": dict(judgement),
        "blindSpot": None if blind_spot is None else dict(blind_spot),
        "review": None if review is None else dict(review),
        "notes": list(notes),
        "reviewPolicy": (
            REVIEW_POLICY_SCHEDULED if reviewable else REVIEW_POLICY_NOT_COUNTED
        ),
    }


# ---------------------------------------------------------------------------
# Judgement (delegated to the answer service)
# ---------------------------------------------------------------------------


def _judge(
    *,
    practice_question_id: str | None,
    answer_kind: str,
    answer_text: str,
    selected_option_keys: tuple[str, ...] | None,
    practice_choice: ChoiceInstrument | None,
    hint_used: bool,
    artifact_id: str,
    component_id: str,
    revision: int,
    db_path: Any,
    notes: list[str],
    reviewable: bool = True,
) -> dict[str, Any]:
    if practice_question_id is None:
        notes.append("artifact_not_bound_to_question")
        return _not_judged("artifact_not_bound_to_question")
    if not reviewable:
        # No criterion exists, so no Attempt is written: an ``unknown`` Attempt
        # would claim a judgement ran and abstained, which is a different fact.
        return _not_judged("open_discussion")
    if answer_kind == "choice":
        return _judge_choice_selection(
            practice_question_id=practice_question_id,
            selected_option_keys=selected_option_keys,
            practice_choice=practice_choice,
            answer_text=answer_text,
            hint_used=hint_used,
            artifact_id=artifact_id,
            component_id=component_id,
            revision=revision,
            db_path=db_path,
            notes=notes,
        )
    if not _has_judgeable_text(answer_text):
        # An answer with no comparable text cannot be judged: mapping it back to a
        # stored option key is exactly what the answer contract forbids. A used
        # hint is still a fact the learner produced, so it is recorded through the
        # answer service's hint-only entry, which writes an explicit "nothing was
        # measured" Attempt.
        if hint_used:
            return _record_hint_only_evidence(
                practice_question_id=practice_question_id,
                answer_text=answer_text,
                artifact_id=artifact_id,
                component_id=component_id,
                revision=revision,
                db_path=db_path,
                notes=notes,
            )
        notes.append("answer_has_no_judgeable_text")
        return _not_judged("answer_has_no_judgeable_text")

    try:
        result = answer_service.submit_answer(
            practice_question_id,
            answer_text,
            # ``hint_used`` is a fact about this submission, not a verdict: the
            # answer service records it as its own weakness evidence class and
            # keeps the Attempt's performance result honest.
            hint_used=hint_used,
            idempotency_key=f"openui:{artifact_id}:r{revision}:{component_id}",
            db_path=db_path,
            answer_payload={
                "source": "openui",
                "artifactId": artifact_id,
                "componentId": component_id,
                "revision": revision,
            },
        )
    except (
        answer_service.InvalidObservationSubmission,
        answer_service.AnswerIdempotencyConflict,
        LearnerTextContractError,
        ValueError,
    ) as exc:
        reason = _refusal_reason(exc)
        notes.append(f"judgement_unavailable:{reason}")
        return _not_judged(reason)

    if result is None:
        notes.append("judgement_unavailable:question_not_found")
        return _not_judged("question_not_found")

    return _judged_result(result, notes, hint_used=hint_used)


def _judge_choice_selection(
    *,
    practice_question_id: str,
    selected_option_keys: tuple[str, ...] | None,
    practice_choice: ChoiceInstrument | None,
    answer_text: str,
    hint_used: bool,
    artifact_id: str,
    component_id: str,
    revision: int,
    db_path: Any,
    notes: list[str],
) -> dict[str, Any]:
    """Judge a selection expressed in the card's verified option keys.

    A submission that names no keys (an index-only legacy client) or a card without
    a verified binding cannot be judged: the observation is already committed, so
    the honest answer is ``unknown`` plus the reason, and a used hint is still
    recorded as its own evidence class.
    """
    if selected_option_keys is None or practice_choice is None:
        reason = "choice_selection_not_verified"
        notes.append(reason)
        if hint_used:
            return _record_hint_only_evidence(
                practice_question_id=practice_question_id,
                answer_text=answer_text,
                artifact_id=artifact_id,
                component_id=component_id,
                revision=revision,
                db_path=db_path,
                notes=notes,
            )
        return _not_judged(reason)

    try:
        result = answer_service.submit_answer(
            practice_question_id,
            # The answer is the *keys*, not client text: the answer service derives
            # both the criterion and the stored answer text from the Question row.
            "",
            hint_used=hint_used,
            idempotency_key=f"openui:{artifact_id}:r{revision}:{component_id}",
            db_path=db_path,
            answer_payload={
                "source": "openui",
                "artifactId": artifact_id,
                "componentId": component_id,
                "revision": revision,
                "selectedOptionKeys": list(selected_option_keys),
            },
            choice_selection=answer_service.ChoiceSelection(
                selected_keys=selected_option_keys,
                binding=practice_choice,
                artifact_id=artifact_id,
                revision=revision,
                component_id=component_id,
            ),
        )
    except answer_service.ChoiceEvidenceRefused as exc:
        notes.append(f"judgement_unavailable:{exc.code}")
        if hint_used:
            hinted = _record_hint_only_evidence(
                practice_question_id=practice_question_id,
                answer_text=answer_text,
                artifact_id=artifact_id,
                component_id=component_id,
                revision=revision,
                db_path=db_path,
                notes=notes,
            )
            hinted["reason"] = exc.code
            return hinted
        return _not_judged(exc.code)
    except (
        answer_service.InvalidObservationSubmission,
        answer_service.AnswerIdempotencyConflict,
        LearnerTextContractError,
        ValueError,
    ) as exc:
        reason = _refusal_reason(exc)
        notes.append(f"judgement_unavailable:{reason}")
        return _not_judged(reason)

    if result is None:
        notes.append("judgement_unavailable:question_not_found")
        return _not_judged("question_not_found")

    return _judged_result(result, notes, hint_used=hint_used)


def _judged_result(
    result: answer_service.AnswerResult, notes: list[str], *, hint_used: bool
) -> dict[str, Any]:
    """The judged feedback shared by the text and the closed-option paths."""
    if hint_used and result.weakness_evidence == "preserved_failed_criterion":
        # The question already had a real failure weakness; this submission added
        # hint evidence without rewriting that older record.
        notes.append("hint_preserved_existing_failure_evidence")

    if result.result == "unknown":
        return _judged_without_criterion(
            notes,
            attempt_id=result.attempt_id,
            replayed=result.replayed,
            weakness_item_id=result.weakness_item_id,
            weakness_evidence=result.weakness_evidence,
        )

    return {
        "result": result.result,
        "source": "app_judged",
        "attemptId": result.attempt_id,
        "weaknessItemId": result.weakness_item_id,
        "weaknessEvidence": result.weakness_evidence,
        "missingPoints": list(result.missing_points),
        "errorReason": result.error_reason,
        "replayed": result.replayed,
        "reason": None,
    }


def _record_hint_only_evidence(
    *,
    practice_question_id: str,
    answer_text: str,
    artifact_id: str,
    component_id: str,
    revision: int,
    db_path: Any,
    notes: list[str],
) -> dict[str, Any]:
    """Hint evidence for a submission that carries no comparable text."""
    try:
        result = answer_service.record_hint_only_evidence(
            practice_question_id,
            answer_text,
            idempotency_key=f"openui-hint:{artifact_id}:r{revision}:{component_id}",
            db_path=db_path,
        )
    except (
        answer_service.AnswerIdempotencyConflict,
        ValueError,
    ) as exc:
        reason = _refusal_reason(exc)
        notes.append(f"judgement_unavailable:{reason}")
        return _not_judged(reason)

    if result is None:
        notes.append("judgement_unavailable:question_not_found")
        return _not_judged("question_not_found")

    notes.append("hint_evidence_recorded_without_judgement")
    if result.weakness_evidence == "preserved_failed_criterion":
        notes.append("hint_preserved_existing_failure_evidence")
    return {
        "result": "unknown",
        "source": "not_judged",
        "attemptId": result.attempt_id,
        "weaknessItemId": result.weakness_item_id,
        "weaknessEvidence": result.weakness_evidence,
        "missingPoints": [],
        "errorReason": "",
        "replayed": result.replayed,
        "reason": "hint_evidence_only",
    }


def _judged_without_criterion(
    notes: list[str],
    *,
    attempt_id: str,
    replayed: bool,
    weakness_item_id: str | None,
    weakness_evidence: str | None,
) -> dict[str, Any]:
    """The criterion ran but produced no verdict (unknown is not a failure)."""
    notes.append("criterion_could_not_evaluate_submission")
    return {
        "result": "unknown",
        "source": "app_judged",
        "attemptId": attempt_id,
        "weaknessItemId": weakness_item_id,
        "weaknessEvidence": weakness_evidence,
        "missingPoints": [],
        "errorReason": "",
        "replayed": replayed,
        "reason": "criterion_could_not_evaluate_submission",
    }


def _not_judged(reason: str) -> dict[str, Any]:
    return {
        "result": "unknown",
        "source": "not_judged",
        "attemptId": None,
        "weaknessItemId": None,
        "missingPoints": [],
        "errorReason": "",
        "replayed": False,
        "reason": reason,
    }


def _refusal_reason(exc: BaseException) -> str:
    if isinstance(exc, answer_service.AnswerIdempotencyConflict):
        return "idempotency_conflict"
    if isinstance(exc, answer_service.InvalidObservationSubmission):
        return "invalid_submission"
    if isinstance(exc, LearnerTextContractError):
        return "question_has_no_text_contract"
    return "question_not_answerable"


# ---------------------------------------------------------------------------
# Blind spot
# ---------------------------------------------------------------------------


def _blind_spot(*, judgement: Mapping[str, Any], hint_used: bool) -> dict[str, Any] | None:
    """What this submission says about the learner, without over-claiming.

    * a failed criterion is the strongest signal, and the weakness item exists
      because the answer service wrote it;
    * hint dependency is its own evidence class: the answer service records it
      when the caller says ``hint_used``, even if the answer turned out correct.
      It never rewrites the Attempt's result, so "used a hint" never becomes
      "answered wrong";
    * an unjudged card is reported as a *diagnosis pending* state, not as a
      blind spot: nothing measured anything.
    """
    result = str(judgement.get("result") or "unknown")
    weakness_item_id = judgement.get("weaknessItemId")

    if result in FAILURE_RESULTS:
        return {
            "kind": "wrong_answer",
            "recorded": weakness_item_id is not None,
            "weaknessItemId": weakness_item_id,
            "missingPoint": (judgement.get("missingPoints") or [""])[0] if judgement.get("missingPoints") else "",
            "errorReason": str(judgement.get("errorReason") or ""),
        }
    if hint_used:
        preserved = judgement.get("weaknessEvidence") == "preserved_failed_criterion"
        return {
            "kind": "hint_dependency",
            "recorded": weakness_item_id is not None,
            "weaknessItemId": weakness_item_id,
            # When the older failure record was kept, this submission's text is
            # not what that row says; the note explains the preservation instead
            # of quoting a missing point this submission never produced.
            "missingPoint": "" if preserved else str(answer_service.HINT_DEPENDENCY_MISSING_POINT),
            "errorReason": "" if preserved else str(answer_service.HINT_DEPENDENCY_ERROR_REASON),
        }
    if result == "correct":
        return None
    return {
        "kind": "diagnosis_pending",
        "recorded": False,
        "weaknessItemId": None,
        "missingPoint": "",
        "errorReason": "",
    }


# ---------------------------------------------------------------------------
# Review follow-up (review_sessions + review_schedules)
# ---------------------------------------------------------------------------


def _openui_session_id(artifact_id: str, revision: int) -> str:
    return f"review-session-openui-{artifact_id}-r{revision}"


def _openui_response_key(artifact_id: str, revision: int, component_id: str) -> str:
    return f"{OPENUI_RESPONSE_KEY_PREFIX}{artifact_id}:r{revision}:{component_id}"


def has_linked_openui_response(
    conn: sqlite3.Connection, artifact_id: str, revision: int, component_id: str,
    observation: sqlite3.Row,
) -> bool:
    """Only a persisted response for this exact card is positive linkage. Never synthesize one."""
    row = find_response_by_dedupe_key(conn, _openui_response_key(artifact_id, revision, component_id))
    return (
        row is not None and row["session_id"] == _openui_session_id(artifact_id, revision)
        and row["source_type"] == observation["source_type"] == "app_observed"
        and row["observation_id"] == observation["id"]
        and row["body"] == observation["body"] and row["hint_used"] == observation["hint_used"]
    )


def _review_followup(
    *,
    artifact_id: str,
    artifact_title: str,
    practice_question_id: str | None,
    component_id: str,
    revision: int,
    answer_text: str,
    hint_used: bool,
    observation_id: str,
    db_path: Any,
    notes: list[str],
) -> dict[str, Any] | None:
    concept_id = (
        f"practice:{practice_question_id}" if practice_question_id else f"openui:{artifact_id}"
    )
    title = artifact_title or "交互练习"
    session_id = _openui_session_id(artifact_id, revision)
    try:
        created = review_session_service.create_session(
            scope_kind=REVIEW_SCOPE_KIND,
            scope={"conceptId": concept_id, "label": title},
            title=title,
            # Deterministic id + key: a retried submission finds the same
            # session instead of a second one for the same card revision.
            session_id=session_id,
            idempotency_key=f"openui-session:{artifact_id}:r{revision}",
            db_path=db_path,
        )
        session = created["session"]
        if session.get("state") == "prepared":
            session = review_session_service.activate_session(
                session_id,
                expected_revision=int(session.get("revision") or 1),
                db_path=db_path,
            )
        review_session_service.record_response(
            session_id,
            body=answer_text,
            source_type="app_observed",
            hint_used=hint_used,
            observation_id=observation_id,
            dedupe_key=_openui_response_key(artifact_id, revision, component_id),
            db_path=db_path,
        )
        scheduled = review_session_service.schedule_next_check(
            session_id,
            # No invented interval: "no explicit date" is the honest value here.
            due_at=None,
            dedupe_key=f"openui-schedule:{artifact_id}:r{revision}:{component_id}",
            db_path=db_path,
        )
    except (review_session_service.ReviewSessionError, ValueError, sqlite3.IntegrityError) as exc:
        # A retry can race another retry into the same deterministic session id.
        # The loser degrades with a stated note instead of failing the request:
        # the observation is already committed, and re-submitting recovers
        # (create_session then replays the winner's row).
        notes.append(f"review_followup_unavailable:{_review_reason(exc)}")
        return None

    schedule = scheduled.get("schedule") or {}
    return {
        "sessionId": session_id,
        "scheduleId": schedule.get("id"),
        "dueAt": schedule.get("dueAt"),
        "state": schedule.get("state"),
        "reasons": list((scheduled.get("suggestion") or {}).get("reasons") or []),
        "scopeKind": REVIEW_SCOPE_KIND,
        "scope": schedule.get("scope"),
        "status": scheduled.get("status"),
    }


def _review_reason(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if code:
        return str(code)
    if isinstance(exc, sqlite3.IntegrityError):
        return "concurrent_followup"
    return "review_domain_refused"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _counts_toward_review(db_path: Any, question_id: str | None) -> bool:
    """Whether the card's bound question can be reviewed at all.

    Read, not inferred: the rule (an open discussion prompt is never scheduled)
    belongs to :func:`app.models.question_types.counts_toward_review`, and this
    only feeds it the stored question's type. A card bound to nothing keeps its own
    ``artifact_not_bound_to_question`` path.
    """

    if question_id is None:
        return True
    with readonly_connection(Path(db_path)) as conn:
        question = get_question(conn, question_id)
    if question is None:
        # A binding that no longer resolves degrades to "not judged" through the
        # answer service; it is not an open discussion prompt.
        return True
    return counts_toward_review(str(question["type"] or ""))


def _has_judgeable_text(answer_text: str) -> bool:
    """Does this submission carry the learner's own words for a text criterion?

    Only the short-answer path asks this. A choice submission is judged from the
    keys it names (which the caller verified against the card's stored binding),
    never from text: a string a client typed is not a member of any option set.
    """
    return bool(answer_text.strip())


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None
