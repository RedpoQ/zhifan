"""Release projections over existing learning facts."""
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.services import (
    goal_intent_service,
    release_projection_service as service,
    study_selection_service,
)

router = APIRouter(tags=["release"])
MAX_RELEASE_BATCH = 50


@dataclass(frozen=True)
class ReleaseBatchErrorDetail:
    code: Literal["RELEASE_IDS_REQUIRED", "RELEASE_BATCH_TOO_LARGE"]
    message: str


@dataclass(frozen=True)
class ReleaseBatchError:
    detail: ReleaseBatchErrorDetail


@router.get("/review/today", response_model=service.TodayReviews)
def get_today_reviews(
    limit: int = Query(default=service.DAILY_REVIEW_LIMIT, ge=1, le=service.DAILY_REVIEW_LIMIT),
) -> service.TodayReviews:
    return service.read_today_reviews(limit=limit)


@router.get("/review/selection")
def get_study_selection(
    goal_id: str | None = Query(default=None, alias="goalId", max_length=200),
):
    try:
        return study_selection_service.read_study_selection(goal_id=goal_id)
    except goal_intent_service.GoalError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


@router.get(
    "/learning-units/release",
    response_model=dict[str, service.UnitRelease],
    response_description="Release projections keyed by unit ID. Unknown IDs are omitted.",
    responses={422: {"model": ReleaseBatchError, "description": "Missing or oversized ID batch."}},
)
def get_units_release(
    ids: str = Query(
        default="",
        description=f"Comma-separated unit IDs. Supply 1–{MAX_RELEASE_BATCH} nonblank entries before deduplication.",
    ),
) -> dict[str, service.UnitRelease]:
    unit_ids = [unit_id for part in ids.split(",") if (unit_id := part.strip())]
    if not unit_ids:
        raise HTTPException(
            status_code=422,
            detail={"code": "RELEASE_IDS_REQUIRED", "message": "请提供至少一个学习单元 ID。"},
        )
    if len(unit_ids) > MAX_RELEASE_BATCH:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "RELEASE_BATCH_TOO_LARGE",
                "message": f"一次最多读取 {MAX_RELEASE_BATCH} 个学习单元的释放状态。",
            },
        )
    return service.read_units_release(list(dict.fromkeys(unit_ids)))


@router.get("/learning-units/{learning_unit_id}/release", response_model=service.UnitRelease)
def get_unit_release(learning_unit_id: str) -> service.UnitRelease:
    projection = service.read_unit_release(learning_unit_id)
    if projection is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
        )
    return projection


@router.get("/study-threads/{thread_id}/release-summary", response_model=service.ReleaseSummary)
def get_thread_release_summary(thread_id: str) -> service.ReleaseSummary:
    summary = service.read_thread_release_summary(thread_id)
    if summary is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "RESOURCE_NOT_FOUND", "message": "学习线程不存在。"},
        )
    return summary
