"""Release projections over existing learning facts."""
from fastapi import APIRouter, HTTPException

from app.services import release_projection_service as service

router = APIRouter(tags=["release"])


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
