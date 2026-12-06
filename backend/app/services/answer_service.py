"""Answer judging and weakness recording service."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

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
    list_questions,
    update_weakness_review_status,
    update_weakness_item,
)
from app.models.answer_submission import (
    EVIDENCE_FAILED_CRITERION,
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_ERROR_REASON,
    HINT_DEPENDENCY_MISSING_POINT,
    AnswerIdempotencyConflict as AnswerIdempotencyConflict,
    submission_fingerprint as submission_fingerprint,
)
from app.models.question_delivery import (
    LearnerTextContractError,
    is_self_contained_text_judgment,
    require_learner_text_contract,
)
from app.models.choice_criterion import (
    CLOSED_CHOICE_TEXT_NOT_AN_OPTION,
    CRITERION_IDENTITY,
    CRITERION_VERSION,
    ChoiceCriterion,
    ChoiceInstrument,
    choice_criterion,
    choice_instrument,
    judge_choice_selection,
    judge_typed_option_text,
)
from app.models.question_types import MULTIPLE_CHOICE, SINGLE_CHOICE, normalize_question_type
from app.services.release_projection_service import (
    ReleaseReviewCardError as ReleaseReviewCardError,
    record_answer_for_release_in_connection,
)
from app.services.retrieval_contract import DELIVERY_FACTS, evaluate_text
from app.services.frozen_retrieval import (
    RETRIEVAL_CRITERION_IDENTITY,
    RETRIEVAL_MISMATCH_MISSING_POINT,
    RETRIEVAL_MISMATCH_REASON,
    frozen_retrieval_criterion,
    retrieval_evaluation,
)
from app.services.due_review_submission import ReviewCardPreflight, review_card_allows_question_in_connection
from app.services.weakness_write_service import (
    UNIT_SCOPED,
    weakness_scope,
    write_failed_criterion_weakness,
)

#: Question types whose answer space *is* the stored option set. A typed answer
#: to one of them can only settle which declared option it names, so it is judged
#: by the closed-option owner and never by text similarity (#523).
CLOSED_CHOICE_TEXT_TYPES = frozenset({SINGLE_CHOICE, MULTIPLE_CHOICE})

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
    # Which weakness evidence class this submission produced, if any:
    # ``failed_criterion`` (the criterion said wrong/partial) or
    # ``hint_dependency`` (a hint was used, and that is what was recorded).
    # ``None`` means no weakness row belongs to this submission.
    weakness_evidence: str | None = None


class HintDependencyWrite(NamedTuple):
    """What the hint-dependency writer actually did with the question's row."""

    weakness_item_id: str
    #: ``hint_dependency`` when this call wrote/refreshed the hint row, or
    #: ``preserved_failed_criterion`` when an existing failure weakness was left
    #: untouched (its evidence stays the stronger, original statement).
    evidence: str


@dataclass(frozen=True, slots=True)
class ChoiceSelection:
    """Option keys a learner picked, as resolved from one stored practice card.

    The caller (``artifact_service``, which owns the stored card) has already
    checked that the submission refers to the current artifact revision and that
    the keys name options of the card's stored binding. This entry does **not**
    take that on faith either: it re-derives the criterion from the Question row
    and refuses when the binding no longer describes the question.

    There is deliberately no ``selected_indices`` field. An index means "the n-th
    option this client rendered", which the server cannot check; only the
    question's own option keys can be compared with the criterion.
    """

    selected_keys: tuple[str, ...]
    binding: ChoiceInstrument
    artifact_id: str
    revision: int
    component_id: str


class ResolvedChoice(NamedTuple):
    """A judged key selection plus the answer text it stands for."""

    judgment: JudgmentResult
    stored_answer: str
    criterion: ChoiceCriterion


class InvalidObservationSubmission(ValueError):
    pass


class ChoiceEvidenceRefused(ValueError):
    """A key selection cannot be judged against this question; nothing is written.

    ``code`` is a stable reason the caller reports instead of inventing a verdict
    (for example ``practice_binding_does_not_match_question``). Refusing is not a
    failure of the request: the observation of the submission is already
    committed, and a hint used with a refused selection is recorded as its own
    evidence class by :func:`record_hint_only_evidence`.
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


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


def _judge_closed_choice_text(
    criterion: ChoiceCriterion, user_answer: str
) -> JudgmentResult:
    """Judge a typed answer against the question's own closed option set.

    The closed-option owner decides; this only states its verdict as an answer
    result, and turns "the text names no declared option" into a named abstention
    instead of a wrong answer.
    """

    verdict = judge_typed_option_text(criterion, user_answer)
    if verdict is None:
        return JudgmentResult(
            "unknown",
            [],
            CLOSED_CHOICE_TEXT_NOT_AN_OPTION,
            {"interactionMode": "text", "criterionResult": "no_declared_option_named"},
        )
    evaluation = dict(verdict.evaluation)
    # The verdict describes the closed instrument; this submission arrived as
    # typed text, which is what the Attempt's own evaluation must say.
    evaluation["interactionMode"] = "text"
    return JudgmentResult(
        verdict.result,
        list(verdict.missing_points),
        verdict.error_reason,
        evaluation,
    )


def _closed_choice_criterion(question_row: Any) -> ChoiceCriterion | None:
    """The closed option criterion a typed answer may name, or ``None``.

    Narrow on purpose: only the two choice types whose whole answer space is
    their option set. A judgment row keeps its visible binary criterion, and an
    evidence-tracing or recall row keeps asking for the learner's own text - for
    those, naming a hidden option text is not the interaction being asked for.
    """

    if is_self_checked_task(question_row):
        return None
    question_type = normalize_question_type(str(question_row["type"] or ""))
    if question_type not in CLOSED_CHOICE_TEXT_TYPES:
        return None
    return choice_criterion(question_row)


def _judge_persisted_text_answer(
    *,
    user_answer: str,
    answer_payload: dict[str, Any],
    question_row: Any,
) -> JudgmentResult:
    contract = require_learner_text_contract(question_row)
    closed_choice = _closed_choice_criterion(question_row)
    if closed_choice is not None:
        return _judge_closed_choice_text(closed_choice, user_answer)
    frozen = frozen_retrieval_criterion(question_row)
    if frozen is not None:
        # The frozen criterion *is* the standard: whole-text equality against the
        # exact accepted text, evaluated by the same owner the Evidence
        # interpreter re-derives from the sealed ObjectiveVersion. Phrase matching
        # (``_judge_answer``) is deliberately not used here: a 0.5 match ratio is
        # not a frozen criterion and would invent a verdict the contract lacks.
        outcome = evaluate_text(user_answer, frozen)
        if outcome == "satisfied":
            return JudgmentResult("correct", [], "", retrieval_evaluation("satisfied"))
        if outcome == "not_met":
            return JudgmentResult(
                "wrong",
                [RETRIEVAL_MISMATCH_MISSING_POINT],
                RETRIEVAL_MISMATCH_REASON,
                retrieval_evaluation("not_met"),
            )
        return JudgmentResult("unknown", [], "", retrieval_evaluation("unjudgeable"))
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


def _resolve_choice_selection(
    question_row: Any, selection: ChoiceSelection
) -> ResolvedChoice:
    """Judge a verified key selection against the question's closed option set.

    Three different failures stay different:

    * a question without a closed option set (a text question, a recall task) is
      refused with ``question_has_no_closed_option_set``;
    * a stored card binding that no longer describes the question (the persisted
      options changed, or the metadata was hand-written) is refused with
      ``practice_binding_does_not_match_question`` - a stale instrument cannot
      produce a verdict about the current one;
    * a selection that is empty, repeated, or names a key the question does not
      declare is a malformed submission, not a learner's wrong answer.
    """

    if is_self_checked_task(question_row):
        raise ChoiceEvidenceRefused("question_has_no_closed_option_set")
    criterion = choice_criterion(question_row)
    if criterion is None:
        raise ChoiceEvidenceRefused("question_has_no_closed_option_set")
    if choice_instrument(question_row) != selection.binding:
        raise ChoiceEvidenceRefused("practice_binding_does_not_match_question")

    keys = tuple(str(key).strip() for key in selection.selected_keys)
    if not keys or any(not key for key in keys):
        raise InvalidObservationSubmission("选项 key 不能为空。")
    if len(set(keys)) != len(keys):
        raise InvalidObservationSubmission("选项 key 不能重复。")
    if not set(keys) <= criterion.instrument.keys:
        raise InvalidObservationSubmission("选项 key 不属于这道题声明的选项。")
    if criterion.instrument.allows_multiple:
        if not keys:
            raise InvalidObservationSubmission("多选至少需要一个选项。")
    elif len(keys) != 1:
        raise InvalidObservationSubmission("单选、判断与依据题只能选择一个选项。")

    verdict = judge_choice_selection(criterion, keys)
    selected = frozenset(keys)
    # The stored answer text is derived in the question's own option order, not
    # in the order the client listed its picks.
    stored_answer = "\n".join(
        option.text for option in criterion.instrument.options if option.key in selected
    )
    return ResolvedChoice(
        judgment=JudgmentResult(
            result=verdict.result,
            missing_points=list(verdict.missing_points),
            error_reason=verdict.error_reason,
            evaluation=dict(verdict.evaluation),
        ),
        stored_answer=stored_answer,
        criterion=criterion,
    )


def _replay_answer_attempt(
    conn: Any,
    *,
    question_id: str,
    question_row: Any,
    idempotency_key: str,
    fingerprint: str,
    sync_weakness: bool,
    hint_used: bool = False,
    review_context: dict[str, Any] | None = None,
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
    weakness_evidence = None
    learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])
    existing_weakness = find_weakness_item_for_question(
        conn,
        document_id=learning_unit_row["document_id"] if learning_unit_row else "",
        learning_unit_id=question_row["learning_unit_id"],
        question_id=question_id,
    )
    if sync_weakness and context.get("observationKind") == "performance" and result in {"wrong", "partial"}:
        # The first submission either found or created the question's single
        # weakness item; re-reading it reproduces that field without writing.
        if existing_weakness is not None:
            weakness_item_id = str(existing_weakness["id"])
            weakness_evidence = _evidence_of(existing_weakness)

    if sync_weakness and hint_used and weakness_item_id is None and existing_weakness is not None:
        # The first submission recorded hint evidence in the same transaction as
        # this Attempt; reading it back keeps a retry a pure read.
        weakness_item_id = str(existing_weakness["id"])
        weakness_evidence = _evidence_of(existing_weakness)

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
        weakness_evidence=weakness_evidence,
    )


def _delivered_instrument(*, contract: Any, resolved_choice: ResolvedChoice | None) -> dict[str, Any]:
    """What this submission's instrument showed, stated without correctness.

    A typed text answer is delivered as text with no options. A verified card
    selection was delivered as that card's option set, so the option texts are
    named here; they carry no correctness marking, exactly like the card itself.
    """
    if resolved_choice is None:
        return {"stem": contract.stem, "mode": contract.interaction_mode, "visibleOptions": []}
    instrument = resolved_choice.criterion.instrument
    return {
        "stem": contract.stem,
        "mode": instrument.interaction_mode,
        "visibleOptions": [
            {"key": option.key, "text": option.text} for option in instrument.options
        ],
    }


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
    hint_used: bool = False,
    choice_selection: ChoiceSelection | None = None,
    review_context: dict[str, Any] | None = None,
    review_preflight: ReviewCardPreflight | None = None,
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

    ``hint_used`` states that the learner looked at a hint before answering.
    When this submission did not already produce a failure weakness, that fact
    becomes its own WeaknessItem (see
    :func:`record_hint_dependency_weakness_in_connection`). The Attempt's
    performance result is untouched: reading a hint is not an answer failure.

    ``choice_selection`` is the closed-option path: the caller resolved the keys a
    learner picked from one stored practice card, and this entry judges them
    against the question's own option set (see :func:`_resolve_choice_selection`).
    It is a separate argument on purpose - client text and bare option indices
    never become the criterion, and the answer payload's ``text``/``optionIndex``
    fields keep being historical data only.
    """
    payload = answer_payload or {}
    question_row = get_question(conn, question_id)
    if question_row is None:
        return None
    # ``hint_used`` participates: a hint-assisted submission is different
    # evidence from an independent one, so it must not replay as the same key.
    fingerprint = submission_fingerprint(user_answer, payload, action, hint_used, review_context)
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
            hint_used=hint_used,
        )
        if replayed is not None:
            return replayed
    if review_preflight is not None:
        # Pre-write guard: no Attempt, Weakness, FSRS rating or retry row exists yet.
        if not review_card_allows_question_in_connection(
            conn, review_preflight.card_id, question_id, is_locally_judgeable_question,
            expected_due_at=review_preflight.expected_due_at, now=review_preflight.now,
        ):
            raise ReleaseReviewCardError("这张到期卡当前不能作答这道题。")
    require_answerable_question(conn, question_id)
    learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])

    interaction_mode = str(question_row["interaction_mode"] or "text")
    contract = require_learner_text_contract(question_row)
    recall = is_self_checked_task(question_row)
    closed_choice = _closed_choice_criterion(question_row)
    resolved_choice: ResolvedChoice | None = None
    # The frozen whole-text instrument is the one open-looking shape that does have
    # a standard, so it must not inherit the open-answer contract.
    frozen_retrieval = frozen_retrieval_criterion(question_row)
    if choice_selection is not None:
        if action != "answer":
            raise InvalidObservationSubmission("选择作答只支持 answer 动作。")
        resolved_choice = _resolve_choice_selection(question_row, choice_selection)
        normalized_user_answer = resolved_choice.stored_answer
        open_answer = False
    else:
        normalized_user_answer = (payload.get('text', user_answer) if recall
                                  else _payload_to_user_answer(payload, user_answer))
        open_answer = frozen_retrieval is None and closed_choice is None and (
            recall
            or not is_self_contained_text_judgment(question_row)
            or contract.standard_answer != str(question_row['answer']).strip()
        )
    if not isinstance(normalized_user_answer, str):
        raise InvalidObservationSubmission('回答必须是文本。')
    if action not in {"answer", "skip"}:
        raise InvalidObservationSubmission("不支持的作答动作。")
    if action == "answer" and not normalized_user_answer.strip():
        raise InvalidObservationSubmission("答案不能为空；跳过请使用明确的跳过动作。")
    if action == "skip" and (user_answer.strip() or payload):
        raise InvalidObservationSubmission("跳过动作不能同时提交答案。")
    if action == "skip":
        judgment = JudgmentResult("unknown", [], "")
    elif resolved_choice is not None:
        judgment = resolved_choice.judgment
    else:
        judgment = _judge_persisted_text_answer(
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
    context["deliveredInstrument"] = _delivered_instrument(
        contract=contract,
        resolved_choice=resolved_choice,
    )
    # These facts describe this server's instrument delivery only. Other app
    # surfaces, prior feedback, and external assistance remain unobserved.
    snapshot_criterion = snapshot.get("evaluationCriterion")
    task = snapshot_criterion.get("retrievalTask") if isinstance(snapshot_criterion, dict) else None
    if isinstance(task, dict) and task.get("prompt") == contract.stem:
        facts = dict(DELIVERY_FACTS)
        if hint_used:
            # A hint-assisted submission did not happen under the frozen
            # condition, so the delivery facts must say so. Leaving "none" here
            # would let a hinted success be read as independent support; the
            # interpreter then marks the condition mismatched and the record stays
            # unjudgeable instead of becoming Evidence.
            facts["assistance"] = "hint"
        context["appDeliveryFacts"] = facts
    context["rawSubmission"] = {"answer": user_answer, "answerPayload": payload, "action": action}
    if review_context is not None:
        # Persisted so hint replay recomputes the same fingerprint.
        context["reviewContext"] = review_context
    if resolved_choice is not None:
        # The selection is recorded as its own fact: which keys this card's verified
        # option set received. No correct key is stored here.
        context["choiceSelection"] = {
            "criterion": CRITERION_IDENTITY,
            "criterionVersion": CRITERION_VERSION,
            "artifactId": choice_selection.artifact_id,
            "revision": choice_selection.revision,
            "componentId": choice_selection.component_id,
            "selectedOptionKeys": list(choice_selection.selected_keys),
            "selectedOptionTexts": normalized_user_answer.splitlines(),
        }
        context["evaluationCriterion"] = {
            "identity": CRITERION_IDENTITY,
            "version": CRITERION_VERSION,
            "limitations": ["closed_option_set_only", "selection_is_a_client_claim"],
        }
        context["scorer"] = {"identity": CRITERION_IDENTITY, "version": CRITERION_VERSION}
        # The text-criterion limitations do not describe this observation: no text
        # similarity was compared, and the selection set is a closed option set.
        context["limitations"] = [
            "closed_option_set_only",
            "selection_is_a_client_claim",
            "no_independence_measurement",
        ]
    else:
        # The delivery facts just written above are only meaningful if the Attempt
        # also states which criterion consumed them.
        if frozen_retrieval is not None:
            context["evaluationCriterion"] = {
                "identity": RETRIEVAL_CRITERION_IDENTITY,
                "criterionType": "retrieval_text_set_v1",
                "limitations": ["exact_text_criterion_only", "no_independence_measurement"],
            }
        elif closed_choice is not None:
            # The delivery was text, but the criterion that consumed it is the
            # closed option set the typed answer named - not text similarity.
            context["evaluationCriterion"] = {
                "identity": CRITERION_IDENTITY,
                "version": CRITERION_VERSION,
                "standardTextAnswerUsed": contract.standard_answer,
                "limitations": [
                    "closed_option_set_only",
                    "typed_answer_names_one_declared_option",
                    "no_independence_measurement",
                ],
            }
            context["scorer"] = {"identity": CRITERION_IDENTITY, "version": CRITERION_VERSION}
        else:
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
        # A named abstention keeps the reason it states, so "answered but not
        # judgeable" stays distinguishable from "nothing was judged" (#523).
        judgment.missing_points = []
        if not judgment.error_reason:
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
    if (sync_weakness and weakness_scope(question_row) == UNIT_SCOPED
            and context["observationKind"] == "performance"
            and judgment.result in {"wrong", "partial"}):
        weakness_item_id = write_failed_criterion_weakness(
            conn, question_row=question_row, learning_unit_row=learning_unit_row,
            attempt_id=resolved_attempt_id, judgment=judgment, source_refs=source_refs,
            timestamp=resolved_timestamp,
        )

    # Hint dependency is its own weakness evidence class, recorded only when this
    # submission did not already produce a failure weakness (a real "wrong" is
    # the stronger, already-recorded statement). It never rewrites the Attempt's
    # performance result: using a hint is not an answer failure.
    weakness_evidence = EVIDENCE_FAILED_CRITERION if weakness_item_id is not None else None
    if (sync_weakness and weakness_scope(question_row) == UNIT_SCOPED
            and hint_used and weakness_item_id is None):
        hint_write = record_hint_dependency_weakness_in_connection(
            conn,
            question_id=question_id,
            attempt_id=resolved_attempt_id,
            timestamp=resolved_timestamp,
        )
        if hint_write is not None:
            weakness_item_id = hint_write.weakness_item_id
            weakness_evidence = hint_write.evidence

    return AnswerResult(
        attempt_id=resolved_attempt_id,
        result=judgment.result,
        missing_points=judgment.missing_points,
        error_reason=judgment.error_reason,
        weakness_item_id=weakness_item_id,
        evaluation=evaluation,
        observation=learner_observation(context),
        weakness_evidence=weakness_evidence,
    )


def _evidence_of(weakness_row: Any) -> str:
    """Which class an existing weakness row belongs to (read-only classification).

    The stored ``evidence_type`` wins when it is set. Rows written before
    migration 0019 keep ``NULL`` and are classified by the historical sentence
    rule, which is exactly what every reader did before the column existed: the
    fallback reads history instead of rewriting it.
    """
    recorded = _weakness_column(weakness_row, "evidence_type")
    if recorded in {EVIDENCE_FAILED_CRITERION, EVIDENCE_HINT_DEPENDENCY}:
        return str(recorded)
    if str(weakness_row["missing_point"] or "") == HINT_DEPENDENCY_MISSING_POINT:
        return EVIDENCE_HINT_DEPENDENCY
    return EVIDENCE_FAILED_CRITERION


def _weakness_column(weakness_row: Any, column: str) -> Any:
    """Read an optional column from a row that may predate it."""
    try:
        return weakness_row[column]
    except (IndexError, KeyError):
        return None


def record_hint_dependency_weakness_in_connection(
    conn: Any,
    *,
    question_id: str,
    attempt_id: str,
    timestamp: str,
) -> HintDependencyWrite | None:
    """Record "this point needed a hint" as a WeaknessItem, in the caller's txn.

    This is the *third* weakness evidence class next to "a criterion failed"
    (:func:`submit_answer_in_connection`) and "a validation moved review_status"
    (:mod:`review_validation_service`), so it lives here - in the same module and
    transaction as the Attempt it describes - instead of in a second writer.

    What it deliberately does not do:

    * it never writes or rewrites an Attempt; the Attempt's ``result`` stays the
      honest performance fact (including ``correct``);
    * it never claims a missing point the criterion did not measure: the texts
      name the *hint dependency* only;
    * **it never overwrites existing failure evidence.** A question has one
      WeaknessItem row, and when that row's ``missing_point`` / ``error_reason``
      came from a real failed criterion, those texts and their ``attempt_id`` are
      left exactly as they were - the older failure is the stronger statement and
      history is not rewritten. In that case only ``review_status`` is moved back
      to ``pending`` (it is queued to look at again) and the returned
      :class:`HintDependencyWrite` says ``evidence="preserved_failed_criterion"``;
    * it is idempotent per question: its own hint row is refreshed to point at the
      newest Attempt, so a retried submission cannot create a second row.
    """
    question_row = get_question(conn, question_id)
    if question_row is None:
        return None
    if weakness_scope(question_row) != UNIT_SCOPED:
        # NO_UNIT_SCOPE: this material-free Instrument owns no unit-scoped
        # WeaknessItem. The Attempt above is the whole record of the hint
        # dependency; no row is inserted with an invented LearningUnit.
        return None
    learning_unit_id = question_row["learning_unit_id"]
    learning_unit_row = get_learning_unit(conn, learning_unit_id)
    document_id = learning_unit_row["document_id"] if learning_unit_row else ""
    source_refs_json = str(question_row["source_refs_json"] or "[]")

    existing = find_weakness_item_for_question(
        conn,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        question_id=question_id,
    )
    if existing is not None:
        weakness_item_id = str(existing["id"])
        # The stored class (or, for a pre-0019 row, the historical sentence) decides
        # whether this row already carries a failure statement.
        keeps_failure_evidence = _evidence_of(existing) != EVIDENCE_HINT_DEPENDENCY
        if not keeps_failure_evidence:
            # Our own hint row: refresh it to the newest Attempt.
            update_weakness_item(
                conn,
                id=weakness_item_id,
                attempt_id=attempt_id,
                missing_point=HINT_DEPENDENCY_MISSING_POINT,
                error_reason=HINT_DEPENDENCY_ERROR_REASON,
                source_refs_json=source_refs_json,
                updated_at=timestamp,
                evidence_type=EVIDENCE_HINT_DEPENDENCY,
            )
        update_weakness_review_status(
            conn,
            weakness_item_id=weakness_item_id,
            review_status="pending",
            updated_at=timestamp,
        )
        return HintDependencyWrite(
            weakness_item_id=weakness_item_id,
            evidence="preserved_failed_criterion" if keeps_failure_evidence else EVIDENCE_HINT_DEPENDENCY,
        )

    weakness_item_id = f"weakness-{uuid.uuid4().hex[:12]}"
    insert_weakness_item(
        conn,
        id=weakness_item_id,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        question_id=question_id,
        attempt_id=attempt_id,
        concept=str(question_row["stem"])[:100],
        missing_point=HINT_DEPENDENCY_MISSING_POINT,
        error_reason=HINT_DEPENDENCY_ERROR_REASON,
        source_refs_json=source_refs_json,
        review_status="pending",
        created_at=timestamp,
        updated_at=timestamp,
        evidence_type=EVIDENCE_HINT_DEPENDENCY,
    )
    return HintDependencyWrite(weakness_item_id=weakness_item_id, evidence=EVIDENCE_HINT_DEPENDENCY)


#: Names the provenance of an Attempt whose only purpose is hint evidence.
HINT_ONLY_PROVENANCE = "hint_evidence_only"


def record_hint_only_evidence(
    question_id: str,
    user_answer: str = "",
    *,
    db_path: Path | str,
    idempotency_key: str | None = None,
    source: str = "openui",
) -> AnswerResult | None:
    """Record "a hint was used on this question" without judging anything.

    Some interactive submissions carry no comparable text at all - a choice card
    that only sent an option index, for example. Judging such a submission by
    mapping the index back to a stored answer would fabricate a verdict, and
    skipping the row entirely would drop a fact the learner produced (they used a
    hint). So this entry writes the Attempt that the hint evidence refers to,
    with the honest verdict for "nothing measured":

    * ``result='unknown'``, empty missing points / error reason / evaluation;
    * ``observationKind='unknown'``, ``criterionApplicable=False``,
      ``scorerRan=False``, limitation ``hint_evidence_only`` - the record says
      itself that no criterion ran;
    * the weak point is then written by
      :func:`record_hint_dependency_weakness_in_connection`, in the same
      transaction, exactly as the judged path does.

    It is idempotent on ``idempotency_key``: a retry returns the committed
    Attempt and the same weakness row and writes nothing.
    """
    resolved_db_path = Path(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    # Hint evidence is not an answer, so its fingerprint is not an answer's:
    # hint usage and summary participate, the judged-answer fields do not.
    fingerprint = submission_fingerprint(
        user_answer,
        {"source": source, "evidence": HINT_ONLY_PROVENANCE},
        action=HINT_ONLY_PROVENANCE,
        hint_used=True,
    )

    with connection(resolved_db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            question_row = get_question(conn, question_id)
            if question_row is None:
                conn.rollback()
                return None
            if idempotency_key is not None:
                prior = get_answer_attempt_idempotency(
                    conn,
                    question_id=question_id,
                    idempotency_key=idempotency_key,
                )
                if prior is not None:
                    if str(prior["request_fingerprint"]) != fingerprint:
                        raise AnswerIdempotencyConflict("同一幂等键不能用于不同的作答内容。")
                    learning_unit_row = get_learning_unit(conn, str(question_row["learning_unit_id"]))
                    weakness = find_weakness_item_for_question(
                        conn,
                        document_id=learning_unit_row["document_id"] if learning_unit_row else "",
                        learning_unit_id=str(question_row["learning_unit_id"]),
                        question_id=question_id,
                    )
                    context = _json_loads(prior["observation_context_json"], {})
                    conn.rollback()
                    return AnswerResult(
                        attempt_id=str(prior["attempt_id"]),
                        result=str(prior["result"]),
                        missing_points=[],
                        error_reason="",
                        weakness_item_id=str(weakness["id"]) if weakness is not None else None,
                        observation=learner_observation(context),
                        replayed=True,
                        weakness_evidence=_evidence_of(weakness) if weakness is not None else None,
                    )

            require_answerable_question(conn, question_id)
            snapshot = ensure_instrument_snapshot(conn, question_row)
            context = observation_context(snapshot, legacy=False, familiar=False)
            # Nothing was measured, and the record says so instead of borrowing a
            # verdict from a different path.
            context.update(
                {
                    "observationKind": "unknown",
                    "scorer": {"identity": None, "version": None},
                    "evaluationCriterion": "not_applicable",
                    "limitations": [
                        "hint_evidence_only",
                        "criterion_not_evaluated_for_this_submission",
                        "no_independence_measurement",
                    ],
                    "criterionApplicable": False,
                    "scorerRan": False,
                    "performanceResult": None,
                    "provenance": f"{source}_hint_evidence_only",
                }
            )
            attempt_id = f"attempt-{uuid.uuid4().hex[:12]}"
            insert_answer_attempt(
                conn,
                id=attempt_id,
                question_id=question_id,
                interaction_mode=str(question_row["interaction_mode"] or "text"),
                user_answer=user_answer,
                answer_payload_json=json.dumps(
                    {"source": source, "evidence": HINT_ONLY_PROVENANCE}, ensure_ascii=False
                ),
                result="unknown",
                missing_points_json="[]",
                error_reason="",
                evaluation_json="{}",
                source_refs_json=str(question_row["source_refs_json"] or "[]"),
                created_at=timestamp,
                observation_context_json=json.dumps(context, ensure_ascii=False),
            )
            if idempotency_key is not None:
                insert_answer_attempt_idempotency(
                    conn,
                    question_id=question_id,
                    idempotency_key=idempotency_key,
                    request_fingerprint=fingerprint,
                    attempt_id=attempt_id,
                    created_at=timestamp,
                )
            hint_write = record_hint_dependency_weakness_in_connection(
                conn,
                question_id=question_id,
                attempt_id=attempt_id,
                timestamp=timestamp,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return AnswerResult(
        attempt_id=attempt_id,
        result="unknown",
        missing_points=[],
        error_reason="",
        weakness_item_id=hint_write.weakness_item_id if hint_write is not None else None,
        observation=learner_observation(context),
        weakness_evidence=hint_write.evidence if hint_write is not None else None,
    )


def is_locally_judgeable_question(question_row: Any) -> bool:
    """The same locally judged shapes :func:`_judge_persisted_text_answer` uses."""
    try:
        contract = require_learner_text_contract(question_row)
    except LearnerTextContractError:
        return False
    if frozen_retrieval_criterion(question_row) is not None: return True
    if _closed_choice_criterion(question_row) is not None: return True
    return not is_self_checked_task(question_row) and is_self_contained_text_judgment(question_row) and contract.standard_answer == str(question_row["answer"] or "").strip()


def submit_answer(
    question_id: str,
    user_answer: str = "",
    *,
    db_path: Path | str,
    answer_payload: dict[str, Any] | None = None,
    action: str = "answer",
    idempotency_key: str | None = None,
    hint_used: bool = False,
    choice_selection: ChoiceSelection | None = None,
    review_card_id: str | None = None,
    expected_review_due_at: str | None = None,
    now: datetime | None = None,
) -> AnswerResult | None:
    """Submit an answer and apply weakness evidence and release scheduling atomically."""
    if hint_used and idempotency_key is None:
        # Preserve the hint flag after the question's weakness points to a later attempt.
        idempotency_key = f"release-hint:{uuid.uuid4()}"
    if expected_review_due_at is not None and review_card_id is None:
        raise ReleaseReviewCardError("预期到期时间必须伴随到期卡提交。")
    review_context = (
        {"reviewCardId": review_card_id, "expectedReviewDueAt": expected_review_due_at}
        if expected_review_due_at is not None else None
    )
    review_preflight = (
        ReviewCardPreflight(str(review_card_id), expected_review_due_at,
                            datetime.now(UTC) if now is None else now)
        if expected_review_due_at is not None else None
    )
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
                hint_used=hint_used,
                choice_selection=choice_selection,
                review_context=review_context,
                review_preflight=review_preflight,
            )
            if result is None:
                conn.rollback()
                return None
            if expected_review_due_at is not None and (action == "skip" or result.result == "unknown"):
                # A skip never rates FSRS or consumes the daily quota.
                conn.commit()
                return result
            record_answer_for_release_in_connection(
                conn, result.attempt_id, hint_used=hint_used, review_card_id=review_card_id,
                replayed=result.replayed,
            )
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
