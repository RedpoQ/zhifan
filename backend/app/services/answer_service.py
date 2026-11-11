"""Answer judging and weakness recording service."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage.history import require_answerable_question, is_self_checked_task, ensure_instrument_snapshot, observation_context, learner_observation

from app.storage import (
    connection,
    find_weakness_item_for_question,
    get_answer_attempt_idempotency,
    get_learning_unit,
    get_question,
    insert_answer_attempt,
    insert_answer_attempt_idempotency,
    insert_weakness_item,
    update_weakness_review_status,
    update_weakness_item,
)
from app.models.question_delivery import (
    is_self_contained_text_judgment,
    require_learner_text_contract,
)
from app.services.retrieval_contract import DELIVERY_FACTS


@dataclass(slots=True)
class JudgmentResult:
    result: str  # correct | partial | wrong | unknown
    missing_points: list[str]
    error_reason: str
    evaluation: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AnswerResult:
    attempt_id: str
    result: str
    missing_points: list[str]
    error_reason: str
    weakness_item_id: str | None
    evaluation: dict[str, Any] = field(default_factory=dict)
    observation: dict[str, Any] = field(default_factory=dict)
    # True when an idempotency key matched a committed submission and nothing was
    # written. Callers use it to skip the side effects of a fresh submission.
    replayed: bool = False


class InvalidObservationSubmission(ValueError):
    pass


class AnswerIdempotencyConflict(ValueError):
    """One idempotency key was reused for a different submission."""


def submission_fingerprint(
    answer: str,
    answer_payload: dict[str, Any],
    action: str = "answer",
) -> str:
    """Canonical fingerprint of one answer submission.

    Only the three client-supplied fields that decide what the Attempt means
    participate: the answer text, the structured payload, and the action
    (omitted when it is the default ``answer``). ``question_id`` is not included
    because it is already the first half of the idempotency key's scope, and
    server-derived values (timestamp, attempt id, question revision) are not
    included because an identical retry recomputes them differently. Keys are
    sorted and separators are fixed so the same request always hashes the same;
    the review-validation path shares this function so both answer paths agree on
    what "the same submission" means.
    """
    canonical = json.dumps(
        {
            "answer": answer.strip(),
            "answerPayload": answer_payload,
            **({"action": action} if action != "answer" else {}),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _judge_answer(
    user_answer: str,
    standard_answer: str,
    *,
    short_standard_is_judgeable: bool = False,
) -> JudgmentResult:
    """规则法判定用户答案。"""
    user = user_answer.strip()
    standard = standard_answer.strip()

    if not user:
        return JudgmentResult(
            result="unknown",
            missing_points=["用户未作答"],
            error_reason="用户表示不知道或未作答。",
            evaluation={"interactionMode": "text", "matchedAnswers": []},
        )

    if user == standard:
        return JudgmentResult(
            result="correct",
            missing_points=[],
            error_reason="",
            evaluation={
                "interactionMode": "text",
                "matchedAnswers": [standard],
                "expectedAnswers": [standard],
                "matchRatio": 1.0,
            },
        )

    key_phrases = [
        s.strip()
        for s in re.split(r"[，。；、\n]+", standard)
        if len(s.strip()) > 3
    ]

    if not key_phrases:
        if short_standard_is_judgeable:
            return JudgmentResult(
                result="wrong",
                missing_points=["答案未覆盖标准要点中的关键内容。"],
                error_reason="答案未覆盖标准要点中的关键内容。",
                evaluation={
                    "interactionMode": "text",
                    "matchedAnswers": [],
                    "expectedAnswers": [standard],
                    "matchRatio": 0.0,
                },
            )
        return JudgmentResult(
            result="unknown",
            missing_points=["标准答案过短，无法有效判定"],
            error_reason="无法基于当前标准答案进行有效判定。",
            evaluation={"interactionMode": "text", "matchedAnswers": []},
        )

    matched = []
    unmatched = []
    for phrase in key_phrases:
        snippet = phrase[: min(15, len(phrase))]
        if snippet in user:
            matched.append(phrase)
        else:
            unmatched.append(phrase)

    match_ratio = len(matched) / len(key_phrases)
    evaluation = {
        "interactionMode": "text",
        "matchedAnswers": matched,
        "expectedAnswers": key_phrases,
        "matchRatio": match_ratio,
    }

    if match_ratio >= 0.5:
        return JudgmentResult("correct", [], "", evaluation)

    missing_points = [f"缺少对「{p[:30]}」的说明" for p in unmatched[:3]] if unmatched else []
    if match_ratio > 0:
        return JudgmentResult(
            "partial",
            missing_points,
            "答案部分正确，但有关键内容遗漏。",
            evaluation,
        )

    return JudgmentResult(
        "wrong",
        missing_points if missing_points else ["答案与标准要点不符"],
        "答案未覆盖标准要点中的关键内容。",
        evaluation,
    )


def _json_loads(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return fallback


def _payload_to_user_answer(answer_payload: dict[str, Any], fallback_answer: str) -> str:
    if isinstance(answer_payload.get("text"), str):
        return answer_payload["text"]
    return fallback_answer


def _judge_persisted_text_answer(
    *,
    user_answer: str,
    answer_payload: dict[str, Any],
    question_row: Any,
) -> JudgmentResult:
    contract = require_learner_text_contract(question_row)
    if (
        is_self_checked_task(question_row)
        or not is_self_contained_text_judgment(question_row)
        or contract.standard_answer != str(question_row['answer']).strip()
    ):
        # A delivery contract or an exact-looking reference is not a semantic
        # scoring contract. Legacy choice labels also deliver free text;
        # hidden option mappings must not replace the visible binary criterion.
        return JudgmentResult('unknown', [], '')

    # Never map payload keys, booleans, or Chunk IDs back to persisted option
    # data.  Those fields remain historical Attempt data only; correctness
    # always comes from independently supplied text and the shared contract.
    return _judge_answer(
        user_answer,
        contract.standard_answer,
        short_standard_is_judgeable=True,
    )


def _replay_answer_attempt(
    conn: Any,
    *,
    question_id: str,
    question_row: Any,
    idempotency_key: str,
    fingerprint: str,
    sync_weakness: bool,
) -> AnswerResult | None:
    """The original result for an already-committed key, or ``None`` if unused.

    Same key + same fingerprint rebuilds the response from the stored Attempt, so
    the caller gets the first response back rather than a second Attempt. Same
    key + different fingerprint is a conflict: one key names one submission.
    """
    existing = get_answer_attempt_idempotency(
        conn,
        question_id=question_id,
        idempotency_key=idempotency_key,
    )
    if existing is None:
        return None
    if str(existing["request_fingerprint"]) != fingerprint:
        raise AnswerIdempotencyConflict("同一幂等键不能用于不同的作答内容。")

    context = _json_loads(existing["observation_context_json"], {})
    result = str(existing["result"])
    weakness_item_id = None
    if sync_weakness and context.get("observationKind") == "performance" and result in {"wrong", "partial"}:
        # The first submission either found or created the question's single
        # weakness item; re-reading it reproduces that field without writing.
        learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])
        existing_weakness = find_weakness_item_for_question(
            conn,
            document_id=learning_unit_row["document_id"] if learning_unit_row else "",
            learning_unit_id=question_row["learning_unit_id"],
            question_id=question_id,
        )
        weakness_item_id = existing_weakness["id"] if existing_weakness is not None else None

    missing_points = _json_loads(existing["missing_points_json"], [])
    evaluation = _json_loads(existing["evaluation_json"], {})
    return AnswerResult(
        attempt_id=str(existing["attempt_id"]),
        result=result,
        missing_points=[str(item) for item in missing_points],
        error_reason=str(existing["error_reason"] or ""),
        weakness_item_id=weakness_item_id,
        evaluation=evaluation if isinstance(evaluation, dict) else {},
        observation=learner_observation(context),
        replayed=True,
    )


def submit_answer_in_connection(
    conn: Any,
    question_id: str,
    user_answer: str = "",
    *,
    answer_payload: dict[str, Any] | None = None,
    timestamp: str | None = None,
    attempt_id: str | None = None,
    sync_weakness: bool = True,
    action: str = "answer",
    provenance: str = "answer_api",
    idempotency_key: str | None = None,
) -> AnswerResult | None:
    """Create an AnswerAttempt using an existing caller-owned transaction.

    This writes Attempt and WeaknessItem facts only. It never writes review
    tasks: reopening a validated ReviewTask is a Review-domain decision applied
    by the caller through review_task_service, in this same transaction.

    Review validation owns a specific WeaknessItem through its ReviewTask, so
    it disables the ordinary question-wide weakness synchronization.

    ``idempotency_key`` is opt-in per caller: when given, the Attempt and the
    key's mapping (``answer_attempt_idempotency``) are written here, in the
    caller's transaction, and a repeat of the same key + fingerprint reads the
    committed Attempt back instead of creating a second one. Callers that own
    their own retry index (recall, review validation) pass no key and keep their
    existing behaviour.
    """
    payload = answer_payload or {}
    question_row = get_question(conn, question_id)
    if question_row is None:
        return None
    fingerprint = submission_fingerprint(user_answer, payload, action)
    if idempotency_key is not None:
        # Replay is a read of an already-committed fact: it runs before the
        # answerability check so a retry still gets its original result after the
        # unit was superseded, and it writes nothing (Evidence stays recomputed
        # from answer_attempts by the learning-semantics services).
        replayed = _replay_answer_attempt(
            conn,
            question_id=question_id,
            question_row=question_row,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
            sync_weakness=sync_weakness,
        )
        if replayed is not None:
            return replayed
    require_answerable_question(conn, question_id)
    learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])

    interaction_mode = str(question_row["interaction_mode"] or "text")
    contract = require_learner_text_contract(question_row)
    recall = is_self_checked_task(question_row)
    open_answer = (
        recall
        or not is_self_contained_text_judgment(question_row)
        or contract.standard_answer != str(question_row['answer']).strip()
    )
    normalized_user_answer = (payload.get('text', user_answer) if recall
                              else _payload_to_user_answer(payload, user_answer))
    if not isinstance(normalized_user_answer, str):
        raise InvalidObservationSubmission('回答必须是文本。')
    if action not in {"answer", "skip"}:
        raise InvalidObservationSubmission("不支持的作答动作。")
    if action == "answer" and not normalized_user_answer.strip():
        raise InvalidObservationSubmission("答案不能为空；跳过请使用明确的跳过动作。")
    if action == "skip" and (user_answer.strip() or payload):
        raise InvalidObservationSubmission("跳过动作不能同时提交答案。")
    judgment = JudgmentResult("unknown", [], "") if action == "skip" else _judge_persisted_text_answer(
        user_answer=normalized_user_answer,
        answer_payload=payload,
        question_row=question_row,
    )

    resolved_timestamp = timestamp or datetime.now(UTC).isoformat(timespec="seconds")
    resolved_attempt_id = attempt_id or f"attempt-{uuid.uuid4().hex[:12]}"
    source_refs = _json_loads(question_row["source_refs_json"], [])
    evaluation = judgment.evaluation or {}
    if judgment.result != "unknown" and "rubric" not in evaluation:
        question_evaluation = _json_loads(question_row["evaluation_json"], {})
        if isinstance(question_evaluation, dict) and question_evaluation.get("rubric"):
            evaluation["rubric"] = question_evaluation["rubric"]

    snapshot = ensure_instrument_snapshot(conn, question_row)
    # Prior legacy records do not prove the old delivery. A captured submission
    # on this exact immutable instrument supports only same-instrument familiarity.
    prior_contexts = conn.execute("SELECT observation_context_json FROM answer_attempts WHERE question_id = ?", (question_id,)).fetchall()
    familiar = any(
        (prior := _json_loads(row[0], {})).get("observationKind") == "performance"
        and prior.get("legacyReconstruction") is False
        for row in prior_contexts
    )
    context = observation_context(snapshot, legacy=False, familiar=familiar)
    context["deliveredInstrument"] = {"stem": contract.stem, "mode": contract.interaction_mode, "visibleOptions": []}
    # These facts describe this server's instrument delivery only. Other app
    # surfaces, prior feedback, and external assistance remain unobserved.
    snapshot_criterion = snapshot.get("evaluationCriterion")
    task = snapshot_criterion.get("retrievalTask") if isinstance(snapshot_criterion, dict) else None
    if isinstance(task, dict) and task.get("prompt") == contract.stem:
        context["appDeliveryFacts"] = dict(DELIVERY_FACTS)
    context["rawSubmission"] = {"answer": user_answer, "answerPayload": payload, "action": action}
    context["evaluationCriterion"] = {"identity": "text_contract_match", "rubric": evaluation.get("rubric"),
                                     "standardTextAnswerUsed": contract.standard_answer,
                                     "limitations": ["deterministic_text_match_only"]}
    context["provenance"] = provenance
    context["scorerRan"] = action == "answer"
    context["performanceResult"] = judgment.result if judgment.result != "unknown" else None
    if action == "skip":
        context["observationKind"] = "skip"
        context["criterionApplicable"] = False
        context["scorer"] = {"identity": None, "version": None}
        context["evaluationCriterion"] = "not_applicable"
    elif judgment.result == "unknown":
        context["observationKind"] = "unknown"
        context["criterionApplicable"] = False
        context["limitations"].append("criterion_could_not_evaluate_submission")
    if judgment.result == "unknown":
        # Compatibility sentinel only; there is no performance result/failure.
        judgment.missing_points = []
        judgment.error_reason = ""
        evaluation = {}
    if open_answer and action == 'answer':
        context['scorerRan'] = False
        context['scorer'] = {'identity': None, 'version': None}
        context['evaluationCriterion'] = (
            'not_applicable_open_recall' if recall else 'not_applicable_open_answer'
        )
        context['limitations'] = [
            'open_recall_not_semantically_evaluated' if recall else 'open_answer_not_semantically_evaluated',
            'no_independence_measurement',
        ]
    insert_answer_attempt(
        conn,
        id=resolved_attempt_id,
        question_id=question_id,
        interaction_mode=interaction_mode,
        user_answer=normalized_user_answer,
        answer_payload_json=json.dumps(payload, ensure_ascii=False),
        result=judgment.result,
        missing_points_json=json.dumps(judgment.missing_points, ensure_ascii=False),
        error_reason=judgment.error_reason,
        evaluation_json=json.dumps(evaluation, ensure_ascii=False),
        source_refs_json=json.dumps(source_refs, ensure_ascii=False),
        created_at=resolved_timestamp,
        observation_context_json=json.dumps(context, ensure_ascii=False),
    )
    if idempotency_key is not None:
        # Same transaction as the Attempt: if this insert fails (duplicate key,
        # foreign key, guard trigger) the Attempt rolls back with it, so no
        # orphan Attempt can exist without its retry mapping.
        insert_answer_attempt_idempotency(
            conn,
            question_id=question_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            attempt_id=resolved_attempt_id,
            created_at=resolved_timestamp,
        )

    weakness_item_id = None
    if sync_weakness and context["observationKind"] == "performance" and judgment.result in {"wrong", "partial"}:
        lu_id = question_row["learning_unit_id"]
        doc_id = learning_unit_row["document_id"] if learning_unit_row else ""
        missing_point = judgment.missing_points[0] if judgment.missing_points else ""
        source_refs_json = json.dumps(source_refs, ensure_ascii=False)
        existing_weakness = find_weakness_item_for_question(
            conn,
            document_id=doc_id,
            learning_unit_id=lu_id,
            question_id=question_id,
        )

        if existing_weakness is None and judgment.result in ("wrong", "partial"):
            weakness_item_id = f"weakness-{uuid.uuid4().hex[:12]}"
            insert_weakness_item(
                conn,
                id=weakness_item_id,
                document_id=doc_id,
                learning_unit_id=lu_id,
                question_id=question_id,
                attempt_id=resolved_attempt_id,
                concept=question_row["stem"][:100],
                missing_point=missing_point,
                error_reason=judgment.error_reason,
                source_refs_json=source_refs_json,
                review_status="pending",
                created_at=resolved_timestamp,
                updated_at=resolved_timestamp,
            )
        elif existing_weakness is not None:
            weakness_item_id = existing_weakness["id"]
            update_weakness_item(
                conn,
                id=weakness_item_id,
                attempt_id=resolved_attempt_id,
                missing_point=missing_point,
                error_reason=judgment.error_reason,
                source_refs_json=source_refs_json,
                updated_at=resolved_timestamp,
            )
            update_weakness_review_status(
                conn,
                weakness_item_id=weakness_item_id,
                review_status="pending",
                updated_at=resolved_timestamp,
            )

    return AnswerResult(
        attempt_id=resolved_attempt_id,
        result=judgment.result,
        missing_points=judgment.missing_points,
        error_reason=judgment.error_reason,
        weakness_item_id=weakness_item_id,
        evaluation=evaluation,
        observation=learner_observation(context),
    )


def submit_answer(
    question_id: str,
    user_answer: str = "",
    *,
    db_path: Path | str,
    answer_payload: dict[str, Any] | None = None,
    action: str = "answer",
    idempotency_key: str | None = None,
) -> AnswerResult | None:
    """Submit an answer and atomically create/update weakness evidence."""
    resolved_db_path = Path(db_path)
    with connection(resolved_db_path) as conn:
        try:
            # Acquire the SQLite write reservation before reading. Otherwise a
            # concurrent validation replay can reserve the database between
            # this read and the first write, causing an immediate lock-upgrade
            # failure instead of waiting for the other writer.
            conn.execute("BEGIN IMMEDIATE;")
            result = submit_answer_in_connection(
                conn,
                question_id,
                user_answer,
                answer_payload=answer_payload,
                action=action,
                idempotency_key=idempotency_key,
            )
            if result is None:
                conn.rollback()
                return None
            if result.replayed:
                # A retry of a committed submission: the first call already put
                # this evidence into the review task. Re-syncing would rewrite
                # Review-domain state from a stale retry.
                conn.commit()
                return result
            # ReviewTask V1 is one-to-one with the WeaknessItem and presents
            # that item's current reason/source refs, so new evidence must
            # reach the task inside this transaction. The decision to reopen a
            # previously validated task belongs to the Review domain.
            from app.services import review_task_service

            review_task_service.sync_review_task_evidence_in_connection(
                conn,
                weakness_item_id=result.weakness_item_id,
                attempt_id=result.attempt_id,
                observed_result=result.result,
            )
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
