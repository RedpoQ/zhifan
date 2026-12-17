"""Runtime contract: states, event types, DTOs and the adapter Protocol.

This module is a pure contract. It performs no IO, imports no storage and no
API code, and holds no business state. Both the deterministic test runtime and
a future DSH adapter implement :class:`RuntimeAdapter`; the run state machine
stays in :mod:`app.services.agent.run_service` so an adapter can never decide a
run's terminal state on its own.

Cancel semantics (fixed by W0 for Desktop V1):

* the adapter's ``cancel`` means "terminate the running runtime, then stop";
* subsequent writes are refused by :mod:`action_dispatcher` because the run is
  no longer active, not because the runtime said so;
* an adapter must never report an action as rolled back. Anything already
  committed stays committed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from app.services.agent.policy_snapshot import ToolPolicySnapshot


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


class RunState(StrEnum):
    """Run lifecycle. ``RUN_STATE_ORDER`` fixes the legal transitions."""

    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


TERMINAL_RUN_STATES: frozenset[RunState] = frozenset(
    {
        RunState.COMPLETED,
        RunState.FAILED,
        RunState.CANCELLED,
        RunState.INTERRUPTED,
    }
)

ACTIVE_RUN_STATES: frozenset[RunState] = frozenset(
    {
        RunState.QUEUED,
        RunState.RUNNING,
        RunState.AWAITING_CONFIRMATION,
    }
)

# A confirmation resumes the run, so awaiting_confirmation -> running is legal.
RUN_STATE_ORDER: Mapping[RunState, frozenset[RunState]] = {
    RunState.QUEUED: frozenset(
        {RunState.RUNNING, RunState.CANCELLED, RunState.FAILED, RunState.INTERRUPTED}
    ),
    RunState.RUNNING: frozenset(
        {
            RunState.AWAITING_CONFIRMATION,
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.CANCELLED,
            RunState.INTERRUPTED,
        }
    ),
    RunState.AWAITING_CONFIRMATION: frozenset(
        {RunState.RUNNING, RunState.CANCELLED, RunState.FAILED, RunState.INTERRUPTED}
    ),
    RunState.COMPLETED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.CANCELLED: frozenset(),
    RunState.INTERRUPTED: frozenset(),
}


class ProviderErrorKind(StrEnum):
    """Why a provider call failed, before it is mapped to a domain code.

    Three of these are *not* plain domain codes: ``MISSING_CREDENTIAL`` is a
    local configuration problem (the run cannot be configured),
    ``AUTH_INVALID`` is the gateway rejecting the credential we do have, and
    ``MODEL_NOT_ENTITLED`` is the gateway accepting the credential but refusing
    this model. Keeping them separate is what lets the UI say "网关 401" or
    "这个 Key 没有该模型权限" instead of "provider 不可用".
    """

    MISSING_CREDENTIAL = "MISSING_CREDENTIAL"
    AUTH_INVALID = "AUTH_INVALID"
    MODEL_NOT_ENTITLED = "MODEL_NOT_ENTITLED"
    REQUEST_FAILED = "REQUEST_FAILED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    MODEL_NOT_CONFIGURED = "MODEL_NOT_CONFIGURED"


PROVIDER_ERROR_TO_DOMAIN: Mapping[ProviderErrorKind, str] = {
    # No credential is configured locally: the model is unusable, not "down".
    ProviderErrorKind.MISSING_CREDENTIAL: "MODEL_NOT_CONFIGURED",
    # A credential was sent and refused: the caller must act on the key.
    ProviderErrorKind.AUTH_INVALID: "AUTH_INVALID",
    # The credential was accepted, this model is not allowed to it: the caller
    # must act on the model, not on the key (#173).
    ProviderErrorKind.MODEL_NOT_ENTITLED: "MODEL_NOT_ENTITLED",
    ProviderErrorKind.REQUEST_FAILED: "PROVIDER_REQUEST_FAILED",
    ProviderErrorKind.PROVIDER_UNAVAILABLE: "PROVIDER_UNAVAILABLE",
    ProviderErrorKind.MODEL_NOT_CONFIGURED: "MODEL_NOT_CONFIGURED",
}


class FinishReason(StrEnum):
    """Terminal outcome reported by a runtime (maps to a terminal run state)."""

    COMPLETED = "completed"
    MAX_TOKENS = "max-tokens"
    CANCELLED = "cancelled"
    ERROR = "error"
    INTERRUPTED = "interrupted"


FINISH_REASON_TO_STATE: Mapping[FinishReason, RunState] = {
    FinishReason.COMPLETED: RunState.COMPLETED,
    FinishReason.MAX_TOKENS: RunState.COMPLETED,
    FinishReason.CANCELLED: RunState.CANCELLED,
    FinishReason.ERROR: RunState.FAILED,
    FinishReason.INTERRUPTED: RunState.INTERRUPTED,
}


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


class EventType(StrEnum):
    """The frozen AgentEvent types (DESKTOP_V1_CONTRACTS §1.4)."""

    TEXT_DELTA = "text_delta"
    TOOL_PROPOSED = "tool_proposed"
    TOOL_RESULT = "tool_result"
    ARTIFACT_READY = "artifact_ready"
    USAGE = "usage"
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True)
class RuntimeEventDraft:
    """An event produced by a runtime, before ``run_id``/``seq`` are assigned.

    ``seq`` belongs to the store (single writer per run), so adapters cannot
    invent it and cannot create gaps by emitting out of order.
    """

    type: EventType
    payload: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RuntimeOutcome:
    """How a runtime finished. The run service turns this into a terminal state."""

    finish_reason: FinishReason
    final_response: str = ""
    error_code: str | None = None
    error_message: str | None = None
    # Provider-level diagnostics: the raw adapter code (e.g. ``AUTH``) and the
    # HTTP status when the failure came from an HTTP response. Both are carried
    # into the terminal event payload so the UI can show "网关 401".
    provider_code: str | None = None
    http_status: int | None = None


# ---------------------------------------------------------------------------
# Configuration snapshot
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuntimeConfigSnapshot:
    """One run's frozen provider/model configuration.

    Settings edited while a run is active must not change that run, so the
    snapshot is copied at start and never re-read.

    ``credential_ref`` is a reference (``secret_store`` target or profile id),
    never a secret value. Nothing in this object may be logged verbatim.
    """

    provider_profile_id: str
    provider: str
    model_id: str
    base_url: str
    credential_ref: str
    capabilities: frozenset[str] = frozenset()
    max_output_tokens: int | None = None
    timeout_seconds: int = 600
    #: The provider's wire protocol (``openai-compatible`` / ``dsh-adapter``).
    #: Defaulted so a snapshot built before this field existed keeps working; the
    #: adapter maps it explicitly and rejects values it cannot route.
    protocol: str = "openai-compatible"
    #: Effective provider policy, frozen with the endpoint and credential reference.
    keyless_allowed: bool = False

    def public_view(self) -> dict[str, object]:
        """Configuration that is safe to return to the UI (no credential ref)."""

        return {
            "providerProfileId": self.provider_profile_id,
            "provider": self.provider,
            "modelId": self.model_id,
            "baseUrl": self.base_url,
            "protocol": self.protocol,
            "capabilities": sorted(self.capabilities),
            "maxOutputTokens": self.max_output_tokens,
            "timeoutSeconds": self.timeout_seconds,
        }


# ---------------------------------------------------------------------------
# Adapter protocol
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunHandle:
    """Opaque handle identifying one runtime instance owned by one run."""

    run_id: str
    kind: str
    native_id: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimeStartRequest:
    run_id: str
    config: RuntimeConfigSnapshot
    user_input: str
    conversation: tuple[Mapping[str, object], ...] = ()
    tool_names: tuple[str, ...] = ()
    context: Mapping[str, object] = field(default_factory=dict)
    #: Stable per-conversation id. Gateways that route or cache per session
    #: (OpenCode Go requires ``x-opencode-session``) need the same value for
    #: every turn of one conversation, so it can never be the per-run id.
    conversation_id: str | None = None
    tool_policy: ToolPolicySnapshot | None = None


class RuntimeCallbacks(Protocol):
    """Callbacks a runtime uses to report progress.

    Both are called by the runtime's own thread. Implementations must be
    thread-safe and must not raise; the run service records the failure.
    """

    def on_event(self, draft: RuntimeEventDraft) -> None: ...

    def on_finished(self, outcome: RuntimeOutcome) -> None: ...


class RuntimeAdapter(Protocol):
    """The only seam between the run service and an agent runtime.

    ``start`` may block for the duration of the run (a DSH subprocess does), so
    the run service always calls it off the event loop.
    """

    kind: str

    def start(
        self,
        request: RuntimeStartRequest,
        callbacks: RuntimeCallbacks,
    ) -> RunHandle: ...

    def cancel(self, handle: RunHandle, *, reason: str) -> None:
        """Terminate the running runtime. Idempotent and safe after exit."""
        ...

    def close(self, handle: RunHandle, *, timeout_seconds: float) -> None:
        """Release runtime resources; called on cancellation and shutdown."""
        ...

    def is_alive(self, handle: RunHandle) -> bool: ...


class RunPreparation(Protocol):
    """Everything one launch needs beyond the frozen configuration snapshot.

    ``env`` may carry a credential **value**. It is handed to the child process
    only (``env=``), never written to ``os.environ``, never logged, and never
    stored. ``patches`` are absolute paths that exist only for this run, and
    ``cleanup`` removes them; it is idempotent and safe after exit.
    """

    patches: tuple[Path, ...]
    env: Mapping[str, str]
    provider_route: str | None
    #: Values that must never appear in a log line, error message, event or
    #: response (this run's credential). The runtime replaces them with ``***``.
    redactions: tuple[str, ...]

    def cleanup(self) -> None: ...


class RunPreparationSource(Protocol):
    """Builds a :class:`RunPreparation` from the snapshot for exactly one run.

    Implementations raise :class:`RuntimeStartError` (``MODEL_NOT_CONFIGURED``)
    when the run cannot be configured - for example a provider with no stored
    credential - and must not create artifacts in that case.
    """

    def prepare(
        self, config: RuntimeConfigSnapshot, *, run_id: str, conversation_id: str | None = None,
    ) -> RunPreparation: ...


class RuntimeAssemblyState(StrEnum):
    """Where the startup assembly of a real runtime stands right now.

    Business readiness does not wait for this: document, review and note paths
    are ready while assembly is still probing. The state exists so a caller can
    tell "assembly is still running" from "assembly finished and found nothing"
    - the second is the honest ``no_runtime``, the first is transient and fixes
    itself without a restart.

    ``IDLE`` means no assembly was requested in this process (most tests, and any
    composition that installs its own adapter), which reports ``no_runtime``.
    """

    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    FAILED = "failed"


class RuntimeUnavailable(RuntimeError):
    """No runtime is configured for this run (maps to MODEL_NOT_CONFIGURED)."""

    code = "MODEL_NOT_CONFIGURED"


class RuntimeStartError(RuntimeError):
    """The runtime could not be started.

    ``code`` is a domain code chosen by the adapter after classification
    (``MODEL_NOT_CONFIGURED`` for an unknown model/route, ``AUTH_INVALID`` for a
    rejected credential, ``MODEL_NOT_ENTITLED`` when the credential is accepted
    but this model is not available to it, ``PROVIDER_UNAVAILABLE`` otherwise),
    and the HTTP status is kept for the run's terminal event.
    """

    code = "PROVIDER_UNAVAILABLE"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        provider_code: str | None = None,
    ) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.http_status = http_status
        self.provider_code = provider_code
