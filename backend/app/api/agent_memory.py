"""User controls for bounded long-term-memory recall (A14 / #865).

Thin API (G10): validate identifiers, resolve the current learning context via
its owner, call ``memory_control`` and map its existing domain errors. No
storage import, no SQL, no transaction, no new error code.

* ``GET /agent/memory/controls`` lists grants bound to this exact scope and
  global revocations;
* ``POST /agent/memory/grant`` explicitly allows one existing source ref for
  this exact resolved scope (never inherited by another thread);
* ``POST /agent/memory/revoke`` disables one source ref for all future recall,
  leaving the original history row untouched.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.agent import learning_context, memory_control
from app.services.agent.run_service import AgentError
from app.services.agent.wiring import AgentUnavailable, get_services

router = APIRouter(tags=["agent"])

_ERROR_STATUS: dict[str, int] = {
    "RESOURCE_NOT_FOUND": 404,
    "REVISION_CONFLICT": 409,
    "SOURCE_UNAVAILABLE": 503,
}


class _MemoryScopeRequest(BaseModel):
    goalId: str | None = Field(default=None, min_length=1, max_length=200)
    documentId: str | None = Field(default=None, min_length=1, max_length=200)
    learningUnitId: str | None = Field(default=None, min_length=1, max_length=200)
    studyThreadId: str | None = Field(default=None, min_length=1, max_length=200)


class GrantMemoryRequest(_MemoryScopeRequest):
    sourceRef: str = Field(min_length=1, max_length=240)


class RevokeMemoryRequest(BaseModel):
    sourceRef: str = Field(min_length=1, max_length=240)


def _http_error(exc: AgentError) -> HTTPException:
    code = getattr(exc, "code", "SOURCE_UNAVAILABLE")
    body: dict[str, object] = {"code": code, "message": str(exc)}
    body.update(getattr(exc, "detail", {}) or {})
    return HTTPException(status_code=_ERROR_STATUS.get(code, 500), detail=body)


def _services():
    try:
        return get_services()
    except AgentUnavailable as exc:
        raise _http_error(exc) from exc


def _resolve(
    db_path,
    *,
    goal_id: str | None,
    document_id: str | None,
    learning_unit_id: str | None,
    study_thread_id: str | None,
) -> learning_context.LearningContext:
    if (document_id is None) != (learning_unit_id is None):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "documentId 与 learningUnitId 必须成对提供。",
            },
        )
    try:
        return learning_context.resolve_learning_context(
            db_path=db_path,
            goal_id=goal_id,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            study_thread_id=study_thread_id,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.get("/agent/memory/controls")
def get_memory_controls(
    goalId: str | None = Query(default=None, min_length=1, max_length=200),
    documentId: str | None = Query(default=None, min_length=1, max_length=200),
    learningUnitId: str | None = Query(default=None, min_length=1, max_length=200),
    studyThreadId: str | None = Query(default=None, min_length=1, max_length=200),
) -> dict[str, object]:
    """What is granted for this exact scope and what is disabled globally."""

    services = _services()
    context = _resolve(
        services.context.db_path,
        goal_id=goalId,
        document_id=documentId,
        learning_unit_id=learningUnitId,
        study_thread_id=studyThreadId,
    )
    try:
        return memory_control.list_controls(
            context, db_path=services.context.db_path
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.post("/agent/memory/grant")
def grant_memory_source(request: GrantMemoryRequest) -> dict[str, object]:
    """Explicitly authorize one existing source for this exact resolved scope."""

    services = _services()
    context = _resolve(
        services.context.db_path,
        goal_id=request.goalId,
        document_id=request.documentId,
        learning_unit_id=request.learningUnitId,
        study_thread_id=request.studyThreadId,
    )
    try:
        return memory_control.grant_source(
            context, source_ref=request.sourceRef, db_path=services.context.db_path
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.post("/agent/memory/revoke")
def revoke_memory_source(request: RevokeMemoryRequest) -> dict[str, object]:
    """Disable one source globally for all future recall; history stays."""

    services = _services()
    try:
        return memory_control.revoke_source(
            source_ref=request.sourceRef, db_path=services.context.db_path
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


__all__ = ["router"]
