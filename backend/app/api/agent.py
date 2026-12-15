"""Agent run / event / action / conversation API (thin).

This module only validates input, calls the Application layer and maps error
codes to HTTP status. It contains no business rule, opens no connection and
imports no storage module (gate G10). ``app/api/router.py`` mounts this
router with a single ``include_router(agent_router)``; the routes read and write
the durable store created by migration 0004.

Async shape fixed by the frozen IPC transport: ``POST /agent/runs`` returns
202 immediately with a run id; progress is read with
``GET /agent/runs/{id}/events?after=N``; cancellation is its own POST so the
business run is never tied to one request's lifetime.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException, Query, Response
from pydantic import BaseModel, Field, model_validator

from app.api.agent_drafts import to_provider_draft as _draft
from app.services import study_thread_coach_recommendation as coach_recommendation
from app.services.agent import learning_context
from app.services.agent.action_dispatcher import (
    ActionDispatcher,
    WriteCommand,
    WriteTarget,
)
from app.services.agent.provider_connectivity import ProviderConnectivity
from app.services.agent.provider_service import (
    ProviderConfigService,
)
from app.services.agent.run_command import start_conversation_run
from app.services.agent.run_events import (
    DEFAULT_EVENT_PAGE_SIZE,
    MAX_EVENT_PAGE_SIZE,
    read_page,
)
from app.services.agent.run_service import AgentError
from app.services.agent.runtime_adapter import RuntimeAssemblyState, RuntimeUnavailable
from app.services.agent.runtime_assembly import start_persisted_runtime_assembly
from app.services.agent.settings_service import (
    REASON_NO_RUNTIME,
    resolve_reason,
)
from app.services.agent.usage_service import (
    DEFAULT_CALL_PAGE,
    MAX_CALL_PAGE,
)
from app.services.agent.wiring import (
    AgentServices,
    AgentUnavailable,
    get_services,
    peek_services,
)
from app.services.study_thread_common import StudyThreadError

router = APIRouter(tags=["agent"])

_ERROR_STATUS: dict[str, int] = {
    "VALIDATION_FAILED": 422,
    "RESOURCE_NOT_FOUND": 404,
    "SOURCE_UNAVAILABLE": 503,
    "REVISION_CONFLICT": 409,
    "STALE_CONTEXT": 409,
    "AUTHORIZATION_REQUIRED": 403,
    # A credential was sent and refused (gateway 401/403). Distinct from
    # MODEL_NOT_CONFIGURED (nothing configured) and PROVIDER_UNAVAILABLE (down).
    "AUTH_INVALID": 401,
    # The credential was accepted but this model is not available to it
    # (gateway 403/404 naming the model, #173). The user's action is to pick
    # another model or check the plan, not to re-enter the key; 403 is the
    # provider's own status for it.
    "MODEL_NOT_ENTITLED": 403,
    "MODEL_NOT_CONFIGURED": 503,
    "PROVIDER_UNAVAILABLE": 502,
    "MODEL_CAPABILITY_UNSUPPORTED": 400,
    "tool_not_allowed": 400,
    "IDEMPOTENCY_CONFLICT": 409,
    "RUN_INTERRUPTED": 409,
    "RUN_CANCELLED": 409,
    "MIGRATION_REQUIRED": 503,
    "MIGRATION_FAILED": 503,
    # The run settled, but its reply could not be committed to the conversation.
    # The run is failed (never completed) so the UI cannot show a finished answer
    # that is missing from the transcript.
    "TRANSCRIPT_PERSIST_FAILED": 500,
    # One conversation, one active run: a second send is refused before it writes
    # anything, so answers cannot interleave in the transcript.
    "CONVERSATION_BUSY": 409,
    # The provider answered without any text; the run is failed, not completed.
    "EMPTY_RESPONSE": 502,
}


# Machine-readable ``reason`` codes attached to an existing frozen error code.
# They never add a new code: the code table (``DESKTOP_V1_CONTRACTS.md`` §1.5) is
# frozen, but two 503s that mean different things must still be distinguishable.
#
# The whole vocabulary -- ``no_runtime`` / ``no_profile`` / ``no_active_provider`` /
# ``no_credential`` -- and the order it is decided in are owned by
# ``app.services.agent.settings_service`` (imported above): the rule "which
# provider would run" and the reason it cannot be answered live in one place, and
# the AI features ask the same module through ``app.services.model_access``.
# Two providers and nothing selected is *not* "no credential": the user has
# configuration, they just have not said which one the Agent should use. The
# panel has to offer a choice, not a key form.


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


def _run_response(services: AgentServices, record) -> RunResponse:
    return RunResponse.of(record, _terminal_payload(services, record))


def _services() -> AgentServices:
    try:
        return get_services()
    except AgentUnavailable as exc:
        raise _http_error(exc) from exc


def _providers() -> ProviderConfigService:
    return _services().providers



# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class TargetPayload(BaseModel):
    resourceId: str = Field(min_length=1)
    expectedRevision: int = Field(ge=1)


class RunCreateRequest(BaseModel):
    """``conversationId`` is optional: a new conversation is created on demand.

    ``context`` carries **identifiers only** (``goalId``, ``documentId``,
    ``learningUnitId``, ``studyThreadId``, ``noteId``) plus the stamp the preview
    returned (``goalIntentVersionNo``, ``contentRevisionId``,
    ``materialFingerprint``, ``threadRevision``, ``noteRevision``,
    ``noteFingerprint``, ``contextFingerprint``, ``snapshotAt``).
    Text never travels this way: the API resolves the material and the thread
    through their owners, so a caller cannot inject a "material" or an
    "artifact" the user did not select. On a thread run ``conversationId`` is
    optional *and*
    non-negotiable: the thread's bound conversation is used, and a different id is
    refused before anything is written.
    """

    conversationId: str | None = None
    input: str = Field(min_length=1)
    profileId: str | None = None
    runtimeKind: str | None = None
    teachingMode: Literal["guided", "direct_answer", "independent_practice"] | None = None
    context: dict[str, object] = Field(default_factory=dict)
    idempotencyKey: str | None = None


class LearningContextPayload(BaseModel):
    """What a run will actually send about the selected goal, material and thread.

    The preview endpoint returns exactly this shape; the panel shows it before
    sending, so "what the user saw" and "what the model got" cannot drift.
    """

    goal: dict[str, object] | None = None
    material: dict[str, object] | None = None
    thread: dict[str, object] | None = None
    learningState: dict[str, object] | None = None
    recall: dict[str, object] | None = None
    stamp: dict[str, object] = Field(default_factory=dict)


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
    toolPolicy: dict[str, object] | None = None
    lastSeq: int
    createdAt: str
    updatedAt: str
    # How much of the conversation this run actually sent. Reported here (and
    # stored in the run's context) so the UI can say "only the last N turns were
    # sent" instead of the model silently seeing less than the user does.
    historyMessages: int | None = None
    historyOmitted: int | None = None
    historyHasOlder: bool | None = None
    historyTruncated: bool | None = None
    # The learning context this run actually sent, read back from the run's own
    # stored context (never re-resolved). The panel shows it as "实际发送"; null
    # when the run carried no goal/material.
    learningContext: dict[str, object] | None = None

    @classmethod
    def of(cls, record, terminal_payload: dict | None = None) -> RunResponse:
        payload = terminal_payload or {}
        http_status = payload.get("httpStatus")
        provider_code = payload.get("providerCode")
        history = None
        if isinstance(record.context, Mapping):
            candidate = record.context.get("history")
            history = candidate if isinstance(candidate, Mapping) else None

        sent = (
            record.context.get("learningContext")
            if isinstance(record.context, Mapping)
            else None
        )
        sent_context = dict(sent) if isinstance(sent, Mapping) else None

        def _history_int(key: str) -> int | None:
            if history is None:
                return None
            value = history.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        def _history_bool(key: str) -> bool | None:
            if history is None:
                return None
            value = history.get(key)
            return value if isinstance(value, bool) else None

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
            toolPolicy=(
                dict(record.config["toolPolicy"])
                if isinstance(record.config.get("toolPolicy"), Mapping)
                else None
            ),
            lastSeq=record.last_seq,
            createdAt=record.created_at.isoformat(),
            updatedAt=record.updated_at.isoformat(),
            historyMessages=_history_int("messages"),
            historyOmitted=_history_int("omitted"),
            historyHasOlder=_history_bool("hasOlder"),
            historyTruncated=_history_bool("truncated"),
            learningContext=sent_context,
        )


class EventPageResponse(BaseModel):
    runId: str
    events: list[dict[str, object]]
    nextCursor: int
    hasMore: bool


class CancelRequest(BaseModel):
    reason: str = Field(default="user", max_length=200)


class ActionDecisionScope(BaseModel):
    runId: str | None = Field(default=None, min_length=1, max_length=200)
    conversationId: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def require_scope_pair(self) -> ActionDecisionScope:
        if (self.runId is None) != (self.conversationId is None):
            raise ValueError("runId and conversationId must be provided together")
        return self


class ConfirmRequest(ActionDecisionScope):
    actionCategory: str | None = None


class RejectRequest(ActionDecisionScope):
    reason: str = Field(default="user", max_length=200)


class MessagePageResponse(BaseModel):
    conversationId: str
    messages: list[dict[str, object]]
    nextCursor: int
    hasMore: bool


class ArtifactRefResponse(BaseModel):
    artifactId: str
    kind: str = "artifact"
    artifactKind: str | None = None
    rendererKind: str | None = None
    title: str | None = None
    revision: int | None = None


class ConversationArtifactsResponse(BaseModel):
    conversationId: str
    artifacts: list[ArtifactRefResponse]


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


class ProviderConnectivityPayload(BaseModel):
    """Whether the selected provider actually answered. ``unknown`` is not "ready".

    Reported next to ``reason``, never merged into it: ``reason`` says a
    configuration fact is missing, this says a complete configuration was asked
    and refused (or has not been asked yet). One is fixed by filling a field, the
    other by fixing the key or the endpoint (#413).
    """

    status: Literal["unknown", "reachable", "unreachable"] = "unknown"
    #: The provider the probe actually asked; not always the active one anymore.
    providerId: str | None = None
    providerName: str = ""
    httpStatus: int | None = None
    #: The probe's own sanitized sentence (no credential is ever included).
    message: str = ""
    checkedAt: str | None = None


class AgentCapabilityResponse(BaseModel):
    """What this build can actually do, as independent facts.

    They must never be collapsed into one boolean: "a key is stored" says
    nothing about whether a runtime was assembled, and the UI that treated them
    as equal showed "ready" to every user who had a key configured.

    Since the provider-config unification the credential fact is answered by the
    provider the Agent would actually use, and the selection is reported
    alongside it: ``activeProviderId`` is the stored choice (``null`` when the
    user has not chosen), ``selectionReady`` says a run could be routed at all.
    The three original names are unchanged, so an old client keeps working.

    ``authMode`` / ``authStatus`` / ``credentialConfigured`` /
    ``credentialReadable`` are the same facts the provider list reports per row,
    in camelCase. ``credential_configured`` keeps its frozen meaning ("a run of
    the selected provider can authenticate, keyless included");
    ``credentialConfigured`` is the narrower "a credential reference exists".
    With no selected provider both are false and ``authStatus`` is ``disabled``.
    """

    runtime_ready: bool
    runtime_state: Literal["assembling", "ready", "unavailable"] = "unavailable"
    profile_ready: bool
    credential_configured: bool
    # Dominant blocking fact (``no_runtime`` / ``no_profile`` /
    # ``no_active_provider`` / ``no_credential``), or null when everything is in
    # place. The order is exactly that: the runtime is the outer fact, the
    # credential is the inner one.
    reason: str | None = None
    #: 人类可读的原因细节，只在 ``reason == no_runtime`` 时给出：告诉用户该修什么
    #: （找不到运行时 / 探测超时 / 探针版本不符），而不是重复一句"不可用"。
    #: 不含凭据、不含文件内容。
    reasonDetail: str | None = None
    activeProviderId: str | None = None
    selectionReady: bool = False
    #: ``api_key`` | ``local_no_key`` | ``custom``.
    authMode: str = "custom"
    #: ``ready`` | ``ready_keyless_local`` | ``missing_credential`` |
    #: ``credential_unreadable`` | ``disabled``.
    authStatus: str = "disabled"
    credentialConfigured: bool = False
    credentialReadable: bool = False
    #: The explicit boolean the UI asked for; equal to ``credential_configured``
    #: (a run can authenticate, keyless included) and to ``authStatus in
    #: {ready, ready_keyless_local}``.
    authentication_ready: bool = False
    #: The one startup ``GET /models`` against the selected provider (#413).
    providerConnectivity: ProviderConnectivityPayload = Field(
        default_factory=ProviderConnectivityPayload
    )


class UsageResponse(BaseModel):
    summary: dict[str, object]
    calls: list[dict[str, object]]
    nextCursor: str | None = None
    hasMore: bool = False


class ProviderModelPayload(BaseModel):
    id: str = Field(min_length=1)
    name: str = ""
    maxTokens: int | None = Field(default=None, gt=0)


class ProviderRequest(BaseModel):
    """The provider fields a settings screen edits.

    ``apiKey`` is a value the caller just typed: the service writes it to the
    secret store and the row keeps only a reference. Omitting it keeps the stored
    credential; ``clearCredential`` removes it. A provider with no credential is
    valid — a local gateway needs none.
    """

    name: str = Field(min_length=1)
    kind: Literal["api_key", "subscription"] = "api_key"
    protocol: Literal["openai-compatible", "dsh-adapter"] = "openai-compatible"
    baseUrl: str = Field(min_length=1)
    models: list[ProviderModelPayload] = Field(min_length=1)
    currentModelId: str | None = None
    #: The explicit authentication declaration (migration 0023). Omitted =
    #: keep what the row has (an old client cannot clear a newer setting); a new
    #: provider starts with ``None`` and falls back to the inference rules.
    authMode: Literal["api_key", "local_no_key", "custom"] | None = None
    apiKey: str | None = None
    clearCredential: bool = False


class PriceRequest(BaseModel):
    modelId: str = Field(min_length=1)
    inputPerMtok: float = Field(ge=0)
    outputPerMtok: float = Field(ge=0)
    currency: str = Field(min_length=1, max_length=12)
    priceVersion: str = Field(min_length=1, max_length=64)


class ConnectionTestRequest(BaseModel):
    verifyChat: bool = True


class ProviderDraftProbeRequest(BaseModel):
    """A configuration the user typed but has not saved (#413).

    Only what a ``GET /models`` needs: no id (this is not a row), and the key as
    a value the caller just typed. The probe never stores it.
    """

    baseUrl: str = Field(min_length=1, max_length=500)
    name: str = Field(default="", max_length=100)
    protocol: str = Field(default="openai-compatible", max_length=50)
    authMode: str | None = None
    apiKey: str | None = None
    currentModelId: str | None = None


class ProviderListResponse(BaseModel):
    providers: list[dict[str, object]]
    activeProviderId: str | None = None


class ActiveProviderRequest(BaseModel):
    providerId: str = Field(min_length=1)


class PriceListResponse(BaseModel):
    providerId: str
    prices: list[dict[str, object]]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/agent/runs", response_model=RunResponse, status_code=202)
def create_run(request: RunCreateRequest, response: Response) -> RunResponse:
    """Create a run and hand it to the configured runtime.

    Nothing is created when no runtime or profile is configured: the endpoint
    must not leave a ``queued`` run that can never start. The learning context is
    resolved (and its stamp verified) **before** the conversation is touched, so
    a stale or unknown selection leaves no trace.
    """

    services = _services()
    adapter = services.runtimes.get(request.runtimeKind)
    if adapter is None:
        raise _http_error(
            _RuntimeNotAssembled(
                "no agent runtime is configured; DSH integration is not authorized yet"
            )
        )
    selection = _learning_selection(request.context)
    learning = None
    if selection.ids or selection.global_scope:
        try:
            learning = learning_context.resolve_learning_context(
                db_path=services.context.db_path,
                snapshot_at=str(selection.stamp.get("snapshotAt") or ""),
                global_scope=selection.global_scope,
                **selection.ids,
            )
        except AgentError as exc:
            # Every refusal here happens **before** a conversation, run or
            # message exists: a stale preview (409 STALE_CONTEXT) and a selection
            # that is not the thread's binding (409 REVISION_CONFLICT) both leave
            # no trace, which is what makes "look again, then send" truthful.
            raise _http_error(exc) from exc
    thread = None if learning is None else learning.thread
    # The thread's conversation is checked before the stamp: naming another
    # conversation cannot be fixed by previewing again, so it is the outer fact.
    conversation_id = _thread_conversation_id(thread, requested=request.conversationId)
    if learning is not None:
        try:
            # Authorize only the excerpt whose material revision and fingerprint
            # the server verified. The input's selected identifiers alone grant
            # nothing; the run command reads the authorized excerpt from here.
            # Global scope may arrive without a preview stamp (server resolves
            # the same bounded projection at send time); a stamped global preview
            # is verified like any other selection.
            stamped_global = selection.global_scope and selection.stamp.get(
                "snapshotAt"
            ) is not None
            if not selection.global_scope or stamped_global:
                learning_context.require_same_context(selection.stamp, learning)
        except AgentError as exc:
            raise _http_error(exc) from exc
    try:
        # Provider selection, the conversation, the frozen teaching route, the
        # exclusive run insert and the transcript write live in one owner
        # (``agent.run_command``), shared with the coach-review command.
        record = start_conversation_run(
            services=services,
            adapter=adapter,
            conversation_id=conversation_id,
            user_input=request.input,
            teaching_mode=request.teachingMode,
            profile_id=request.profileId,
            learning=learning,
            thread=thread,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    response.headers["Location"] = f"/api/agent/runs/{record.id}"
    return _run_response(services, record)


@router.get("/agent/learning-context", response_model=LearningContextPayload)
def preview_learning_context(
    goalId: str | None = Query(default=None, min_length=1, max_length=200),
    documentId: str | None = Query(default=None, min_length=1, max_length=200),
    learningUnitId: str | None = Query(default=None, min_length=1, max_length=200),
    studyThreadId: str | None = Query(default=None, min_length=1, max_length=200),
    submissionObservationId: str | None = Query(default=None, min_length=1, max_length=200),
    submissionArtifactId: str | None = Query(default=None, min_length=1, max_length=200),
    scope: str | None = Query(default=None, min_length=1, max_length=20),
) -> LearningContextPayload:
    """Read-only preview of exactly what a run with this selection would send.

    Same Application function as ``POST /agent/runs``, so the preview cannot
    describe a different text than the run sends - including the study thread's
    bounded artifact and learning history. Nothing is written: no conversation,
    no run, no message, and no thread update.
    """

    if (documentId is None) != (learningUnitId is None):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "documentId 与 learningUnitId 必须成对提供。",
            },
        )
    if scope is not None and scope != "global":
        raise _validation_failed("scope 只支持 global。")
    global_scope = scope == "global"
    selected_ids = (
        goalId,
        documentId,
        learningUnitId,
        studyThreadId,
        submissionObservationId,
        submissionArtifactId,
    )
    if global_scope and any(value is not None for value in selected_ids):
        raise _validation_failed("scope=global 不能与其他学习上下文选择同时使用。")
    services = _services()
    try:
        context = learning_context.resolve_learning_context(
            db_path=services.context.db_path,
            goal_id=goalId,
            document_id=documentId,
            learning_unit_id=learningUnitId,
            study_thread_id=studyThreadId,
            submission_observation_id=submissionObservationId, submission_artifact_id=submissionArtifactId,
            global_scope=global_scope,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return LearningContextPayload(**context.to_wire())


@dataclass(frozen=True, slots=True)
class _LearningSelection:
    """Identifiers plus the stamp a preview returned (never free text)."""

    ids: dict[str, str]
    stamp: dict[str, object]
    global_scope: bool = False


_CONTEXT_ID_KEYS = (
    ("goalId", "goal_id"),
    ("documentId", "document_id"),
    ("learningUnitId", "learning_unit_id"),
    ("studyThreadId", "study_thread_id"),
    ("noteId", "note_id"),
    ("submissionObservationId", "submission_observation_id"), ("submissionArtifactId", "submission_artifact_id"),
)
_STAMP_KEYS = (
    "goalIntentVersionNo",
    "contentRevisionId",
    "materialFingerprint",
    "contextFingerprint",
    "submissionFingerprint",
    "recalledIds",
    "recallFingerprint",
    "threadRevision",
    "noteRevision",
    "noteFingerprint",
    "snapshotAt",
)


def _validation_failed(
    message: str, details: dict[str, object] | None = None
) -> HTTPException:
    detail: dict[str, object] = {"code": "VALIDATION_FAILED", "message": message}
    if details is not None:
        detail["details"] = details
    return HTTPException(status_code=422, detail=detail)


def _is_iso_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _learning_selection(context: Mapping[str, object] | None) -> _LearningSelection:
    """Accept identifiers + stamp only; reject text smuggled into ``context``.

    A run that selects a goal or a material must echo the stamp the preview
    returned. Without it there is no preview to be consistent with, so the honest
    answer is to ask the caller to preview first - never to resolve newer content
    behind the UI's back.
    """

    if not isinstance(context, Mapping) or not context:
        return _LearningSelection(ids={}, stamp={})
    raw_scope = context.get("scope")
    if raw_scope is not None and raw_scope != "global":
        raise _validation_failed("context.scope 只支持 global。")
    global_scope = raw_scope == "global"
    ids: dict[str, str] = {}
    for wire_key, keyword in _CONTEXT_ID_KEYS:
        value = context.get(wire_key)
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_FAILED",
                    "message": f"context.{wire_key} 必须是非空标识。",
                },
            )
        ids[keyword] = value.strip()
    if global_scope and ids:
        raise _validation_failed(
            "context.scope=global 不能同时携带目标、资料或线程标识。"
        )
    if "document_id" in ids and "learning_unit_id" not in ids:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "context.documentId 与 context.learningUnitId 必须成对提供。",
            },
        )
    if context.get("submissionFingerprint") is not None and not ids:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_FAILED", "message": "作答引用缺少标识。"})
    stamp: dict[str, object] = {}
    for key in _STAMP_KEYS:
        if key in context:
            stamp[key] = context.get(key)
    if "goal_id" in ids:
        stamp.setdefault("goalId", ids["goal_id"])
    global_stamped = global_scope and (
        stamp.get("snapshotAt") is not None
        or stamp.get("contextFingerprint") is not None
    )
    if global_stamped:
        # A global preview stamp carries snapshotAt + contextFingerprint; a
        # partial stamp is malformed. An absent stamp is allowed: the server
        # resolves the same bounded global projection at send time.
        snapshot_at = stamp.get("snapshotAt")
        if snapshot_at is not None and not _is_iso_timestamp(snapshot_at):
            raise _validation_failed(
                "全局预览凭证的 snapshotAt 不是有效的时间戳。",
                {"invalidFields": ["snapshotAt"]},
            )
        missing = [
            key
            for key in ("contextFingerprint", "snapshotAt")
            if stamp.get(key) is None
        ]
        if missing:
            raise _validation_failed(
                "全局学习上下文缺少预览凭证，请先查看将要发送的内容再发送。",
                {"missingFields": missing},
            )
    if ids:
        # A missing credential field is a malformed request (422), not a stale
        # one (409): ADR-agent-learning-loop-continuity §1.3.5. A present but
        # unparsable ``snapshotAt`` is the same kind of failure.
        snapshot_at = stamp.get("snapshotAt")
        if snapshot_at is not None and not _is_iso_timestamp(snapshot_at):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_FAILED",
                    "message": "预览凭证的 snapshotAt 不是有效的时间戳，请重新查看将要发送的内容再发送。",
                    "details": {"invalidFields": ["snapshotAt"]},
                },
            )
        if stamp.get("contextFingerprint") is None or stamp.get("snapshotAt") is None:
            missing = [key for key in ("contextFingerprint", "snapshotAt") if stamp.get(key) is None]
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_FAILED",
                    "message": "选择的学习上下文缺少预览凭证，请先查看将要发送的内容再发送。",
                    "details": {"missingFields": missing},
                },
            )
    if "document_id" in ids:
        stamp.setdefault("documentId", ids["document_id"])
        stamp.setdefault("learningUnitId", ids["learning_unit_id"])
        missing = [key for key in ("contentRevisionId", "materialFingerprint") if stamp.get(key) is None]
        if missing:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_FAILED",
                    "message": "选择的学习材料缺少预览凭证，请先查看将要发送的内容再发送。",
                    "details": {"missingFields": missing},
                },
            )
    if "goal_id" in ids and stamp.get("goalIntentVersionNo") is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "选择的学习目标缺少意图版本，请先查看将要发送的内容再发送。",
                "details": {"missingFields": ["goalIntentVersionNo"]},
            },
        )
    if "note_id" in ids and "study_thread_id" not in ids:
        # A note is only a context object *through* its thread (the thread owns
        # the binding). Accepting it alone would silently ignore it.
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_FAILED",
                "message": "context.noteId 只能与 context.studyThreadId 一起使用。",
                "details": {"invalidFields": ["noteId"]},
            },
        )
    if "study_thread_id" in ids:
        # A thread preview echoes its revision; without it there is nothing to
        # prove the user saw this version of the task and its learning history.
        stamp.setdefault("studyThreadId", ids["study_thread_id"])
        if ids.get("note_id") is not None:
            stamp.setdefault("noteId", ids["note_id"])
        if stamp.get("threadRevision") is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_FAILED",
                    "message": "选择的学习线程缺少预览凭证，请先查看将要发送的内容再发送。",
                    "details": {"missingFields": ["threadRevision"]},
                },
            )
    return _LearningSelection(ids=ids, stamp=stamp, global_scope=global_scope)


def _thread_conversation_id(thread, *, requested: str | None) -> str | None:
    """The conversation a run writes into: the thread's, never a replacement.

    A thread owns exactly one server-managed conversation. The client may omit
    ``conversationId`` (the normal case - it has nothing to guess), but it may not
    redirect the run into another conversation: that would put this thread's
    question and answer into a transcript the thread cannot resume, and it is
    refused before anything is written.
    """

    if thread is None:
        return requested
    bound = thread.conversation_id
    if requested is not None and requested != bound:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "REVISION_CONFLICT",
                "message": "本次请求指定的对话不属于当前学习线程，没有发送任何内容。",
                "mismatchedFields": ["conversationId"],
                "studyThreadId": thread.id,
                "threadRevision": thread.revision,
                "conversationId": bound,
            },
        )
    return bound if bound is not None else requested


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
                run_id=request.runId if request else None,
                conversation_id=request.conversationId if request else None,
            )
        )
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.post("/agent/actions/{action_id}/reject")
def reject_action(action_id: str, request: RejectRequest | None = None) -> dict[str, object]:
    services = _services()
    try:
        record = services.dispatcher.reject(
            action_id,
            reason=request.reason if request else "user",
            run_id=request.runId if request else None,
            conversation_id=request.conversationId if request else None,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return {"actionId": record.id, "status": record.status}


@router.post("/agent/actions/dispatch", response_model=DispatchResponse)
def dispatch_action(request: DispatchRequest) -> DispatchResponse:
    """Server-side dispatch entry.

    It exists so a confirmation can be exercised end to end and so a future
    in-process runtime can call the same path. It is not a client write API:
    the client confirms a proposal, it does not compose commands. A native
    proposal is refused here: only the live run that made it can execute it.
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
        result = services.dispatcher.client_dispatch(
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


@router.get("/agent/providers", response_model=ProviderListResponse)
def list_providers() -> ProviderListResponse:
    """Persisted providers, credential masked. Never returns a key or a ref."""

    services = _services()
    return ProviderListResponse(
        providers=services.providers.public_views(),
        activeProviderId=services.settings.active_provider_id(),
    )


@router.put("/agent/active-provider", response_model=dict)
def set_active_provider(request: ActiveProviderRequest) -> dict[str, object]:
    """Choose which provider a run uses when it names none.

    The single write entry for the selection: creating the first provider claims
    it and deleting it clears it (foreign key), so no other endpoint writes it.
    An explicit ``profileId`` on a run overrides this for that run only.
    """

    services = _services()
    try:
        active = services.settings.set_active(request.providerId)
    except AgentError as exc:
        raise _http_error(exc) from exc
    return {"activeProviderId": active}


@router.post("/agent/providers", response_model=dict, status_code=201)
def create_provider(request: ProviderRequest, response: Response) -> dict[str, object]:
    service = _providers()
    provider_id = _new_provider_id(request)
    try:
        created = service.create(_draft(provider_id, request))
    except AgentError as exc:
        raise _http_error(exc) from exc
    response.headers["Location"] = f"/api/agent/providers/{quote(created.id, safe='')}"
    return _provider_view(created.id)


def _provider_view(provider_id: str) -> dict[str, object]:
    """One provider row with the same auth and origin facts the list reports."""

    return _services().providers.public_view(provider_id)


def _slug_from_name(name: str) -> str:
    """A provider id derived from its name, so a settings screen need not invent one."""

    slug = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in name.strip().lower()
    ).strip("-")
    return slug or "provider"


def _new_provider_id(request: ProviderRequest) -> str:
    """A provider id derived from its name, so a settings screen need not invent one.

    The service rejects a duplicate instead of silently reusing the row, so the
    caller always knows whether a create happened.
    """

    return _slug_from_name(request.name)


@router.get("/agent/providers/{provider_id}", response_model=dict)
def get_provider(provider_id: str) -> dict[str, object]:
    try:
        return _provider_view(provider_id)
    except AgentError as exc:
        raise _http_error(exc) from exc


@router.put("/agent/providers/{provider_id}", response_model=dict)
def update_provider(provider_id: str, request: ProviderRequest) -> dict[str, object]:
    try:
        updated = _providers().update(provider_id, _draft(provider_id, request))
    except AgentError as exc:
        raise _http_error(exc) from exc
    return _provider_view(updated.id)


@router.delete("/agent/providers/{provider_id}", status_code=204)
def delete_provider(provider_id: str) -> Response:
    try:
        _providers().delete(provider_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.post(
    "/agent/providers/{provider_id}/test", response_model=dict
)
def test_provider_connection(
    provider_id: str, request: ConnectionTestRequest | None = Body(default=None)
) -> dict[str, object]:
    """Probe ``/models`` and optionally run one 1-token chat check.

    The wire shape is ``ConnectionProbe.to_wire()`` (the probe's owner), the same
    way the provider CRUD endpoints return ``public_view()``: a second copy of
    the fields here would silently drop every fact added to the probe.
    """

    try:
        probe = _providers().test_connection(
            provider_id, verify_chat=True if request is None else request.verifyChat
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return probe.to_wire()


@router.post("/agent/providers/probe", response_model=dict)
def probe_provider_draft(request: ProviderDraftProbeRequest) -> dict[str, object]:
    """Read the model list of a configuration that has not been saved yet.

    The settings screen needs this to answer "does this endpoint and key work"
    before the first save (#413). It is a read: no row, no secret file, no
    registry entry, and the typed key only becomes an ``Authorization`` header
    for this one request. ``verifyChat`` is not offered: a probe on every draft
    edit must never send a chat request.
    """

    probe = _providers().probe_draft(
        base_url=request.baseUrl,
        api_key=request.apiKey,
        auth_mode=request.authMode,
        name=request.name,
        provider_id=_slug_from_name(request.name),
        protocol=request.protocol,
        current_model_id=request.currentModelId,
    )
    return probe.to_wire()


@router.get("/agent/providers/{provider_id}/prices", response_model=PriceListResponse)
def list_provider_prices(provider_id: str) -> PriceListResponse:
    try:
        prices = _providers().list_prices(provider_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    return PriceListResponse(
        providerId=provider_id, prices=[price.to_wire() for price in prices]
    )


@router.put("/agent/providers/{provider_id}/prices", response_model=dict)
def set_provider_price(provider_id: str, request: PriceRequest) -> dict[str, object]:
    """One price per ``(provider, model)``; the model is in the body because a
    model id may contain a slash and cannot be a path segment."""

    try:
        price = _providers().set_price(
            provider_id,
            model_id=request.modelId,
            input_per_mtok=request.inputPerMtok,
            output_per_mtok=request.outputPerMtok,
            currency=request.currency,
            price_version=request.priceVersion,
        )
    except AgentError as exc:
        raise _http_error(exc) from exc
    return price.to_wire()


@router.delete("/agent/providers/{provider_id}/prices", status_code=204)
def delete_provider_price(provider_id: str, modelId: str = Query(min_length=1)) -> Response:
    try:
        _providers().delete_price(provider_id, modelId)
    except AgentError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.post("/agent/runtime/retry", status_code=202)
def retry_runtime_assembly() -> dict[str, bool]:
    """Retry a failed runtime assembly without restarting the backend."""
    try:
        return {"started": start_persisted_runtime_assembly(_services()) is not None}
    except RuntimeError as exc:
        raise _http_error(_RuntimeNotAssembled("runtime assembly could not be scheduled")) from exc


@router.get("/agent/capability", response_model=AgentCapabilityResponse)
def get_capability() -> AgentCapabilityResponse:
    """Read-only readiness facts for the Agent panel.

    Answered entirely from the provider side. ``credential_configured`` means "a
    run of the selected provider can authenticate" (the new ``authentication_ready``
    field repeats it). Three cases are ready: a readable credential, a loopback
    endpoint with no credential (a local gateway/Ollama/LM Studio), and an
    explicit keyless declaration (``authMode='local_no_key'``, migration 0023).
    A known hosted provider (DeepSeek/OpenAI/...) with no credential is
    ``missing_credential``; an unclassified endpoint with no credential is also
    not ready (fail closed - HTTPS alone does not prove a key is optional, and
    guessing "ready" for an unknown remote is the dangerous direction). A set
    reference whose file is missing/undecryptable/foreign is ``credential_unreadable``
    and is still not ready. The field name ``credential_configured`` is kept for
    wire compatibility; the per-row "a credential is stored" fact is the provider
    list's ``credentialConfigured`` and stays ``false`` for a keyless provider.

    This read returns no credentials and writes no rows. An expired connectivity
    result schedules a background probe. Without a composition, all readiness
    fields are false.
    """

    services = peek_services()
    if services is None:
        return AgentCapabilityResponse(
            runtime_ready=False,
            profile_ready=False,
            credential_configured=False,
            reason=REASON_NO_RUNTIME,
            activeProviderId=None,
            selectionReady=False,
        )

    runtime_ready, assembly_state = services.runtimes.capability_snapshot()
    runtime_state: Literal["assembling", "ready", "unavailable"] = "unavailable"
    if runtime_ready:
        runtime_state = "ready"
    elif assembly_state is RuntimeAssemblyState.LOADING:
        runtime_state = "assembling"
    profiles = services.profiles.list()
    profile_ready = bool(profiles)
    selection = services.settings.selection(
        [profile.profile_id for profile in profiles]
    )
    readiness = (
        services.providers.auth_readiness(selection.selected_provider_id)
        if selection.selected_provider_id is not None
        else None
    )
    # The frozen field means "a run can authenticate" (keyless included); the
    # camelCase pair reports the narrower credential facts for the new UI.
    credential_configured = readiness.ready if readiness is not None else False

    # One ordering decides the reason (settings_service.resolve_reason): the same
    # function the AI features use, so the settings screen and the panel cannot
    # disagree about *why* nothing can run.
    reason = resolve_reason(
        runtime_ready=runtime_ready,
        profile_ready=profile_ready,
        selected_provider_id=selection.selected_provider_id,
        credential_ready=credential_configured,
    )
    connectivity: ProviderConnectivity = services.connectivity.snapshot()
    # Only a finished, failed assembly has a detail to show; while it is still
    # running the answer is "assembling", and a ready runtime has nothing to explain.
    reason_detail = None
    if reason == REASON_NO_RUNTIME and runtime_state == "unavailable":
        reason_detail = getattr(services.runtimes, "assembly_detail", None)

    return AgentCapabilityResponse(
        runtime_ready=runtime_ready,
        runtime_state=runtime_state,
        profile_ready=profile_ready,
        credential_configured=credential_configured,
        reason=reason,
        reasonDetail=reason_detail,
        activeProviderId=selection.active_provider_id,
        selectionReady=selection.ready,
        authMode=readiness.auth_mode if readiness is not None else "custom",
        authStatus=readiness.auth_status if readiness is not None else "disabled",
        credentialConfigured=(
            readiness.credential_configured if readiness is not None else False
        ),
        credentialReadable=(
            readiness.credential_readable if readiness is not None else False
        ),
        authentication_ready=credential_configured,
        providerConnectivity=ProviderConnectivityPayload(**connectivity.to_wire()),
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


@router.get(
    "/conversations/{conversation_id}/artifacts",
    response_model=ConversationArtifactsResponse,
)
def list_conversation_artifacts(
    conversation_id: str,
) -> ConversationArtifactsResponse:
    """This conversation's own cards, read from its runs' ``artifact_ready`` events.

    Narrow projection for refresh/thread restore: it does not read or page the
    transcript, and it still works for databases whose assistant messages were
    written before those messages carried artifact refs.
    """
    services = _services()
    try:
        refs = services.conversations.list_artifact_refs(conversation_id)
    except AgentError as exc:
        raise _http_error(exc) from exc
    return ConversationArtifactsResponse(
        conversationId=conversation_id,
        artifacts=[ArtifactRefResponse(**dict(ref)) for ref in refs],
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
    messages = page.to_wire()["messages"]
    try:
        # The assistant reply carries which recommendations it published; the
        # study-thread owner decides what happened to each (accepted / expired /
        # available) from its own committed receipt and thread revision.
        messages = coach_recommendation.attach_recommendations(
            messages, db_path=services.context.db_path
        )
    except StudyThreadError:
        # A transcript read never fails because a thread's database cannot be
        # read: the messages are still the fact, the status is the projection.
        messages = page.to_wire()["messages"]
    return MessagePageResponse(
        conversationId=conversation_id,
        messages=messages,
        nextCursor=page.next_cursor,
        hasMore=page.has_more,
    )


__all__ = ["router"]
