from __future__ import annotations

from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.models.question_delivery import LearnerTextContractError
from app.services.answer_service import InvalidObservationSubmission
from app.services.review_task_service import (
    LegacyWeaknessReviewTaskReadOnlyError,
    ReviewTask,
    ReviewTaskTransitionError,
    complete_review_task_action,
    get_review_task_by_id,
    list_review_tasks_for_document,
    start_review_task,
)
from app.services.review_validation_service import (
    ReviewValidationAssociationError,
    ReviewValidationIdempotencyConflict,
    ReviewValidationTransitionError,
    ValidationQuestion,
    get_review_validation_question,
    submit_review_validation,
)
from app.storage import database
from app.storage.repositories import get_document

router = APIRouter()


class ReviewTaskSourceRef(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class ReviewTaskValidationFeedback(BaseModel):
    result: str
    missingPoints: list[str]
    errorReason: str
    explanation: str
    sourceRefs: list[ReviewTaskSourceRef]
    createdAt: str


class ReviewTaskResponse(BaseModel):
    id: str
    weaknessItemId: str
    documentId: str
    learningUnitId: str
    learningUnitTitle: str
    questionId: str
    questionStem: str
    sourceAttemptId: str
    actionType: str
    status: str
    concept: str
    missingPoint: str
    errorReason: str
    sourceRefs: list[ReviewTaskSourceRef]
    createdAt: str
    startedAt: str | None
    actionCompletedAt: str | None
    validationAttemptId: str | None
    validationCount: int
    validationResult: str | None
    validatedAt: str | None
    validationFeedback: ReviewTaskValidationFeedback | None


class ReviewTaskListResponse(BaseModel):
    documentId: str
    tasks: list[ReviewTaskResponse]
    total: int


def _response(task: ReviewTask) -> ReviewTaskResponse:
    return ReviewTaskResponse(
        id=task.id,
        weaknessItemId=task.weakness_item_id,
        documentId=task.document_id,
        learningUnitId=task.learning_unit_id,
        learningUnitTitle=task.learning_unit_title,
        questionId=task.question_id,
        questionStem=task.question_stem,
        sourceAttemptId=task.source_attempt_id,
        actionType=task.action_type,
        status=task.status,
        concept=task.concept,
        missingPoint=task.missing_point,
        errorReason=task.error_reason,
        sourceRefs=[
            ReviewTaskSourceRef(
                page=int(ref.get("page") or 0),
                excerpt=str(ref.get("excerpt") or ""),
                chunkId=str(ref.get("chunkId") or ""),
            )
            for ref in task.source_refs
        ],
        createdAt=task.created_at,
        startedAt=task.started_at,
        actionCompletedAt=task.action_completed_at,
        validationAttemptId=task.validation_attempt_id,
        validationCount=task.validation_count,
        validationResult=task.validation_result,
        validatedAt=task.validated_at,
        validationFeedback=(
            ReviewTaskValidationFeedback(
                result=task.validation_feedback.result,
                missingPoints=task.validation_feedback.missing_points,
                errorReason=task.validation_feedback.error_reason,
                explanation=task.validation_feedback.explanation,
                sourceRefs=[
                    ReviewTaskSourceRef(
                        page=int(ref.get("page") or 0),
                        excerpt=str(ref.get("excerpt") or ""),
                        chunkId=str(ref.get("chunkId") or ""),
                    )
                    for ref in task.validation_feedback.source_refs
                ],
                createdAt=task.validation_feedback.created_at,
            )
            if task.validation_feedback is not None
            else None
        ),
    )


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "REVIEW_TASK_NOT_FOUND", "message": "复习任务不存在。"},
    )


def _transition_error(exc: ReviewTaskTransitionError) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "INVALID_REVIEW_TASK_TRANSITION",
            "message": "当前复习任务状态不允许执行此操作。",
            "currentStatus": exc.current_status,
        },
    )


def _legacy_read_only_error(exc: LegacyWeaknessReviewTaskReadOnlyError) -> HTTPException:
    """R1-005 phase 1: the weakness queue is history, not a workflow.

    409 (not 404) on purpose: the row still exists and its history is still
    readable, so the client should show "已停止推进" beside it rather than
    pretend the task vanished.
    """
    return HTTPException(
        status_code=409,
        detail={
            "code": exc.code,
            "message": "历史弱点任务已只读，请返回弱点。",
        },
    )


def _validation_transition_error(
    exc: ReviewValidationTransitionError,
) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "INVALID_REVIEW_TASK_VALIDATION_STATE",
            "message": "当前复习任务状态不允许提交验证。",
            "currentStatus": exc.current_status,
        },
    )


def _association_error(exc: ReviewValidationAssociationError) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "REVIEW_TASK_ASSOCIATION_BROKEN",
            "message": str(exc),
        },
    )


def _learner_text_contract_error(exc: LearnerTextContractError) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "QUESTION_TEXT_CONTRACT_UNAVAILABLE",
            "message": str(exc),
        },
    )


class ValidationQuestionOption(BaseModel):
    key: str
    text: str


class ValidationQuestionResponse(BaseModel):
    reviewTaskId: str
    questionId: str
    learningUnitId: str
    type: str
    interactionMode: str
    stem: str
    options: list[ValidationQuestionOption]
    difficulty: str | None


class ValidationAnswerRequest(BaseModel):
    action: Literal["answer", "skip"] = "answer"
    answer: str | None = None
    answerPayload: dict[str, object] | None = None
    idempotencyKey: str = Field(min_length=8, max_length=128)


class ValidationAnswerResponse(BaseModel):
    observation: dict[str, object]
    reviewTaskId: str
    attemptId: str
    result: str
    missingPoints: list[str]
    errorReason: str
    explanation: str
    sourceRefs: list[ReviewTaskSourceRef]
    taskStatus: str
    validationCount: int
    validatedAt: str | None
    replayed: bool
    historical: bool = False


def _validation_question_response(
    question: ValidationQuestion,
) -> ValidationQuestionResponse:
    return ValidationQuestionResponse(
        reviewTaskId=question.review_task_id,
        questionId=question.question_id,
        learningUnitId=question.learning_unit_id,
        type=question.type,
        interactionMode=question.interaction_mode,
        stem=question.stem,
        options=[ValidationQuestionOption(**option) for option in question.options],
        difficulty=question.difficulty,
    )


@router.get(
    "/documents/{document_id}/review-tasks",
    response_model=ReviewTaskListResponse,
)
def get_review_tasks(document_id: str) -> ReviewTaskListResponse:
    db_path = database.get_default_database_path()
    # The precondition must not create storage: a missing database is an error,
    # not an empty library. Same read-only contract as the task list itself.
    with closing(database.get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        document = get_document(conn, document_id)
    if document is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
        )

    tasks = list_review_tasks_for_document(document_id, db_path=db_path)
    return ReviewTaskListResponse(
        documentId=document_id,
        tasks=[_response(task) for task in tasks],
        total=len(tasks),
    )


@router.get("/review-tasks/{review_task_id}", response_model=ReviewTaskResponse)
def get_review_task_detail(review_task_id: str) -> ReviewTaskResponse:
    task = get_review_task_by_id(
        review_task_id,
        db_path=database.get_default_database_path(),
    )
    if task is None:
        raise _not_found()
    return _response(task)


@router.post("/review-tasks/{review_task_id}/start", response_model=ReviewTaskResponse)
def start_review(review_task_id: str) -> ReviewTaskResponse:
    try:
        task = start_review_task(
            review_task_id,
            db_path=database.get_default_database_path(),
        )
    except ReviewTaskTransitionError as exc:
        raise _transition_error(exc) from exc
    except LegacyWeaknessReviewTaskReadOnlyError as exc:
        raise _legacy_read_only_error(exc) from exc
    if task is None:
        raise _not_found()
    return _response(task)


@router.post("/review-tasks/{review_task_id}/complete", response_model=ReviewTaskResponse)
def complete_review(review_task_id: str) -> ReviewTaskResponse:
    try:
        task = complete_review_task_action(
            review_task_id,
            db_path=database.get_default_database_path(),
        )
    except ReviewTaskTransitionError as exc:
        raise _transition_error(exc) from exc
    except LegacyWeaknessReviewTaskReadOnlyError as exc:
        raise _legacy_read_only_error(exc) from exc
    if task is None:
        raise _not_found()
    return _response(task)


@router.get(
    "/review-tasks/{review_task_id}/validation-question",
    response_model=ValidationQuestionResponse,
)
def get_validation_question(review_task_id: str) -> ValidationQuestionResponse:
    try:
        question = get_review_validation_question(
            review_task_id,
            db_path=database.get_default_database_path(),
        )
    except ReviewValidationTransitionError as exc:
        raise _validation_transition_error(exc) from exc
    except ReviewValidationAssociationError as exc:
        raise _association_error(exc) from exc
    except LearnerTextContractError as exc:
        raise _learner_text_contract_error(exc) from exc
    if question is None:
        raise _not_found()
    return _validation_question_response(question)


@router.post(
    "/review-tasks/{review_task_id}/validate",
    response_model=ValidationAnswerResponse,
)
def validate_review(
    review_task_id: str,
    body: ValidationAnswerRequest,
) -> ValidationAnswerResponse:
    answer = body.answer or ""
    answer_payload = body.answerPayload or {}

    try:
        result = submit_review_validation(
            review_task_id,
            answer=answer,
            answer_payload=answer_payload,
            idempotency_key=body.idempotencyKey,
            db_path=database.get_default_database_path(),
            action=body.action,
        )
    except InvalidObservationSubmission as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_OBSERVATION_SUBMISSION", "message": str(exc)}) from exc
    except LegacyWeaknessReviewTaskReadOnlyError as exc:
        raise _legacy_read_only_error(exc) from exc
    except ReviewValidationTransitionError as exc:
        raise _validation_transition_error(exc) from exc
    except ReviewValidationAssociationError as exc:
        raise _association_error(exc) from exc
    except LearnerTextContractError as exc:
        raise _learner_text_contract_error(exc) from exc
    except ReviewValidationIdempotencyConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "IDEMPOTENCY_KEY_REUSED", "message": str(exc)},
        ) from exc
    if result is None:
        raise _not_found()

    return ValidationAnswerResponse(
        reviewTaskId=result.review_task_id,
        attemptId=result.attempt_id,
        result=result.result,
        missingPoints=result.missing_points,
        errorReason=result.error_reason,
        explanation=result.explanation,
        sourceRefs=[
            ReviewTaskSourceRef(
                page=int(ref.get("page") or 0),
                excerpt=str(ref.get("excerpt") or ""),
                chunkId=str(ref.get("chunkId") or ""),
            )
            for ref in result.source_refs
        ],
        taskStatus=result.task_status,
        validationCount=result.validation_count,
        validatedAt=result.validated_at,
        replayed=result.replayed,
        historical=result.historical,
        observation=result.observation,
    )
