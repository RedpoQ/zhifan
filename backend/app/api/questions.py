"""Question resource endpoints: list, generate, next practice, answer."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.models.answer_submission import SubmissionAction
from app.models.question_delivery import (
    LearnerTextContractError,
    learner_delivery,
    learner_delivery_stem,
)
from app.models.question_types import normalize_question_type
from app.services import release_projection_service
from app.services.answer_service import (
    AnswerIdempotencyConflict,
    InvalidObservationSubmission,
    ReleaseReviewCardError,
    is_locally_judgeable_question,
    submit_answer,
)
from app.services.due_review_submission import (
    select_locally_judgeable_question,
    select_locally_judgeable_question_for_objective,
)
from app.services.due_review_variant import (
    DueReviewVariantError,
    create_due_review_variant,
    read_saved_due_review_variant,
)
from app.services.question_service import (
    generate_questions_for_learning_unit_result,
    save_questions,
)
from app.storage import connection, database, readonly_connection
from app.storage.history import require_current_unit
from app.storage.repositories import get_question, list_questions

router = APIRouter()


# ---------------------------------------------------------------------------
# Questions API
# ---------------------------------------------------------------------------


class QuestionSourceRef(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class QuestionOptionItem(BaseModel):
    key: str
    text: str


class LearnerQuestionItem(BaseModel):
    """Question data that is safe to read before the learner submits an answer.

    ``learningUnitId`` is null only for an Objective-target Question that names no
    material (#286); every unit-scoped endpoint still returns a Unit ID.
    """

    id: str
    learningUnitId: str | None
    type: str
    interactionMode: str
    stem: str
    options: list[QuestionOptionItem]
    difficulty: str | None


class QuestionListResponse(BaseModel):
    learningUnitId: str
    questions: list[LearnerQuestionItem]
    total: int


class GenerateQuestionsResponse(BaseModel):
    learningUnitId: str
    generated: int
    questions: list[LearnerQuestionItem]


def _safe_json_loads(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return fallback


def _question_source_refs(row: object) -> list[QuestionSourceRef]:
    sr_json = row["source_refs_json"]
    return [
        QuestionSourceRef(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
        for sr in _safe_json_loads(sr_json, [])
        if isinstance(sr, dict)
    ]


def _build_learner_question_item(
    row: object,
) -> LearnerQuestionItem:
    interaction_mode, safe_options = learner_delivery(row)
    return LearnerQuestionItem(
        id=row["id"],
        learningUnitId=row["learning_unit_id"],
        type=normalize_question_type(row["type"]),
        interactionMode=interaction_mode,
        stem=learner_delivery_stem(row),
        options=[
            QuestionOptionItem(key=str(option.get("key") or ""), text=str(option.get("text") or ""))
            for option in safe_options
        ],
        difficulty=row["difficulty"],
    )


def _build_learner_question_items(rows: list[object]) -> list[LearnerQuestionItem]:
    try:
        return [_build_learner_question_item(row) for row in rows]
    except LearnerTextContractError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "QUESTION_TEXT_CONTRACT_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc


@router.get(
    "/learning-units/{learning_unit_id}/questions",
    response_model=QuestionListResponse,
)
def get_questions(learning_unit_id: str) -> QuestionListResponse:
    db_path = database.get_default_database_path()
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )
        rows = list_questions(conn, learning_unit_id)

    questions = _build_learner_question_items(rows)

    return QuestionListResponse(
        learningUnitId=learning_unit_id,
        questions=questions,
        total=len(questions),
    )


def _llm_failed_message(reason: str | None) -> str:
    """The 502 sentence, with the cause when the model path named one.

    #522: a reply cut off by the completion budget and a provider that refused
    answer both used to arrive as the same sentence, so the only way to tell them
    apart was a log that did not exist. ``reason`` carries finish reason, reply
    length and parse position, and never the prompt.
    """

    if not reason:
        return "模型这次没有返回可用的题目；未保存任何题目，可以重试。"
    return (
        f"模型这次没有返回可用的题目：{reason.strip().rstrip('。.；')}；"
        "未保存任何题目，可以重试。"
    )


@router.post(
    "/learning-units/{learning_unit_id}/generate-questions",
    response_model=GenerateQuestionsResponse,
)
def generate_questions(learning_unit_id: str) -> GenerateQuestionsResponse:
    db_path = database.get_default_database_path()

    with connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )

        # 检查是否已存在 questions，如果存在则直接返回
        existing_rows = list_questions(conn, learning_unit_id)
        if existing_rows:
            questions = _build_learner_question_items(existing_rows)

            return GenerateQuestionsResponse(
                learningUnitId=learning_unit_id,
                generated=len(questions),
                questions=questions,
            )

    generated = generate_questions_for_learning_unit_result(
        learning_unit_id,
        db_path=db_path,
    )

    if not generated.questions:
        # An empty batch is never filled locally. Two failures look the same from
        # here (nothing to save) but mean different things to the learner: the
        # model answered and every candidate failed the evidence/contract checks
        # (``llm_rejected``), or the call itself did not produce a usable batch.
        # "No model configured" never reaches this point: it raises
        # ``ModelUnavailable`` and is answered by the one handler.
        if generated.strategy == "llm_rejected":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "CANDIDATES_REJECTED",
                    "message": "模型返回的题目全部未通过结构与来源校验；未保存任何题目。",
                },
            )
        raise HTTPException(
            status_code=502,
            detail={
                "code": "LLM_FAILED",
                "message": _llm_failed_message(generated.llm_failure),
            },
        )

    save_questions(generated.questions, db_path=db_path)

    with connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        rows = list_questions(conn, learning_unit_id)

    questions = _build_learner_question_items(rows)

    return GenerateQuestionsResponse(
        learningUnitId=learning_unit_id,
        generated=len(questions),
        questions=questions,
    )


class NextPracticeQuestionResponse(BaseModel):
    learningUnitId: str
    question: LearnerQuestionItem | None
    selectionReason: str
    answeredCount: int
    total: int


def _latest_attempts_by_question(rows: list[object]) -> dict[str, object]:
    latest: dict[str, object] = {}
    for row in rows:
        question_id = row["question_id"]
        if question_id not in latest:
            latest[question_id] = row
    return latest


class DueReviewQuestionItem(BaseModel):
    """Snake_case wire shape shared with the release client's decoder.

    ``learning_unit_id`` is null for an Objective-target Question: #286's
    material-free Instrument names no Document, LearningUnit or chunk.
    """

    id: str
    learning_unit_id: str | None
    type: str
    interaction_mode: str
    stem: str
    options: list[QuestionOptionItem]
    difficulty: str | None


class DueReviewPreparationItem(BaseModel):
    """Whether one unit-derived preparation can be offered, and why not.

    ``unavailable_reason`` is a closed set so the client can branch on it, and
    ``message`` is the sentence to show *before* any request is made. The two
    travel together: a bare disabled button tells the learner nothing (#719).
    """

    available: bool
    unavailable_reason: Literal["NO_MATERIAL_SOURCE", "SOURCE_SUPERSEDED"] | None
    message: str | None


class DueReviewPreparation(BaseModel):
    """The state bits of transfer generation and closed-book self-check.

    Both read the card's LearningUnit text. An Objective target that owns no
    LearningUnit (#285) therefore has nothing to vary or to check against, and
    that is a state of the card, not an error of one click: it is answered here,
    on the read the page already does, instead of as a refusal after the action.
    """

    variant: DueReviewPreparationItem
    recall: DueReviewPreparationItem


def _unavailable_preparation(
    reason: Literal["NO_MATERIAL_SOURCE", "SOURCE_SUPERSEDED"], message: str
) -> DueReviewPreparation:
    return DueReviewPreparation(
        variant=DueReviewPreparationItem(
            available=False, unavailable_reason=reason, message=message,
        ),
        recall=DueReviewPreparationItem(
            available=False, unavailable_reason=reason, message=message,
        ),
    )


def _preparation(
    learning_unit_id: str | None,
    *,
    material_state: Literal["current", "retained_same_content"] = "current",
) -> DueReviewPreparation:
    """Derived from the card target only; no read, no model, no write."""
    if material_state == "retained_same_content":
        return _unavailable_preparation(
            "SOURCE_SUPERSEDED",
            "资料已重新解析且内容一致；原到期任务仍可作答，换境题与闭卷自查请回到当前版本。",
        )
    if learning_unit_id is not None:
        offered = DueReviewPreparationItem(
            available=True, unavailable_reason=None, message=None
        )
        return DueReviewPreparation(variant=offered, recall=offered)
    return DueReviewPreparation(
        variant=DueReviewPreparationItem(
            available=False,
            unavailable_reason="NO_MATERIAL_SOURCE",
            message="换境题要基于单元原文换一个新情境；这个目标没有资料，所以不提供换境题。",
        ),
        recall=DueReviewPreparationItem(
            available=False,
            unavailable_reason="NO_MATERIAL_SOURCE",
            message="闭卷自查要用单元原文做自比对的参考；这个目标没有资料，所以不提供闭卷自查。",
        ),
    )


class DueReviewRecovery(BaseModel):
    reason: release_projection_service.RecoveryReason
    message: str
    document_id: str | None
    learning_unit_id: str | None
    content_revision_id: str | None


class DueReviewTargetResponse(BaseModel):
    """A queued card with one locally judgeable question, or an explicit none.

    ``learning_unit_id`` is null when the card schedules an Objective version that
    owns no LearningUnit; ``objective_version_id`` then names the exact version.
    """

    card_id: str
    target_kind: Literal["objective", "unit"]
    learning_unit_id: str | None
    objective_version_id: str | None
    unit_title: str
    due_at: str
    question: DueReviewQuestionItem | None
    selection_reason: Literal["unseen", "retry", "redo", "transfer"] | None
    no_question_reason: Literal["no_question"] | None
    preparation: DueReviewPreparation
    material_state: Literal["current", "retained_same_content"]
    availability: Literal["answerable", "view_only"]
    recovery: DueReviewRecovery | None


class DueReviewVariantRequest(BaseModel):
    expectedReviewDueAt: str = Field(min_length=1)

    @field_validator("expectedReviewDueAt")
    @classmethod
    def _require_visible_due_at(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("预期到期时间不能只包含空白字符。")
        return value


def _due_review_question_item(row: object) -> DueReviewQuestionItem:
    built = _build_learner_question_items([row])[0]
    return DueReviewQuestionItem(
        id=built.id,
        learning_unit_id=built.learningUnitId,
        type=built.type,
        interaction_mode=built.interactionMode,
        stem=built.stem,
        options=built.options,
        difficulty=built.difficulty,
    )


@router.get("/review/today/{card_id}", response_model=DueReviewTargetResponse)
def get_due_review_target(card_id: str) -> DueReviewTargetResponse:
    card = release_projection_service.read_due_review_card(card_id)
    if card is None:
        queue = release_projection_service.read_today_reviews(
            limit=release_projection_service.DAILY_REVIEW_LIMIT
        )
        recovery = next(
            (item for item in queue.recoverable if item.card_id == card_id), None
        )
        if recovery is not None:
            return DueReviewTargetResponse(
                card_id=recovery.card_id,
                target_kind=recovery.target_kind,
                learning_unit_id=recovery.learning_unit_id,
                objective_version_id=recovery.objective_version_id,
                unit_title=recovery.unit_title,
                due_at=recovery.due_at,
                question=None,
                selection_reason=None,
                no_question_reason=None,
                preparation=_unavailable_preparation(
                    "SOURCE_SUPERSEDED", recovery.message
                ),
                material_state="current",
                availability="view_only",
                recovery=DueReviewRecovery(
                    reason=recovery.reason,
                    message=recovery.message,
                    document_id=recovery.document_id,
                    learning_unit_id=recovery.learning_unit_id,
                    content_revision_id=recovery.content_revision_id,
                ),
            )
        raise HTTPException(
            status_code=404,
            detail={
                "code": "DUE_REVIEW_CARD_NOT_AVAILABLE",
                "message": "这张到期卡当前不在今日复查队列中。",
            },
        )
    db_path = database.get_default_database_path()
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        selection_reason: Literal["unseen", "retry", "redo", "transfer"] | None = None
        if card.learning_unit_id is None:
            question_row, selection_reason = select_locally_judgeable_question_for_objective(
                conn, str(card.objective_version_id), is_locally_judgeable_question
            )
        else:
            question_row = read_saved_due_review_variant(conn, card)
            selection_reason = "transfer" if question_row is not None else None
            if question_row is None:
                question_row, selection_reason = select_locally_judgeable_question(
                    conn, card.learning_unit_id, is_locally_judgeable_question
                )
    question = _due_review_question_item(question_row) if question_row is not None else None
    return DueReviewTargetResponse(
        card_id=card.card_id,
        target_kind=card.target_kind,
        learning_unit_id=card.learning_unit_id,
        objective_version_id=card.objective_version_id,
        unit_title=card.unit_title or card.learning_unit_id or card.objective_version_id or "",
        due_at=card.due_at,
        question=question,
        selection_reason=selection_reason,
        no_question_reason="no_question" if question_row is None else None,
        preparation=_preparation(
            card.learning_unit_id, material_state=card.material_state
        ),
        material_state=card.material_state,
        availability="answerable",
        recovery=None,
    )


@router.post("/review/today/{card_id}/variant", response_model=DueReviewTargetResponse)
def create_due_review_transfer_question(
    card_id: str, body: DueReviewVariantRequest
) -> DueReviewTargetResponse:
    try:
        result = create_due_review_variant(
            card_id, body.expectedReviewDueAt,
            db_path=database.get_default_database_path(),
        )
    except ReleaseReviewCardError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "REVIEW_CARD_MISMATCH", "message": str(exc)},
        ) from exc
    except DueReviewVariantError as exc:
        rejected = exc.kind == "candidate_rejected"
        raise HTTPException(
            status_code=422 if rejected else 502,
            detail={
                "code": "CANDIDATES_REJECTED" if rejected else "LLM_FAILED",
                "message": (
                    "模型返回的换境题未通过结构与来源校验；未保存任何题目。"
                    if rejected else "模型这次没有返回可用的换境题；未保存任何题目，可以重试。"
                ),
            },
        ) from exc
    card = result.card
    return DueReviewTargetResponse(
        card_id=card.card_id,
        target_kind=card.target_kind,
        learning_unit_id=card.learning_unit_id,
        objective_version_id=card.objective_version_id,
        unit_title=card.unit_title or card.learning_unit_id or "",
        due_at=card.due_at,
        question=_due_review_question_item(result.question),
        selection_reason="transfer",
        no_question_reason=None,
        preparation=_preparation(
            card.learning_unit_id, material_state=card.material_state
        ),
        material_state=card.material_state,
        availability="answerable",
        recovery=None,
    )


@router.get(
    "/learning-units/{learning_unit_id}/practice/next",
    response_model=NextPracticeQuestionResponse,
)
def get_next_practice_question(learning_unit_id: str) -> NextPracticeQuestionResponse:
    db_path = database.get_default_database_path()
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )
        question_rows = list_questions(conn, learning_unit_id)
        attempt_rows = conn.execute(
            """
            SELECT a.*
            FROM answer_attempts a
            INNER JOIN questions q ON q.id = a.question_id
            WHERE q.learning_unit_id = ?
            ORDER BY a.created_at DESC, a.rowid DESC;
            """,
            (learning_unit_id,),
        ).fetchall()

    latest_attempts = _latest_attempts_by_question(list(attempt_rows))
    answered_count = len(latest_attempts)

    selected = None
    reason = "empty"
    for row in question_rows:
        if row["id"] not in latest_attempts:
            selected = row
            reason = "unseen"
            break

    if selected is None:
        for row in question_rows:
            latest = latest_attempts.get(row["id"])
            if latest is not None and latest["result"] in ("wrong", "partial", "unknown"):
                selected = row
                context = json.loads(latest["observation_context_json"] or "{}")
                reason = "retry_wrong" if context.get("observationKind") == "performance" and latest["result"] in {"wrong", "partial"} else "retry_unobserved"
                break

    if selected is None and question_rows:
        selected = question_rows[0]
        reason = "completed_review"

    return NextPracticeQuestionResponse(
        learningUnitId=learning_unit_id,
        question=(
            _build_learner_question_items([selected])[0]
            if selected is not None
            else None
        ),
        selectionReason=reason,
        answeredCount=answered_count,
        total=len(question_rows),
    )
# ---------------------------------------------------------------------------
# Answer API
# ---------------------------------------------------------------------------


class AnswerRequest(BaseModel):
    action: SubmissionAction = "answer"
    answer: str | None = None
    answerPayload: dict[str, Any] | None = None
    hintUsed: bool | None = None
    reviewCardId: str | None = Field(default=None, min_length=1)
    # New due-card entry only. Absent means an older caller and keeps the old
    # reviewCardId behaviour byte-for-byte; present means this body was built
    # from a GET target and the server must re-check that exact queue snapshot.
    expectedReviewDueAt: str | None = Field(default=None, min_length=1)
    # Optional retry key. Absent means an older client: no dedupe, behaviour
    # unchanged. Present means the client will reuse it for retries of the same
    # submission, so the server can replay instead of writing a second Attempt.
    idempotencyKey: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("idempotencyKey")
    @classmethod
    def _require_visible_key(cls, value: str | None) -> str | None:
        # Reject a blank key instead of silently treating it as "no key": the
        # client would believe retries are deduplicated when they are not.
        if value is not None and not value.strip():
            raise ValueError("幂等键不能只包含空白字符。")
        return value


class AnswerResponse(BaseModel):
    observation: dict[str, Any]
    attemptId: str
    result: str
    missingPoints: list[str]
    errorReason: str
    weaknessItemId: str | None
    evaluation: dict[str, Any]
    explanation: str
    sourceRefs: list[QuestionSourceRef]


@router.post("/questions/{question_id}/answer", response_model=AnswerResponse)
def answer_question(question_id: str, body: AnswerRequest) -> AnswerResponse:
    answer_text = body.answer or ""
    answer_payload = body.answerPayload or {}

    db_path = database.get_default_database_path()
    try:
        result = submit_answer(
            question_id,
            answer_text,
            db_path=db_path,
            answer_payload=answer_payload,
            action=body.action,
            idempotency_key=body.idempotencyKey,
            hint_used=body.hintUsed,
            review_card_id=body.reviewCardId,
            expected_review_due_at=body.expectedReviewDueAt,
        )
    except ReleaseReviewCardError as exc:
        raise HTTPException(
            status_code=409, detail={"code": "REVIEW_CARD_MISMATCH", "message": str(exc)}
        ) from exc
    except InvalidObservationSubmission as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_OBSERVATION_SUBMISSION", "message": str(exc)}) from exc
    except AnswerIdempotencyConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "IDEMPOTENCY_CONFLICT", "message": str(exc)},
        ) from exc
    except LearnerTextContractError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "QUESTION_TEXT_CONTRACT_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc

    if result is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "QUESTION_NOT_FOUND", "message": "检查题不存在。"},
        )

    with readonly_connection(db_path) as conn:
        question = get_question(conn, question_id)
    if question is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "QUESTION_NOT_FOUND", "message": "检查题不存在。"},
        )

    return AnswerResponse(
        attemptId=result.attempt_id,
        result=result.result,
        missingPoints=result.missing_points,
        errorReason=result.error_reason,
        weaknessItemId=result.weakness_item_id,
        evaluation={key: value for key, value in result.evaluation.items() if key in {"interactionMode", "matchRatio"}},
        observation=result.observation,
        explanation=question["explanation"] or "",
        sourceRefs=_question_source_refs(question),
    )
