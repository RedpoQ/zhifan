"""Minimal no-key recall API; history GETs are strictly read-only."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.models.answer_submission import SubmissionAction
from app.services import recall_service as service
from app.services.answer_review_service import (
    AnswerReviewConflict,
    AnswerReviewNotFound,
    AnswerReviewValidationError,
    append_attempt_review,
)
from app.services.answer_service import InvalidObservationSubmission
from app.storage import database

router = APIRouter(tags=['recall'])


class KeyRequest(BaseModel):
    idempotencyKey: str = Field(min_length=1, max_length=200)


class DueRecallRequest(BaseModel):
    expectedReviewDueAt: str = Field(min_length=1, max_length=100)


class DueRecallSnapshot(DueRecallRequest):
    cardId: str = Field(min_length=1, max_length=200)


class RecallAnswerRequest(KeyRequest):
    answer: str = ''
    action: SubmissionAction = 'answer'
    reviewTaskId: str | None = None
    dueReview: DueRecallSnapshot | None = None


class SelfCheckRequest(KeyRequest):
    selfAssessment: Literal['MATCHES_REFERENCE', 'PARTIALLY_MATCHES', 'DOES_NOT_MATCH', 'UNSURE']


class AttemptReviewRequest(BaseModel):
    verdict: Literal['upheld', 'overturned', 'ambiguous']
    reason: str = Field(min_length=1, max_length=2000)
    idempotencyKey: str = Field(min_length=1, max_length=200)

    @field_validator('reason', 'idempotencyKey')
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('不能只包含空白字符。')
        return value


class AttemptReviewResponse(BaseModel):
    id: str
    attemptId: str
    originalResult: str
    originalJudgment: dict
    verdict: str
    reason: str
    derivedStateImpact: dict
    idempotencyKey: str
    fingerprint: str
    createdAt: str
    replayed: bool


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, db_path=database.get_default_database_path(), **kwargs)
    except service.RecallError as exc:
        raise HTTPException(exc.status, detail={'code': exc.code, 'message': str(exc)}) from exc
    except InvalidObservationSubmission as exc:
        raise HTTPException(422, detail={'code': 'INVALID_OBSERVATION_SUBMISSION', 'message': str(exc)}) from exc
    except LookupError as exc:
        raise HTTPException(404, detail={'code': 'LEARNING_UNIT_NOT_FOUND', 'message': str(exc)}) from exc


@router.post('/documents/{document_id}/learning-units/{unit_id}/recall')
def create_recall(document_id: str, unit_id: str):
    return _run(service.create_recall, document_id, unit_id)


@router.post('/review/today/{card_id}/recall')
def create_due_recall(card_id: str, body: DueRecallRequest):
    return _run(service.create_due_recall, service.DueRecallCard(card_id, body.expectedReviewDueAt))


@router.get('/recall/questions/{question_id}')
def get_recall(question_id: str):
    return _run(service.get_recall, question_id)


@router.get('/recall/reviews/{review_task_id}')
def recall_review(review_task_id: str):
    return _run(service.get_recall_review, review_task_id)


@router.post('/recall/questions/{question_id}/answer')
def answer_recall(question_id: str, body: RecallAnswerRequest):
    due_card = None
    if body.dueReview is not None:
        due_card = service.DueRecallCard(body.dueReview.cardId, body.dueReview.expectedReviewDueAt)
    return _run(service.submit_recall, question_id, answer=body.answer, action=body.action,
                idempotency_key=body.idempotencyKey, review_task_id=body.reviewTaskId, due_card=due_card)


@router.get('/documents/{document_id}/history')
def history(document_id: str):
    return _run(service.list_history, document_id)


@router.get('/documents/{document_id}/history/{attempt_id}')
def attempt(document_id: str, attempt_id: str):
    return _run(service.get_attempt, document_id, attempt_id)


@router.post('/documents/{document_id}/history/{attempt_id}/self-check')
def self_check(document_id: str, attempt_id: str, body: SelfCheckRequest):
    return _run(service.save_self_check, document_id, attempt_id, body.selfAssessment, body.idempotencyKey)


@router.post('/documents/{document_id}/history/{attempt_id}/review')
def start_review(document_id: str, attempt_id: str, body: KeyRequest):
    return _run(service.start_review, document_id, attempt_id, body.idempotencyKey)


@router.post('/documents/{document_id}/learning-units/{unit_id}/ai-tasks')
def create_ai_tasks(document_id: str, unit_id: str):
    from app.services.ai_learning_service import generate_ai_tasks
    return _run(generate_ai_tasks, document_id, unit_id)

@router.post('/documents/{document_id}/history/{attempt_id}/reviews')
def create_attempt_review(
    document_id: str, attempt_id: str, body: AttemptReviewRequest
):
    try:
        record = append_attempt_review(
            attempt_id,
            verdict=body.verdict,
            reason=body.reason,
            idempotency_key=body.idempotencyKey,
            document_id=document_id,
            db_path=database.get_default_database_path(),
        )
    except AnswerReviewValidationError as exc:
        raise HTTPException(
            422, detail={'code': 'INVALID_ATTEMPT_REVIEW', 'message': str(exc)}
        ) from exc
    except AnswerReviewNotFound as exc:
        raise HTTPException(
            404, detail={'code': 'ATTEMPT_NOT_FOUND', 'message': str(exc)}
        ) from exc
    except AnswerReviewConflict as exc:
        raise HTTPException(
            409, detail={'code': 'REVIEW_IDEMPOTENCY_CONFLICT', 'message': str(exc)}
        ) from exc
    return AttemptReviewResponse(
        id=record.id,
        attemptId=record.attempt_id,
        originalResult=record.original_result,
        originalJudgment=record.original_judgment,
        verdict=record.verdict,
        reason=record.reason,
        derivedStateImpact=record.derived_state_impact,
        idempotencyKey=record.idempotency_key,
        fingerprint=record.request_fingerprint,
        createdAt=record.created_at,
        replayed=record.replayed,
    )
