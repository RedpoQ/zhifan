"""DSH runtime adapter: one subprocess per run, spoken over stdio JSON-RPC.

The adapter implements the documented DeepSeek Harness SDK wire protocol
itself (newline-delimited JSON-RPC 2.0) instead of importing ``deepseek_harness``
as a client, for two reasons the trial made concrete:

* the product must not take the SDK as a dependency yet (it pulls a 302 MiB
  runtime wheel), and an adapter that cannot be imported is not testable;
* the SDK's own reader **silently skips** non-JSON lines, so a polluted stdout
  would look healthy. This adapter counts those lines and reports them.

``deepseek_harness_runtime`` *is* imported, lazily and only inside
:meth:`DshRuntime._resolve_launch_args`, to locate the bundled ``dsh``
executable. When that import is unavailable the adapter raises
``RuntimeUnavailable`` (``MODEL_NOT_CONFIGURED``) instead of failing at module
import time — so the run API keeps working and reports "runtime not configured".

Protocol mapping (verified against the official SDK client and the W2 trial,
`.logs/dsh-trial-report.md`):

    launch            <dsh> --profile sdk [--patch <abs>]      env DSH_HOME=<abs>
    initialize        {cwd, provider, model, reasoningEffort?, maxTokens?}
    session/prompt    {sessionId, contentBlocks:[{type:text,text}]} → {messageId}
    session.event     notification {sessionId, event:{type,seq,time,data}}
    session.status    notification {sessionId, status:"running"|"idle"}
    session/wait      {sessionId} → {}      (confirms quiescence after idle)
    shutdown          → {}                  (bounded, then terminate)
    approval/request  server→client request  → always rejected (no interactive
    user-question/ask server→client request     approval in this slice)

Cancellation has no wire method (the protocol has none). It therefore means:
stop the worker, close stdin, terminate the process group, then kill it. The run
state is already committed as ``cancelled`` by ``RunService`` before this is
called, so a late ``on_finished`` is impossible and nothing claims a rollback.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from app.services.agent.dsh_events import (
    FINISH_REASON_MAP,
    TurnEnd,
    assistant_text,
    decode_session_event,
    map_session_event,
    turn_finish_reason,
    usage_totals,
)
from app.services.agent.dsh_launch import (
    DEFAULT_PROFILE,
    DEFAULT_PROVIDER_ROUTE,
    DshRuntimeConfig,
    LaunchPlan,
    PatchInventory,
    RunResources,
    handshake,
    prepare_launch,
    prepare_run_preparation,
    resolve_launch_args,
)
from app.services.agent.dsh_redaction import redact_exception, redact_text
from app.services.agent.dsh_transport import (
    EOF as _EOF,
)
from app.services.agent.dsh_transport import (
    DshError,
    DshRpcError,
    DshTimeout,
    DshTransportClosed,
)
from app.services.agent.dsh_transport import (
    RuntimeProcess as _RuntimeProcess,
)
from app.services.agent.provider_failures import (
    ProviderFailure,
    classify_provider_error,
    extract_http_status,
    with_provider_context,
)
from app.services.agent.run_service import RunInterrupted
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunHandle,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartError,
    RuntimeStartRequest,
)

logger = logging.getLogger(__name__)

# How often the run's worker wakes up when the child has said nothing.
POLL_SECONDS = 0.2

# ``_EOF`` and ``_RuntimeProcess`` stay bound on this module - as private aliases
# of the transport's public names - because this is the adapter entry point and
# callers (including focused tests) replace them here to fake a child process.
# The behaviour of both lives in ``dsh_transport``.
_CANCELLED = object()


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


class DshRuntime:
    """``RuntimeAdapter`` that launches one DSH subprocess per run."""

    kind = "dsh"

    @property
    def supports_native_skills(self) -> bool:
        return self._config.profile_root is not None

    def __init__(self, config: DshRuntimeConfig, *, clock: Callable[[], datetime] | None = None) -> None:
        self._config = config
        # Freeze the static profile patch slots now; every run re-validates
        # them before handing them to the child.
        self._patches = PatchInventory(config.patches)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._sessions: dict[str, _Session] = {}
        # Retained after the session is dropped: a polluted stdout is a
        # deployment defect worth seeing even after the run ended.
        self._violation_log: dict[str, tuple[str, ...]] = {}

    # -- RuntimeAdapter --------------------------------------------------
    def start(self, request: RuntimeStartRequest, callbacks: RuntimeCallbacks) -> RunHandle:
        # Validate everything that can fail *before* creating state: a missing
        # convergence patch must not leave a half-prepared home behind.
        launch_args = self._resolve_launch_args()
        # The per-run preparation resolves the provider credential and writes
        # this run's private patch. It raises before touching disk when the run
        # cannot be configured (no credential / stale credential target).
        preparation = prepare_run_preparation(self._config, request)
        resources = RunResources(
            preparation=preparation, keep_home=self._config.keep_home
        )
        try:
            plan = prepare_launch(
                self._config, request, self._patches, launch_args, resources
            )
            try:
                process = _RuntimeProcess(
                    plan.args, env=plan.env, cwd=plan.home, redactions=plan.redactions
                )
            except OSError as exc:
                raise RuntimeStartError(
                    f"could not start the DSH runtime: "
                    f"{redact_exception(exc, plan.redactions)}"
                ) from exc
            resources.process = process
            handshake(process, plan, request, self._config)

            session = _Session(
                run_id=request.run_id,
                plan=plan,
                process=process,
                resources=resources,
                callbacks=callbacks,
                config=request.config,
                runtime=self._config,
                clock=self._clock,
            )
            with self._lock:
                self._sessions[request.run_id] = session
            session.start()
            return RunHandle(
                run_id=request.run_id, kind=self.kind, native_id=str(process.pid)
            )
        except BaseException:
            # Any failure after the artifacts exist leaves no credential copy
            # behind; the exception itself is what the run records.
            resources.release(timeout_seconds=self._config.cancel_timeout_seconds)
            raise

    def cancel(self, handle: RunHandle, *, reason: str) -> None:
        session = self._take(handle.run_id)
        if session is None:
            return
        session.cancel(reason)

    def close(self, handle: RunHandle, *, timeout_seconds: float) -> None:
        session = self._take(handle.run_id)
        if session is None:
            return
        session.close(timeout_seconds=max(timeout_seconds, self._config.shutdown_timeout_seconds))

    def is_alive(self, handle: RunHandle) -> bool:
        with self._lock:
            session = self._sessions.get(handle.run_id)
        return session is not None and session.is_alive

    # -- diagnostics -----------------------------------------------------
    def stdout_violations(self, run_id: str) -> tuple[str, ...]:
        """Lines the runtime wrote to stdout that were not JSON-RPC frames."""

        with self._lock:
            session = self._sessions.get(run_id)
            retained = self._violation_log.get(run_id, ())
        live = () if session is None else session.process.stdout_violations
        return retained + tuple(line for line in live if line not in retained)

    # -- internals -------------------------------------------------------
    def _resolve_launch_args(self) -> tuple[str, ...]:
        return resolve_launch_args(self._config)

    def _take(self, run_id: str) -> _Session | None:
        with self._lock:
            session = self._sessions.pop(run_id, None)
            if session is not None:
                violations = session.process.stdout_violations
                if violations:
                    self._violation_log[run_id] = violations
            return session

class _Session:
    """Drives one run: notifications in, events out, bounded lifetime."""

    def __init__(
        self,
        *,
        run_id: str,
        plan: LaunchPlan,
        process: _RuntimeProcess,
        resources: RunResources,
        callbacks: RuntimeCallbacks,
        config: RuntimeConfigSnapshot,
        runtime: DshRuntimeConfig,
        clock: Callable[[], datetime],
    ) -> None:
        self.run_id = run_id
        self.session_id = plan.session_id
        self.process = process
        self.callbacks = callbacks
        self.config = config
        self.runtime_config = runtime
        self.clock = clock
        # Everything the launch created (child, credential copy, home) has one
        # owner; this session releases it, it never cleans up by hand.
        self._resources = resources
        self._redactions = plan.redactions
        self._allowed_model_tools = plan.allowed_model_tools
        self._cancelled = threading.Event()
        self._finished = threading.Event()
        # ``callId -> tool name`` for this run: DSH names the tool when it is
        # called and identifies it only by id when it answers.
        self._tool_names: dict[str, str] = {}
        self._worker = threading.Thread(target=self._pump, name=f"dsh-run-{run_id}", daemon=True)

    @property
    def is_alive(self) -> bool:
        return not self._finished.is_set() and not self.process.closed

    def start(self) -> None:
        self._worker.start()

    def cancel(self, reason: str) -> None:
        logger.info("cancelling dsh run %s (%s)", self.run_id, reason)
        self._cancelled.set()
        self._finished.set()
        self._resources.release(
            timeout_seconds=self.runtime_config.cancel_timeout_seconds
        )

    def close(self, *, timeout_seconds: float) -> None:
        self.process.shutdown(timeout_seconds=timeout_seconds)
        self._finished.set()
        self._worker.join(timeout=timeout_seconds)
        self._resources.release(timeout_seconds=timeout_seconds)

    def _redact(self, text: str) -> str:
        return redact_text(text, self._redactions)

    # -- worker ----------------------------------------------------------
    def _pump(self) -> None:
        deadline = time.monotonic() + self.runtime_config.run_timeout_seconds
        finish: TurnEnd | None = None
        final_text: str | None = None
        emitted_text = False
        try:
            while True:
                if self._cancelled.is_set():
                    return
                if time.monotonic() > deadline:
                    self._finish(
                        RuntimeOutcome(
                            finish_reason=FinishReason.INTERRUPTED,
                            error_code=RunInterrupted.code,
                            error_message="the DSH run exceeded its time budget",
                        )
                    )
                    self.process.terminate(
                        timeout_seconds=self.runtime_config.cancel_timeout_seconds
                    )
                    return
                notification = self.process.next_notification(POLL_SECONDS)
                if notification is None:
                    continue
                if notification is _EOF:
                    if self._cancelled.is_set():
                        # The process ended because we stopped it; the run state
                        # is already committed as cancelled by RunService.
                        return
                    self._finish(
                        RuntimeOutcome(
                            finish_reason=FinishReason.ERROR,
                            error_code="PROVIDER_UNAVAILABLE",
                            error_message=with_provider_context(
                                "the DSH runtime exited before the run finished "
                                f"({self.process.diagnostics()})",
                                provider=self.config.provider,
                                provider_id=self.config.provider_profile_id,
                                model_id=self.config.model_id,
                                base_url=self.config.base_url,
                            ),
                        )
                    )
                    return
                method = notification.get("method")
                params = notification.get("params")
                params = params if isinstance(params, dict) else {}
                if method == "session.event":
                    if params.get("sessionId") != self.session_id:
                        continue
                    event = params.get("event")
                    if not isinstance(event, dict):
                        continue
                    decoded = decode_session_event(event, self._tool_names)
                    for draft in decoded.drafts:
                        if draft.type is EventType.TEXT_DELTA:
                            emitted_text = True
                        elif draft.type is EventType.TOOL_PROPOSED:
                            call_id = draft.payload.get("callId")
                            tool = draft.payload.get("tool")
                            if self._allowed_model_tools is not None and (
                                not isinstance(tool, str) or tool not in self._allowed_model_tools
                            ):
                                self._finish(
                                    RuntimeOutcome(
                                        finish_reason=FinishReason.ERROR,
                                        error_code="TOOL_NOT_ALLOWED",
                                        error_message="the DSH runtime called a tool outside the Learning Profile",
                                    )
                                )
                                self.process.terminate(
                                    timeout_seconds=self.runtime_config.cancel_timeout_seconds
                                )
                                return
                            if isinstance(call_id, str) and isinstance(tool, str) and tool:
                                self._tool_names[call_id] = tool
                        self.callbacks.on_event(draft)
                    if decoded.text is not None:
                        final_text = decoded.text
                    if decoded.turn_end is not None:
                        finish = decoded.turn_end
                    continue
                if method == "session.status":
                    if (
                        params.get("sessionId") == self.session_id
                        and params.get("status") == "idle"
                    ):
                        break
                    continue
                # Unknown notifications are ignored on purpose.
        except BaseException as exc:  # noqa: BLE001 - the run must always settle
            # Log the redacted message, not the traceback: ``str(exc)`` may carry
            # a provider/runtime echo of the credential.
            logger.error(
                "dsh run %s failed in its worker: %s",
                self.run_id,
                self._redact(redact_exception(exc, self._redactions)),
            )
            self._finish(
                RuntimeOutcome(
                    finish_reason=FinishReason.ERROR,
                    error_code="PROVIDER_UNAVAILABLE",
                    error_message=with_provider_context(
                        redact_exception(exc, self._redactions),
                        provider=self.config.provider,
                        provider_id=self.config.provider_profile_id,
                        model_id=self.config.model_id,
                        base_url=self.config.base_url,
                    ),
                )
            )
            return

        # Idle: confirm quiescence before declaring the run finished.
        try:
            self.process.request(
                "session/wait",
                {"sessionId": self.session_id},
                timeout_seconds=self.runtime_config.request_timeout_seconds,
            )
        except DshError as exc:
            logger.debug(
                "session/wait after idle failed for %s: %s",
                self.run_id,
                redact_text(str(exc), self._redactions),
            )

        if self._cancelled.is_set():
            return
        if final_text and not emitted_text:
            # No streamed delta arrived; still surface the committed answer so
            # the UI never shows an empty bubble for a completed turn.
            self.callbacks.on_event(
                RuntimeEventDraft(type=EventType.TEXT_DELTA, payload={"text": final_text})
            )
        turn = finish or TurnEnd(
            kind="completed", provider_code=None, message=None, http_status=None
        )
        mapped = FINISH_REASON_MAP.get(turn.kind, FinishReason.ERROR)
        failure_kwargs: dict[str, object] = {}
        if mapped is FinishReason.ERROR:
            # The adapter reported a failure: classify it once, here, so the
            # run's error code, provider code and HTTP status stay consistent.
            failure_kwargs = turn.failure(model_id=self.config.model_id).outcome_kwargs()
            raw_msg = failure_kwargs.get("error_message")
            redacted = redact_text(raw_msg, self._redactions) if isinstance(raw_msg, str) else ""
            failure_kwargs["error_message"] = with_provider_context(
                redacted,
                provider=self.config.provider,
                provider_id=self.config.provider_profile_id,
                model_id=self.config.model_id,
                base_url=self.config.base_url,
            )
        self._finish(
            RuntimeOutcome(
                finish_reason=mapped,
                final_response=final_text or "",
                **failure_kwargs,  # type: ignore[arg-type]
            )
        )

    def _finish(self, outcome: RuntimeOutcome) -> None:
        if self._finished.is_set() or self._cancelled.is_set():
            # A cancelled run already has its terminal state; reporting an
            # outcome here would race that commit with a contradictory one.
            return
        self._finished.set()
        # Stop the runtime before deleting its home. DSH reads ``--patch`` files
        # only during boot (nothing re-reads them mid-session), so the per-run
        # patch - the only file that names the credential variable - can go at
        # the same time.
        try:
            self.process.shutdown(
                timeout_seconds=self.runtime_config.shutdown_timeout_seconds
            )
        except BaseException:  # noqa: BLE001 - stopping is best effort
            pass
        self._resources.release(
            timeout_seconds=self.runtime_config.shutdown_timeout_seconds
        )
        try:
            self.callbacks.on_finished(outcome)
        except BaseException:  # noqa: BLE001 - a callback failure must not leak
            logger.error(
                "on_finished failed for dsh run %s: %s",
                self.run_id,
                self._redact("callback raised"),
            )


# This module is the adapter's public surface: the classes and protocol helpers
# callers and tests import live in the focused modules, and are re-exported here
# so an import of ``dsh_runtime`` keeps working.
__all__ = [
    "DEFAULT_PROFILE",
    "DEFAULT_PROVIDER_ROUTE",
    "FINISH_REASON_MAP",
    "DshError",
    "DshRpcError",
    "DshRuntime",
    "DshRuntimeConfig",
    "DshTimeout",
    "DshTransportClosed",
    "ProviderFailure",
    "TurnEnd",
    "assistant_text",
    "classify_provider_error",
    "extract_http_status",
    "map_session_event",
    "turn_finish_reason",
    "usage_totals",
]
