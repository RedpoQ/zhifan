"""Thin API for review sessions, follow-up checks and the legacy projection.

This layer only validates the request shape, calls the application layer and
maps errors. It never imports ``app.storage`` (gate G10), never holds a
transaction and never writes SQL. The database path comes from
``review_session_service.default_db_path()``.

Router registration in ``app/api/router.py`` belongs to W0, so this module is not
reachable through ``app.main:app`` yet; tests mount it on a local app.

Shape notes:

* prompts, hints, responses and teaching segments are separate resources, in the
  same way their tables are separate. There is no "submit grade" endpoint;
* ``completed`` never returns ``mastered``. Responses and sessions always carry
  explicit ``null`` for ``verification`` / ``mastery``;
* the legacy endpoints are read-only: they expose the two old shapes and the
  service that still owns their state, and they refuse writes at the routing
  level.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import legacy_review_adapter as legacy
from app.services import review_schedule_projection as schedule_projection
from app.services import review_session_service as service
from app.services.artifact_followup_service import OPENUI_RESPONSE_KEY_PREFIX

router = APIRouter(tags=["review"])

ScopeKind = Literal["concept", "note", "resource_section", "capability", "phase"]
Interaction = Literal["recall", "explain", "apply", "code", "text"]
PromptOrigin = Literal["user", "model", "instrument"]
SelfAssessment = Literal["understood", "partial", "unsure"]
ResponseSourceType = Literal["user_report", "app_observed", "model_inference"]
TeachingArtifactKind = Literal["note", "lesson", "openui", "document"]
ScheduleState = Literal["scheduled", "deferred", "ignored", "reviewed"]
CloseState = Literal["completed", "abandoned"]


class CreateSessionRequest(BaseModel):
    scopeKind: ScopeKind
    scope: dict[str, Any] = Field(default_factory=dict)
    activityId: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    idempotencyKey: str | None = Field(default=None, max_length=200)


class TransitionRequest(BaseModel):
    expectedRevision: int = Field(ge=1)
    state: CloseState = "completed"


class PromptRequest(BaseModel):
    interaction: Interaction
    body: str = Field(min_length=1)
    origin: PromptOrigin = "user"
    originRef: str | None = Field(default=None, max_length=200)
    dedupeKey: str | None = Field(default=None, max_length=200)


class HintRequest(BaseModel):
    body: str = Field(min_length=1)
    promptId: str | None = Field(default=None, max_length=200)
    level: int | None = Field(default=None, ge=1)
    revealedAt: str | None = Field(default=None, max_length=64)
    dedupeKey: str | None = Field(default=None, max_length=200)


class ResponseRequest(BaseModel):
    body: str = Field(min_length=1)
    promptId: str | None = Field(default=None, max_length=200)
    selfAssessment: SelfAssessment | None = None
    sourceType: ResponseSourceType = "user_report"
    hintUsed: bool | None = None
    occurredAt: str | None = Field(default=None, max_length=64)
    observationId: str | None = Field(default=None, max_length=200)
    dedupeKey: str | None = Field(default=None, max_length=200)


FeedbackSource = Literal["model_inference", "user_report"]
FeedbackVerdict = Literal["correct", "partial", "wrong", "unknown"]


class FeedbackRequest(BaseModel):
    body: str = Field(min_length=1)
    sourceType: FeedbackSource = "model_inference"
    verdict: FeedbackVerdict | None = None
    modelRef: str | None = Field(default=None, max_length=200)
    producedAt: str | None = Field(default=None, max_length=64)
    dedupeKey: str | None = Field(default=None, max_length=200)


class TeachingSegmentRequest(BaseModel):
    reason: str = Field(min_length=1)
    artifactKind: TeachingArtifactKind | None = None
    artifactId: str | None = Field(default=None, max_length=200)
    draftRef: str | None = Field(default=None, max_length=200)
    dedupeKey: str | None = Field(default=None, max_length=200)


class CloseTeachingSegmentRequest(BaseModel):
    endedAt: str | None = Field(default=None, max_length=64)


class ScheduleRequest(BaseModel):
    dueAt: str | None = Field(default=None, max_length=64)
    dedupeKey: str | None = Field(default=None, max_length=200)


class UpdateScheduleRequest(BaseModel):
    state: ScheduleState
    expectedRevision: int = Field(ge=1)
    dueAt: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=400)


class DeferScheduleRequest(BaseModel):
    expectedRevision: int = Field(ge=1)
    dueAt: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=400)


class IgnoreScheduleRequest(BaseModel):
    expectedRevision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=400)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.ReviewSessionError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


def _parse_states(raw: str | None) -> tuple[str, ...] | None:
    """Keep the wire format a plain comma list; the service owns validation.

    Omitting the parameter means "every state", so the legacy listing stays
    identical for existing callers.
    """
    if raw is None:
        return None
    return tuple(part.strip() for part in raw.split(","))


@router.post("/review-sessions")
def create_session(body: CreateSessionRequest):
    return _call(
        service.create_session,
        scope_kind=body.scopeKind,
        scope=body.scope,
        activity_id=body.activityId,
        title=body.title,
        idempotency_key=body.idempotencyKey,
    )


@router.get("/review-sessions")
def list_sessions(
    scopeKind: ScopeKind | None = None,
    states: str | None = Query(
        default=None,
        description="逗号分隔的会话状态；省略时返回全部状态（旧行为）。",
    ),
    limit: int = Query(default=50, ge=1, le=200),
):
    return {
        "sessions": _call(
            service.list_sessions,
            scope_kind=scopeKind,
            states=_parse_states(states),
            limit=limit,
        )
    }


@router.get("/review-sessions/{session_id}")
def get_session(session_id: str):
    return _call(service.get_session, session_id)


@router.post("/review-sessions/{session_id}/activate")
def activate_session(session_id: str, body: TransitionRequest):
    return _call(
        service.activate_session, session_id, expected_revision=body.expectedRevision
    )


@router.post("/review-sessions/{session_id}/close")
def close_session(session_id: str, body: TransitionRequest):
    return _call(
        service.close_session,
        session_id,
        expected_revision=body.expectedRevision,
        state=body.state,
    )


@router.post("/review-sessions/{session_id}/prompts")
def record_prompt(session_id: str, body: PromptRequest):
    return _call(
        service.record_prompt,
        session_id,
        interaction=body.interaction,
        body=body.body,
        origin=body.origin,
        origin_ref=body.originRef,
        dedupe_key=body.dedupeKey,
    )


@router.post("/review-sessions/{session_id}/hints")
def record_hint(session_id: str, body: HintRequest):
    return _call(
        service.record_hint,
        session_id,
        body=body.body,
        prompt_id=body.promptId,
        level=body.level,
        revealed_at=body.revealedAt,
        dedupe_key=body.dedupeKey,
    )


@router.post("/review-sessions/{session_id}/responses")
def record_response(session_id: str, body: ResponseRequest):
    if body.dedupeKey is not None and body.dedupeKey.startswith(OPENUI_RESPONSE_KEY_PREFIX):
        raise HTTPException(status_code=422, detail={
            "code": "INVALID_RESPONSE", "message": "题卡作答回执的去重键由题卡入口生成。",
        })
    return _call(
        service.record_response,
        session_id,
        body=body.body,
        prompt_id=body.promptId,
        self_assessment=body.selfAssessment,
        source_type=body.sourceType,
        hint_used=body.hintUsed,
        occurred_at=body.occurredAt,
        observation_id=body.observationId,
        dedupe_key=body.dedupeKey,
    )


@router.post("/review-sessions/{session_id}/responses/{response_id}/feedback")
def record_feedback(session_id: str, response_id: str, body: FeedbackRequest):
    return _call(
        service.record_feedback,
        response_id,
        session_id=session_id,
        body=body.body,
        source_type=body.sourceType,
        verdict=body.verdict,
        model_ref=body.modelRef,
        produced_at=body.producedAt,
        dedupe_key=body.dedupeKey,
    )


@router.post("/review-sessions/{session_id}/teaching-segments")
def open_teaching_segment(session_id: str, body: TeachingSegmentRequest):
    return _call(
        service.open_teaching_segment,
        session_id,
        reason=body.reason,
        artifact_kind=body.artifactKind,
        artifact_id=body.artifactId,
        draft_ref=body.draftRef,
        dedupe_key=body.dedupeKey,
    )


@router.post("/review-sessions/{session_id}/teaching-segments/{segment_id}/close")
def close_teaching_segment(
    session_id: str, segment_id: str, body: CloseTeachingSegmentRequest | None = None
):
    return _call(
        service.close_teaching_segment,
        session_id,
        segment_id,
        ended_at=None if body is None else body.endedAt,
    )


@router.get("/review-sessions/{session_id}/next-suggestion")
def next_suggestion(session_id: str, dueAt: str | None = None):
    return _call(service.suggest_next_check, session_id, due_at=dueAt)


@router.post("/review-sessions/{session_id}/schedules")
def schedule_next_check(session_id: str, body: ScheduleRequest):
    return _call(
        service.schedule_next_check,
        session_id,
        due_at=body.dueAt,
        dedupe_key=body.dedupeKey,
    )


@router.get("/review-schedules")
def list_schedules(
    sessionId: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    return {
        "schedules": _call(
            service.list_schedules, session_id=sessionId, limit=limit
        )
    }


@router.get("/review/today-checks")
def today_checks(
    limit: int = Query(default=schedule_projection.DEFAULT_LIMIT, ge=1, le=200)
):
    """The manual check schedules the today desk shows (#119).

    A projection, not a second queue: the rows, their state and their dates stay
    ``review_schedules``. The desk asks here instead of deciding due / not-yet /
    unknown on the client.
    """
    return _call(schedule_projection.read_today_checks, limit=limit)


@router.post("/review-schedules/{schedule_id}")
def update_schedule(schedule_id: str, body: UpdateScheduleRequest):
    return _call(
        service.update_schedule,
        schedule_id,
        state=body.state,
        expected_revision=body.expectedRevision,
        due_at=body.dueAt,
        reason=body.reason,
    )


@router.post("/review-schedules/{schedule_id}/defer")
def defer_schedule(schedule_id: str, body: DeferScheduleRequest):
    return _call(
        service.defer_check,
        schedule_id,
        expected_revision=body.expectedRevision,
        due_at=body.dueAt,
        reason=body.reason,
    )


@router.post("/review-schedules/{schedule_id}/ignore")
def ignore_schedule(schedule_id: str, body: IgnoreScheduleRequest):
    return _call(
        service.ignore_check,
        schedule_id,
        expected_revision=body.expectedRevision,
        reason=body.reason,
    )


@router.get("/review/legacy-tasks")
def list_legacy_tasks(
    documentId: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
):
    return _call(legacy.list_legacy_review_items, document_id=documentId, limit=limit)


@router.get("/review/legacy-tasks/{review_task_id}")
def get_legacy_task(review_task_id: str):
    item = _call(legacy.get_legacy_review_item, review_task_id=review_task_id)
    if item is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "RESOURCE_NOT_FOUND", "message": "旧复习任务不存在。"},
        )
    return item
