"""Agent run / event / action / conversation API (thin).

This module only validates input, calls the Application layer and maps error
codes to HTTP status. It contains no business rule, opens no connection and
imports no storage module (gate G10). The router is **not** registered here:
``app/api/router.py`` belongs to W0, which adds the single ``include_router``
line when the durable store exists.

Async shape fixed by the frozen IPC transport: ``POST /agent/runs`` returns
202 immediately with a run id; progress is read with
``GET /agent/runs/{id}/events?after=N``; cancellation is its own POST so the
business run is never tied to one request's lifetime.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.services import desktop_config_service as config_service
from app.services.agent.action_dispatcher import (
    ActionDispatcher,
    WriteCommand,
    WriteTarget,
)
from app.services.agent.authorization import AuthorizationError
from app.services.agent.run_events import (
    DEFAULT_EVENT_PAGE_SIZE,
    MAX_EVENT_PAGE_SIZE,
    read_page,
)
from app.services.agent.run_service import AgentError, RunService
from app.services.agent.runtime_adapter import RuntimeUnavailable
from app.services.agent.usage_service import (
    DEFAULT_CALL_PAGE,
    MAX_CALL_PAGE,
    ProfileNotConfigured,
)
from app.services.agent.wiring import (
    AgentServices,
    AgentUnavailable,
    get_services,
    peek_services,
)

router = APIRouter(tags=["agent"])

_ERROR_STATUS: dict[str, int] = {
    "RESOURCE_NOT_FOUND": 404,
    "SOURCE_UNAVAILABLE": 503,
    "REVISION_CONFLICT": 409,
    "STALE_CONTEXT": 409,
    "AUTHORIZATION_REQUIRED": 403,
    # A credential was sent and refused (gateway 401/403). Distinct from
    # MODEL_NOT_CONFIGURED (nothing configured) and PROVIDER_UNAVAILABLE (down).
    "AUTH_INVALID": 401,
    "MODEL_NOT_CONFIGURED": 503,
    "PROVIDER_UNAVAILABLE": 502,
    "MODEL_CAPABILITY_UNSUPPORTED": 400,
    "IDEMPOTENCY_CONFLICT": 409,
    "RUN_INTERRUPTED": 409,
    "RUN_CANCELLED": 409,
    "MIGRATION_REQUIRED": 503,
    "MIGRATION_FAILED": 503,
}


# Machine-readable ``reason`` codes attached to an existing frozen error code.
# They never add a new code: the code table (``DESKTOP_V1_CONTRACTS.md`` §1.5) is
# frozen, but two 503s that mean different things must still be distinguishable.
REASON_NO_RUNTIME = "no_runtime"
REASON_NO_PROFILE = "no_profile"
REASON_NO_CREDENTIAL = "no_credential"


class _RuntimeNotAssembled(RuntimeUnavailable):
    """No runtime adapter exists in this process (nothing is wired).

    Same frozen domain code as :class:`RuntimeUnavailable`
    (``MODEL_NOT_CONFIGURED`` → 503), so the code table, the status and the
    frontend ``ERROR_CODES`` set are unchanged. What is new is ``detail.reason``:
    without it, "this build has no runtime" and "no credential is configured"
    arrive at the UI as the same response.
    """

    detail = {"reason": REASON_NO_RUNTIME}


def _http_error(exc: AgentError) -> HTTPException:
    """One place that turns a frozen domain code into a status + body."""

    code = getattr(exc, "code", "SOURCE_UNAVAILABLE")
    body: dict[str, object] = {"code": code, "message": str(exc)}
    body.update(getattr(exc, "detail", {}) or {})
    return HTTPException(status_code=_ERROR_STATUS.get(code, 500), detail=body)


def _terminal_payload(services: AgentServices, record) -> dict[str, object] | None:
    """Payload of the run's terminal event, if it has one.

    The run row stores the domain code; the HTTP status and provider code live in
    the terminal event (no schema change needed), so they are read back here.
    """

    if record.last_seq <= 0:
        return None
    events = services.store.list_events(
        record.id, after_seq=record.last_seq - 1, limit=1
    )
    if not events:
        return None
    payload = getattr(events[0], "payload", None)
    return dict(payload) if isinstance(payload, dict) else None


def _run_response(services: AgentServices, record) -> "RunResponse":
    return RunResponse.of(record, _terminal_payload(services, record))


def _services() -> AgentServices:
    try:
        return get_services()
    except AgentUnavailable as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class TargetPayload(BaseModel):
    resourceId: str = Field(min_length=1)
    expectedRevision: int = Field(ge=1)


class RunCreateRequest(BaseModel):
    """``conversationId`` is optional: a new conversation is created on demand."""

    conversationId: str | None = None
    input: str = Field(min_length=1)
    profileId: str | None = None
    runtimeKind: str | None = None
    context: dict[str, object] = Field(default_factory=dict)
    idempotencyKey: str | None = None


class RunResponse(BaseModel):
    runId: str
    conversationId: str
    state: str
    runtimeKind: str
    finishReason: str | None = None
    errorCode: str | None = None
    errorMessage: str | None = None
    # Provider-level diagnostics from the terminal event, so the UI can say
    # "网关 401" without reading the whole event stream. Null when the run did
    # not fail at the provider.
    httpStatus: int | None = None
    providerCode: str | None = None
    lastSeq: int
    createdAt: str
    updatedAt: str

    @classmethod
    def of(cls, record, terminal_payload: dict | None = None) -> "RunResponse":
        payload = terminal_payload or {}
        http_status = payload.get("httpStatus")
        provider_code = payload.get("providerCode")
        return cls(
            runId=record.id,
            conversationId=record.conversation_id,
            state=record.state,
            runtimeKind=record.runtime_kind,
            finishReason=record.finish_reason,
            errorCode=record.error_code,
            errorMessage=record.error_message,
            httpStatus=http_status if isinstance(http_status, int) else None,
            providerCode=provider_code if isinstance(provider_code, str) else None,
            lastSeq=record.last_seq,
            createdAt=record.created_at.isoformat(),
            updatedAt=record.updated_at.isoformat(),
        )


class EventPageResponse(BaseModel):
    runId: str
    events: list[dict[str, object]]
    nextCursor: int
    hasMore: bool


class CancelRequest(BaseModel):
    reason: str = Field(default="user", max_length=200)


class ConfirmRequest(BaseModel):
    actionCategory: str | None = None


class RejectRequest(BaseModel):
    reason: str = Field(default="user", max_length=200)


class MessagePageResponse(BaseModel):
    conversationId: str
    messages: list[dict[str, object]]
    nextCursor: int
    hasMore: bool


class DispatchRequest(BaseModel):
    runId: str = Field(min_length=1)
    toolName: str = Field(min_length=1)
    commandId: str = Field(min_length=1)
    idempotencyKey: str = Field(min_length=1)
    payload: dict[str, object] = Field(default_factory=dict)
    target: TargetPayload | None = None
    authorizationRef: str = ""


class DispatchResponse(BaseModel):
    status: Literal["applied", "already_applied"]
    resourceIds: list[str]
    revisions: dict[str, int]
    actionId: str


class ToolListResponse(BaseModel):
    tools: list[dict[str, object]]


class AgentCapabilityResponse(BaseModel):
    """What this build can actually do, as three independent facts.

    They must never be collapsed into one boolean: "a key is stored" says
    nothing about whether a runtime was assembled, and the UI that treated them
    as equal showed "ready" to every user who had a key configured.
    """

    runtime_ready: bool
    profile_ready: bool
    credential_configured: bool
    # Dominant blocking fact (``no_runtime`` / ``no_profile`` /
    # ``no_credential``), or null when everything is in place.
    reason: str | None = None


class UsageResponse(BaseModel):
    summary: dict[str, object]
    calls: list[dict[str, object]]
    nextCursor: str | None = None
    hasMore: bool = False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/agent/runs", response_model=RunResponse, status_code=202)
def create_run(request: RunCreateRequest, response: Response) -> RunResponse:
    """Create a run and hand it to the configured runtime.

    Nothing is created when no runtime or profile is configured: the endpoint
    must not leave a ``queued`` run that can never start.
    """

    services = _services()
    adapter = services.runtimes.get(request.runtimeKind)
    if adapter is None:
        raise _http_error(
            _RuntimeNotAssembled(
                "no agent runtime is configured; DSH integration is not authorized yet"
            )
        )
    profile_id = request.profileId
    if profile_id is None:
        profiles = services.profiles.list()
        if not profiles:
            raise _http_error(
                ProfileNotConfigured(
                    "no provider profile is configured for agent runs",
                    detail={"reason": REASON_NO_PROFILE},
                )
            )
        profile_id = profiles[0].profile_id
    try:
        snapshot = services.profiles.snapshot(profile_id)
    except AgentError as exc:
        raise _http_error(exc) from exc

    if request.conversationId:
        conversation = services.conversations.get(request.conversationId)
    else:
        conversation = services.conversations.create(title=request.input[:60])
    services.conversations.append(
        conversation.id, role="user", content=request.input
    )

    runs: RunService = services.runs
    record = runs.create_run(
        conversation_id=conversation.id,
        user_input=request.input,
        runtime_kind=str(getattr(adapter, "kind", "unknown")),
        config=snapshot,
        context=request.context,
    )
    record = runs.start_run(
        record.id,
        adapter=adapter,
        tool_names=services.catalog.names(),
        conversation=(),
    )
    response.headers["Location"] = f"/api/agent/runs/{record.id}"
    return _run_response(services, record)


@router.get("/agent/runs/{run_id}", response_model=RunResponse)
def get_run(run_id: str) -> RunResponse:
    services = _services()
    try:
        return _run_response(services, services.runs.get_run(run_id))
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.get("/agent/runs/{run_id}/events", response_model=EventPageResponse)
def get_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=DEFAULT_EVENT_PAGE_SIZE, ge=1, le=MAX_EVENT_PAGE_SIZE),
) -> EventPageResponse:
    services = _services()
    try:
        services.runs.get_run(run_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    page = read_page(services.store, run_id, after=after, limit=limit)
    return EventPageResponse(
        runId=run_id,
        events=[event.to_wire() for event in page.events],
        nextCursor=page.next_cursor,
        hasMore=page.has_more,
    )


@router.post("/agent/runs/{run_id}/cancel", response_model=RunResponse)
def cancel_run(run_id: str, request: CancelRequest | None = None) -> RunResponse:
    services = _services()
    reason = (request.reason if request else "user") or "user"
    try:
        return _run_response(services, services.runs.cancel(run_id, reason=reason))
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.post("/agent/actions/{action_id}/confirm")
def confirm_action(action_id: str, request: ConfirmRequest | None = None) -> dict[str, object]:
    services = _services()
    dispatcher: ActionDispatcher = services.dispatcher
    try:
        return dict(
            dispatcher.confirm(
                action_id,
                action_category=request.actionCategory if request else None,
            )
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.post("/agent/actions/{action_id}/reject")
def reject_action(action_id: str, request: RejectRequest | None = None) -> dict[str, object]:
    services = _services()
    try:
        record = services.dispatcher.reject(
            action_id, reason=(request.reason if request else "user")
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return {"actionId": record.id, "status": record.status}


@router.post("/agent/actions/dispatch", response_model=DispatchResponse)
def dispatch_action(request: DispatchRequest) -> DispatchResponse:
    """Server-side dispatch entry.

    It exists so a confirmation can be exercised end to end and so a future
    in-process runtime can call the same path. It is not a client write API:
    the client confirms a proposal, it does not compose commands.
    """

    services = _services()
    command = WriteCommand(
        command_id=request.commandId,
        idempotency_key=request.idempotencyKey,
        payload=request.payload,
        target=None
        if request.target is None
        else WriteTarget(
            resource_id=request.target.resourceId,
            expected_revision=request.target.expectedRevision,
        ),
        authorization_ref=request.authorizationRef,
    )
    try:
        result = services.dispatcher.dispatch(
            run_id=request.runId, tool_name=request.toolName, command=command
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return DispatchResponse(
        status=result.status,
        resourceIds=list(result.resource_ids),
        revisions=dict(result.revisions),
        actionId=result.action_id,
    )


@router.get("/agent/profiles")
def list_profiles() -> dict[str, object]:
    """Configured provider profiles, without any credential material."""

    services = _services()
    return {"profiles": services.profiles.public_views()}


@router.get("/agent/capability", response_model=AgentCapabilityResponse)
def get_capability() -> AgentCapabilityResponse:
    """Read-only readiness facts for the Agent panel.

    Side-effect free: it creates no run, conversation or row, and it reads no
    credential material — ``credential_configured`` is the same
    "a key is stored" boolean ``GET /api/desktop/config/status`` already reports.
    A process with no composition at all answers honestly (nothing is ready)
    instead of failing, because an unreadable capability is exactly the state
    the panel must not confuse with "ready".
    """

    services = peek_services()
    runtime_ready = bool(services.runtimes.kinds()) if services is not None else False
    if services is None:
        profile_ready = False
    else:
        profile_ready = len(services.profiles.list()) > 0
    credential_configured = config_service.build_config_status(
        config_service.load_config()
    ).configured

    if not runtime_ready:
        reason = REASON_NO_RUNTIME
    elif not profile_ready:
        reason = REASON_NO_PROFILE
    elif not credential_configured:
        reason = REASON_NO_CREDENTIAL
    else:
        reason = None

    return AgentCapabilityResponse(
        runtime_ready=runtime_ready,
        profile_ready=profile_ready,
        credential_configured=credential_configured,
        reason=reason,
    )


@router.get("/agent/tools", response_model=ToolListResponse)
def list_tools() -> ToolListResponse:
    services = _services()
    return ToolListResponse(tools=[spec.public_view() for spec in services.catalog.all()])


@router.get("/agent/runs/{run_id}/usage", response_model=UsageResponse)
def get_usage(
    run_id: str,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_CALL_PAGE, ge=1, le=MAX_CALL_PAGE),
) -> UsageResponse:
    services = _services()
    try:
        services.runs.get_run(run_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    page = services.usage.page(run_id, cursor=cursor, limit=limit)
    return UsageResponse(
        summary=services.usage.summary(run_id),
        calls=list(page.to_wire()["calls"]),
        nextCursor=page.next_cursor,
        hasMore=page.has_more,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=MessagePageResponse)
def list_messages(
    conversation_id: str,
    cursor: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> MessagePageResponse:
    services = _services()
    try:
        page = services.conversations.list_messages(
            conversation_id, after_seq=cursor, limit=limit
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return MessagePageResponse(
        conversationId=conversation_id,
        messages=page.to_wire()["messages"],
        nextCursor=page.next_cursor,
        hasMore=page.has_more,
    )


__all__ = ["router"]
