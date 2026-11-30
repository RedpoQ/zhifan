"""Bind a challenge selection and delegate its formal judgment to Answer."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.models.choice_criterion import choice_instrument, instrument_metadata
from app.models.question_delivery import LearnerTextContractError
from app.services import answer_service, release_projection_service
from app.services.study_thread_common import StudyThreadError
from app.storage.repositories import get_question


JUDGED_RESULTS: tuple[str, ...] = ("correct", "partial", "wrong")


def freeze_practice_instrument_json(
    conn: sqlite3.Connection, question_id: str
) -> str | None:
    """The pre-answer binding frozen at challenge creation (options only).

    Derived from the stored question through the same ``choice_criterion`` owner
    the artifact cards use, never from the request. A text question stores
    ``None``: it is judged by its own text contract at submit time.
    """

    question = get_question(conn, question_id)
    if question is None:
        return None
    instrument = choice_instrument(question)
    if instrument is None:
        return None
    return json.dumps(instrument_metadata(instrument), ensure_ascii=False)


def normalize_selected_keys(value: object) -> tuple[str, ...] | None:
    """Client option keys, as a stable tuple with no blanks or duplicates."""

    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise StudyThreadError(
            "INVALID_RESPONSE", "选项作答必须提供选项 key 列表。", 422
        )
    keys: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise StudyThreadError("INVALID_RESPONSE", "选项 key 不能为空。", 422)
        keys.append(item.strip())
    if not keys:
        raise StudyThreadError("INVALID_RESPONSE", "至少需要选择一个选项。", 422)
    if len(set(keys)) != len(keys):
        raise StudyThreadError("INVALID_RESPONSE", "选项 key 不能重复。", 422)
    return tuple(keys)


def selection_answer_text(instrument: Any, keys: tuple[str, ...]) -> str:
    """The stored answer text for a selection, in the question's option order."""

    texts = instrument.option_texts()
    return "\n".join(
        texts[option.key] for option in instrument.options if option.key in set(keys)
    )


def _judged_judgement(
    result: answer_service.AnswerResult, *, hint_used: bool
) -> dict[str, Any]:
    """Project the one Attempt the answer owner wrote into the stored verdict."""

    judged = result.result in JUDGED_RESULTS
    return {
        "result": result.result,
        "source": "app_judged",
        "reason": None if judged else "criterion_could_not_evaluate_submission",
        "capabilityStatus": "verified" if judged else "unverified",
        "attemptId": result.attempt_id,
        "weaknessItemId": result.weakness_item_id,
        "weaknessEvidence": result.weakness_evidence,
        "missingPoints": list(result.missing_points),
        "errorReason": result.error_reason,
        "hintUsed": bool(hint_used),
    }


def not_judged_judgement(reason: str) -> dict[str, Any]:
    """A recorded submission that no frozen standard could judge."""

    return {
        "result": "unknown",
        "source": "not_judged",
        "reason": reason,
        "capabilityStatus": "unverified",
        "attemptId": None,
        "weaknessItemId": None,
        "weaknessEvidence": None,
        "missingPoints": [],
        "errorReason": "",
    }


def judge_bound_answer(
    conn: sqlite3.Connection,
    *,
    challenge: sqlite3.Row,
    question_id: str,
    answer_text: str | None,
    instrument: Any,
    selected_keys: tuple[str, ...] | None,
    hint_used: bool,
    timestamp: str,
) -> dict[str, Any]:
    """Judge one bound submission through the existing Answer owner.

    This runs inside the submit transaction: the single Attempt, the weakness
    evidence and the hint-dependency record either all commit with the answer or
    all roll back. A question that moved, a stale frozen option set or a question
    without a usable criterion is reported as ``not_judged`` with the owner's own
    reason instead of inventing a score.
    """

    payload: dict[str, Any] = {
        "source": "study_thread",
        "challengeId": str(challenge["id"]),
        "promptId": str(challenge["prompt_id"]),
        "questionId": question_id,
    }
    # The frozen binding is authoritative: if the stored question now describes a
    # different instrument (options edited, type changed, question replaced), the
    # shown instrument cannot be judged against it.
    stored_question = get_question(conn, question_id)
    if stored_question is None:
        return not_judged_judgement("question_not_found")
    if choice_instrument(stored_question) != instrument:
        return not_judged_judgement("practice_binding_does_not_match_question")
    try:
        if instrument is not None and selected_keys is not None:
            payload["selectedOptionKeys"] = list(selected_keys)
            result = answer_service.submit_answer_in_connection(
                conn,
                question_id,
                "",
                answer_payload=payload,
                timestamp=timestamp,
                idempotency_key=f"study-thread:{challenge['id']}",
                hint_used=hint_used,
                choice_selection=answer_service.ChoiceSelection(
                    selected_keys=selected_keys,
                    binding=instrument,
                    artifact_id=str(challenge["id"]),
                    revision=1,
                    component_id=str(challenge["prompt_id"]),
                ),
            )
        else:
            result = answer_service.submit_answer_in_connection(
                conn,
                question_id,
                answer_text or "",
                answer_payload=payload,
                timestamp=timestamp,
                idempotency_key=f"study-thread:{challenge['id']}",
                hint_used=hint_used,
            )
    except answer_service.ChoiceEvidenceRefused as exc:
        # The stored option set no longer describes the question (edited/replaced)
        # or the question lost its closed criterion. Refusing keeps yesterday's
        # display from being judged against today's answer set.
        return not_judged_judgement(exc.code)
    except LearnerTextContractError:
        return not_judged_judgement("question_has_no_text_contract")
    except answer_service.AnswerIdempotencyConflict:
        return not_judged_judgement("idempotency_conflict")
    except answer_service.InvalidObservationSubmission:
        return not_judged_judgement("invalid_submission")
    except ValueError:
        # ``require_answerable_question`` refuses a superseded unit/question.
        return not_judged_judgement("question_not_answerable")

    if result is None:
        return not_judged_judgement("question_not_found")
    release_projection_service.record_answer_for_release_in_connection(
        conn,
        result.attempt_id,
        hint_used=hint_used,
        review_card_id=None,
        replayed=result.replayed,
    )
    return _judged_judgement(result, hint_used=hint_used)
