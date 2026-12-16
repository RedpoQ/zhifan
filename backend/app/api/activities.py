"""Thin API for learning activities, observations and external records.

This layer only validates the request, calls ``app/services/activity_service``
and maps errors. It never imports ``app.storage`` (architecture gate G10), never
holds a transaction and never writes SQL.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel, Field

from app.services import activity_service as service
from app.services.artifact_service import OPENUI_SUBMISSION_METHOD

router = APIRouter(tags=["activities"])

SourceType = Literal["user_report", "app_observed", "imported_artifact", "model_inference"]
ResourceKind = Literal["note", "document", "reading", "lesson", "openui", "practice", "review"]
ActivityKind = Literal["reading", "practice", "review", "external", "teaching"]


class ResourceRef(BaseModel):
    kind: ResourceKind
    id: str = Field(min_length=1, max_length=200)
    revision: str | None = Field(default=None, max_length=200)


class StartActivityRequest(BaseModel):
    activityKind: ActivityKind
    title: str | None = Field(default=None, max_length=200)
    status: Literal["planned", "active"] = "active"
    startedAt: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    resources: list[ResourceRef] = Field(default_factory=list)
    goalIds: list[str] = Field(default_factory=list)


class CompleteActivityRequest(BaseModel):
    status: Literal["completed", "abandoned"] = "completed"
    endedAt: str | None = Field(default=None, max_length=64)


class ObservationRequest(BaseModel):
    resourceRef: ResourceRef
    sourceType: SourceType
    method: str = Field(min_length=1, max_length=100)
    dedupeKey: str = Field(min_length=1, max_length=200)
    occurredAt: str | None = Field(default=None, max_length=64)
    observedRevision: str | None = Field(default=None, max_length=200)
    hintUsed: bool | None = None
    body: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    supersedesId: str | None = Field(default=None, max_length=200)
    expectedRevision: str | None = Field(default=None, max_length=200)


class ObservationResponse(BaseModel):
    status: Literal["applied", "already_applied"]
    observation: dict[str, Any]


class ExternalLearningRequest(BaseModel):
    rawText: str = Field(min_length=1)
    dedupeKey: str = Field(min_length=1, max_length=200)
    parsed: dict[str, Any] = Field(default_factory=dict)
    occurredOn: str | None = Field(default=None, max_length=10)
    timezone: str | None = Field(default=None, max_length=64)
    reportedAt: str | None = Field(default=None, max_length=64)
    resourceRef: ResourceRef | None = None
    activityId: str | None = Field(default=None, max_length=200)
    # Provenance (#118). Optional so a client written before them keeps working;
    # blank means "not stated" and is stored as NULL. Length and scheme are
    # checked by ``activity_service`` rather than here, so an over-long or
    # non-http value answers with the frozen INVALID_EXTERNAL_RECORD code instead
    # of FastAPI's own validation shape.
    platform: str | None = None
    sourceUrl: str | None = None


class ExternalLearningResponse(BaseModel):
    status: Literal["applied", "already_applied"]
    activity: dict[str, Any]
    record: dict[str, Any]


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.ActivityError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


@router.post("/activities")
def create_activity(body: StartActivityRequest):
    return _call(
        service.start_activity,
        activity_kind=body.activityKind,
        title=body.title,
        status=body.status,
        started_at=body.startedAt,
        timezone=body.timezone,
        resources=[resource.model_dump() for resource in body.resources],
        goal_ids=body.goalIds,
    )


@router.get("/activities/{activity_id}")
def get_activity(activity_id: str):
    return _call(service.get_activity, activity_id)


@router.post("/activities/{activity_id}/complete")
def complete_activity(activity_id: str, body: CompleteActivityRequest):
    return _call(service.complete_activity, activity_id, status=body.status, ended_at=body.endedAt)


@router.post("/activities/{activity_id}/observations", response_model=ObservationResponse)
def record_observation(activity_id: str, body: ObservationRequest):
    if body.method.strip() == OPENUI_SUBMISSION_METHOD:
        raise HTTPException(status_code=422, detail={
            "code": "INVALID_OBSERVATION_METHOD", "message": "题卡提交只能由题卡作答入口记录。",
        })
    write = _call(
        service.record_observation,
        activity_id=activity_id,
        resource=body.resourceRef.model_dump(),
        source_type=body.sourceType,
        method=body.method,
        dedupe_key=body.dedupeKey,
        occurred_at=body.occurredAt,
        observed_revision=body.observedRevision,
        hint_used=body.hintUsed,
        body=body.body,
        details=body.details,
        supersedes_id=body.supersedesId,
        expected_revision=body.expectedRevision,
    )
    return {"status": write.status, "observation": write.observation}


@router.get("/activities/{activity_id}/observations")
def list_observations(activity_id: str):
    return _call(service.list_observations, activity_id)


@router.post("/external-learning-records", response_model=ExternalLearningResponse)
def record_external_learning(body: ExternalLearningRequest):
    resource = None if body.resourceRef is None else body.resourceRef.model_dump()
    write = _call(
        service.record_external_learning,
        raw_text=body.rawText,
        dedupe_key=body.dedupeKey,
        parsed=body.parsed,
        occurred_on=body.occurredOn,
        timezone=body.timezone,
        reported_at=body.reportedAt,
        resource=resource,
        activity_id=body.activityId,
        platform=body.platform,
        source_url=body.sourceUrl,
    )
    return {"status": write.status, "activity": write.activity, "record": write.record}


@router.get("/external-learning-records/{record_id}")
def get_external_learning_record(
    record_id: Annotated[str, Path(min_length=1, max_length=200)], response: Response,
) -> dict[str, Any]:
    record = _call(service.get_external_learning_record, record_id)
    response.headers["Cache-Control"] = "no-store"
    return record


@router.get("/documents/{document_id}/legacy-observation-refs")
def list_legacy_observation_refs(document_id: str, limit: int = 100):
    return _call(service.list_legacy_observation_refs, document_id, limit=limit)
