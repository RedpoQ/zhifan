from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.review_task_service import (
    ReviewTask,
    ReviewTaskTransitionError,
    complete_review_task_action,
    get_review_task_by_id,
    list_review_tasks_for_document,
    start_review_task,
)
from app.storage import database
from app.storage.repositories import get_document

router = APIRouter()


class ReviewTaskSourceRef(BaseModel):
    page: int
    excerpt: str
    chunkId: str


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


@router.get(
    "/documents/{document_id}/review-tasks",
    response_model=ReviewTaskListResponse,
)
def get_review_tasks(document_id: str) -> ReviewTaskListResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        if get_document(conn, document_id) is None:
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
    if task is None:
        raise _not_found()
    return _response(task)
