"""Thin API for product goals, intent versions, lifecycle, plans and progress.

This layer only validates the request, calls the application services and maps
errors. It never imports ``app.storage`` (architecture gate G10), never holds a
transaction and never writes SQL.

Two routers' worth of behavior live here on purpose: goal planning and the
goal-facing progress/report reads. External-learning *writes* still go through
W1's ``activity_service.record_external_learning`` — the parser in front of it is
the only addition.

Router registration is owned by W0 (``app/api/router.py``); until that lands the
router is not reachable through ``app.main:app``. Tests mount it directly.

Every write is ``POST`` on purpose: the frozen transport (``lib/transport.ts``)
supports ``GET``/``POST`` only, and there is no patch path in it.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from app.services import activity_service
from app.services import external_learning_service as learning_service
from app.services import goal_intent_service as service
from app.services import goal_objective_service as objectives
from app.services import goal_progress_service as progress_service

router = APIRouter(tags=["goals"])

GoalKind = Literal["exam", "project", "open_learning"]
LifecycleStatus = Literal["active", "paused", "completed", "archived"]
TaskStatus = Literal["todo", "in_progress", "done", "skipped", "cancelled"]
PhaseStatus = Literal["planned", "active", "completed", "skipped"]


class CreateGoalRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    goalKind: GoalKind
    shortName: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=4000)
    deadline: str | None = Field(default=None, max_length=10)
    weeklyBudgetMinutes: int | None = Field(default=None, ge=1)
    completionCriteria: str | None = Field(default=None, max_length=2000)
    # Optional client-chosen request identifier. The service uses it as the goal
    # identity: the same id with the same normalized intent is a replay and
    # returns the existing goal; a different intent is an IDEMPOTENCY_CONFLICT.
    # Omitted → the server generates the id, exactly as before this field
    # existed. Nothing about the response shape depends on it.
    #
    # The charset is an allow-list because this id is interpolated into
    # ``GET /api/goals/{goal_id}``: a ``/`` or ``?`` would create a goal that can
    # be written but never read back (contract 5). ``\w`` is Unicode-aware, so
    # word characters — ASCII letters/digits, ``_``, and CJK — are accepted
    # together with ``.``, ``:`` and ``-``; separators, whitespace and URL
    # punctuation are rejected with 422 before any write happens.
    goalId: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[\w.:-]+$"
    )


class UpdateIntentRequest(BaseModel):
    """Every field is optional: omitted means "keep the current value"."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    shortName: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=4000)
    goalKind: GoalKind | None = None
    deadline: str | None = Field(default=None, max_length=10)
    weeklyBudgetMinutes: int | None = Field(default=None, ge=1)
    completionCriteria: str | None = Field(default=None, max_length=2000)
    expectedVersionNo: int | None = Field(default=None, ge=1)


class LifecycleRequest(BaseModel):
    status: LifecycleStatus
    note: str | None = Field(default=None, max_length=1000)
    expectedStatus: LifecycleStatus | None = None


class CompletionConfirmationRequest(BaseModel):
    """Explicitly confirm the completion criteria the user has looked at.

    ``expectedIntentVersionNo`` is required by the contract, but it is declared
    optional here so a missing field answers with the frozen
    ``INVALID_COMPLETION_CONFIRMATION`` code instead of FastAPI's own validation
    shape; the service rejects it before any write.
    """

    expectedIntentVersionNo: int | None = None
    expectedConfirmationNo: int | None = None


class LinkEvidenceRequest(BaseModel):
    """Link already sealed capability versions the user picked, by exact ID.

    Both lists are required: the caller names the versions and the document scope
    the goal covers. Nothing is inferred from activity, and a blank identifier is
    a 422 before any write reaches the strict model.

    ``documentIds`` may be empty (#719): a material-free ObjectiveVersion names
    no document, so its link identity is the version itself. An empty scope
    claims no document and can never cover a material-bearing version.
    """

    objectiveVersionIds: list[str] = Field(min_length=1, max_length=32)
    documentIds: list[str] = Field(max_length=64)

    @field_validator("objectiveVersionIds", "documentIds")
    @classmethod
    def _no_blank_identifiers(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("identifiers must be nonempty")
        return values


class CapabilityRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    sortOrder: int | None = 0


class PhaseRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: PhaseStatus = "planned"
    sortOrder: int | None = 0
    startOn: str | None = Field(default=None, max_length=10)
    endOn: str | None = Field(default=None, max_length=10)


class PlanTaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    phaseId: str | None = Field(default=None, max_length=200)
    capabilityId: str | None = Field(default=None, max_length=200)
    dueOn: str | None = Field(default=None, max_length=10)
    estimatedMinutes: int | None = Field(default=None, ge=1)
    sortOrder: int | None = None


class ProposePlanRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    tasks: list[PlanTaskInput] = Field(default_factory=list)


class UpdatePlanTaskRequest(BaseModel):
    status: TaskStatus | None = None
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    dueOn: str | None = Field(default=None, max_length=10)
    estimatedMinutes: int | None = Field(default=None, ge=1)
    expectedStatus: TaskStatus | None = None


_INTENT_FIELDS = {
    "name": "name",
    "shortName": "short_name",
    "description": "description",
    "goalKind": "goal_kind",
    "deadline": "deadline",
    "weeklyBudgetMinutes": "weekly_budget_minutes",
    "completionCriteria": "completion_criteria",
}

_TASK_FIELDS = {
    "status": "status",
    "title": "title",
    "description": "description",
    "dueOn": "due_on",
    "estimatedMinutes": "estimated_minutes",
}


class ExternalResourceRef(BaseModel):
    kind: Literal["note", "document", "reading", "lesson", "openui", "practice", "review"]
    id: str = Field(min_length=1, max_length=200)
    revision: str | None = Field(default=None, max_length=200)


class ParseExternalReportRequest(BaseModel):
    rawText: str = Field(min_length=1)
    referenceDate: str | None = Field(default=None, max_length=10)


class RecordExternalReportRequest(BaseModel):
    rawText: str = Field(min_length=1)
    dedupeKey: str = Field(min_length=1, max_length=200)
    occurredOn: str | None = Field(default=None, max_length=10)
    timezone: str | None = Field(default=None, max_length=64)
    reportedAt: str | None = Field(default=None, max_length=64)
    activityId: str | None = Field(default=None, max_length=200)
    resourceRef: ExternalResourceRef | None = None
    durationMinutes: int | None = Field(default=None, ge=1)
    topics: list[str] | None = None
    referenceDate: str | None = Field(default=None, max_length=10)
    # Provenance (#118), optional for the same reason as on
    # ``ExternalLearningRequest``: the rule lives in ``activity_service``.
    platform: str | None = None
    sourceUrl: str | None = None


def _reference_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_EXTERNAL_RECORD",
                "message": "参考日期必须是本地日历日 YYYY-MM-DD。",
            },
        ) from exc


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except (service.GoalError, activity_service.ActivityError) as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


def _provided(body: BaseModel, mapping: dict[str, str]) -> dict[str, Any]:
    """Map only the fields the caller actually sent (``None`` clears optional ones)."""
    sent = body.model_fields_set
    return {
        target: getattr(body, source)
        for source, target in mapping.items()
        if source in sent
    }


@router.post("/goals")
def create_goal(body: CreateGoalRequest):
    return _call(
        service.create_goal,
        name=body.name,
        goal_kind=body.goalKind,
        short_name=body.shortName,
        description=body.description,
        deadline=body.deadline,
        weekly_budget_minutes=body.weeklyBudgetMinutes,
        completion_criteria=body.completionCriteria,
        goal_id=body.goalId,
    )


@router.get("/goals")
def list_goals(lifecycle: LifecycleStatus | None = Query(default=None)):
    return _call(service.list_goals, lifecycle_status=lifecycle)


# Declared before ``/goals/{goal_id}`` so the literal paths are not swallowed.
@router.get("/goals/progress")
def goal_progress_overview():
    return _call(progress_service.read_goal_progress_overview)


@router.get("/goals/budget-conflicts")
def budget_conflicts(
    availableWeeklyMinutes: int | None = Query(default=None, ge=1),
):
    return _call(
        progress_service.read_budget_conflicts,
        available_weekly_minutes=availableWeeklyMinutes,
    )


@router.get("/goals/evidence-candidates")
def evidence_candidates():
    """Sealed versions the user may link to a goal, by material or by version."""
    return _call(objectives.read_evidence_candidates)


@router.get("/goals/{goal_id}/progress")
def goal_progress(goal_id: str):
    return _call(progress_service.read_goal_progress, goal_id)


@router.post("/external-learning-reports/parse")
def parse_external_report(body: ParseExternalReportRequest):
    """Preview the deterministic parse. No row is written."""
    try:
        return learning_service.parse_external_learning_report(
            body.rawText, reference_date=_reference_date(body.referenceDate)
        )
    except activity_service.ActivityError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


@router.post("/external-learning-reports")
def record_external_report(body: RecordExternalReportRequest):
    """Parse the learner's words, then write once through W1's activity service."""
    resource = None if body.resourceRef is None else body.resourceRef.model_dump()
    write = _call(
        learning_service.record_external_learning_report,
        raw_text=body.rawText,
        dedupe_key=body.dedupeKey,
        occurred_on=body.occurredOn,
        timezone=body.timezone,
        reported_at=body.reportedAt,
        activity_id=body.activityId,
        resource=resource,
        duration_minutes=body.durationMinutes,
        topics=body.topics,
        reference_date=_reference_date(body.referenceDate),
        platform=body.platform,
        source_url=body.sourceUrl,
    )
    return {
        "status": write.status,
        "parse": write.parse,
        "activity": write.activity,
        "record": write.record,
        # Explicit: the record is the learner's claim, not a verified result.
        "verification": "not_verified",
        "capabilityClaim": None,
    }


@router.get("/goals/{goal_id}")
def get_goal(goal_id: str):
    return _call(service.get_goal, goal_id)


@router.post("/goals/{goal_id}/intent")
def update_intent(goal_id: str, body: UpdateIntentRequest):
    # ``model_fields_set`` separates "omitted → keep" from "sent as null → clear";
    # the service uses its ``UNSET`` sentinel for the first case.
    changes = _provided(body, _INTENT_FIELDS)
    return _call(
        service.update_goal,
        goal_id,
        **changes,
        expected_version_no=body.expectedVersionNo,
    )


@router.post("/goals/{goal_id}/lifecycle")
def change_lifecycle(goal_id: str, body: LifecycleRequest):
    return _call(
        service.change_lifecycle,
        goal_id,
        target_status=body.status,
        note=body.note,
        expected_status=body.expectedStatus,
    )


@router.post("/goals/{goal_id}/completion-confirmation")
def confirm_completion(goal_id: str, body: CompletionConfirmationRequest):
    """Append a confirmation of the current intent version (ADR 2026-11-08).

    Additive: ``change_lifecycle`` keeps owning the transition, and its
    ``completed → completed = UNCHANGED`` answer is unchanged.
    """
    return _call(
        service.confirm_completion,
        goal_id,
        expected_intent_version_no=body.expectedIntentVersionNo,
        expected_confirmation_no=body.expectedConfirmationNo,
    )


@router.post("/goals/{goal_id}/evidence-links")
def link_evidence(goal_id: str, body: LinkEvidenceRequest):
    """Explicitly bind already sealed capability versions to this goal (#392).

    The write, its scope check and the evidence read-back are owned by
    ``goal_objective_service.link_goal_objective_versions``; this handler only
    adapts the request and maps the frozen error codes.
    """
    return _call(
        objectives.link_goal_objective_versions,
        goal_id,
        objective_version_ids=tuple(body.objectiveVersionIds),
        document_ids=tuple(body.documentIds),
    )


@router.post("/goals/{goal_id}/capabilities")
def create_capability(goal_id: str, body: CapabilityRequest):
    return _call(
        service.create_capability,
        goal_id,
        name=body.name,
        description=body.description,
        sort_order=body.sortOrder,
    )


@router.post("/goals/{goal_id}/phases")
def create_phase(goal_id: str, body: PhaseRequest):
    return _call(
        service.create_phase,
        goal_id,
        name=body.name,
        description=body.description,
        status=body.status,
        sort_order=body.sortOrder,
        start_on=body.startOn,
        end_on=body.endOn,
    )


@router.post("/goals/{goal_id}/plans")
def propose_plan(goal_id: str, body: ProposePlanRequest):
    return _call(
        service.propose_plan,
        goal_id,
        title=body.title,
        summary=body.summary,
        tasks=[task.model_dump() for task in body.tasks],
    )


@router.post("/goals/{goal_id}/plans/{revision_id}/accept")
def accept_plan(goal_id: str, revision_id: str):
    return _call(service.accept_plan, goal_id, proposal_revision_id=revision_id)


@router.get("/goals/{goal_id}/plans/{revision_id}/tasks")
def list_plan_tasks(goal_id: str, revision_id: str):
    result = _call(service.list_plan_tasks, revision_id)
    if result["goalId"] != goal_id:
        raise HTTPException(
            status_code=404,
            detail={"code": "RESOURCE_NOT_FOUND", "message": "计划版本不属于该目标。"},
        )
    return result


@router.get("/goals/{goal_id}/plan-tasks/{task_id}")
def get_plan_task(goal_id: str, task_id: str):
    task = _call(service.get_plan_task, task_id)
    if task["goalId"] != goal_id:
        raise HTTPException(
            status_code=404,
            detail={"code": "RESOURCE_NOT_FOUND", "message": "计划任务不属于该目标。"},
        )
    return task


@router.post("/goals/{goal_id}/plan-tasks/{task_id}")
def update_plan_task(goal_id: str, task_id: str, body: UpdatePlanTaskRequest):
    changes = _provided(body, _TASK_FIELDS)
    if "status" in changes and changes["status"] is None:
        changes.pop("status")
    # The goal in the path is part of the request identity; the application
    # layer refuses a mismatched pair inside the write transaction.
    return _call(
        service.update_plan_task,
        goal_id,
        task_id,
        **changes,
        expected_status=body.expectedStatus,
    )
