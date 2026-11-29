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
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Callable, Mapping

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
    DshError,
    DshRpcError,
    DshTimeout,
    DshTransportClosed,
    RuntimeProcess as _RuntimeProcess,
)
from app.services.agent.provider_failures import (
    ProviderFailure,
    classify_provider_error,
    extract_http_status,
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

DEFAULT_PROFILE = "sdk"
DEFAULT_PROVIDER_ROUTE = "deepseek-official"
POLL_SECONDS = 0.2

# ``_EOF`` and ``_RuntimeProcess`` stay bound on this module - as private aliases
# of the transport's public names - because this is the adapter entry point and
# callers (including focused tests) replace them here to fake a child process.
# The behaviour of both lives in ``dsh_transport``.
_CANCELLED = object()

# Session event types this adapter turns into the frozen AgentEvent types. Every
# other DSH event (turn/step/system/request/title bookkeeping) is deliberately
# dropped: the event stream in the UI is the six contract types, not DSH's log.
TEXT_CHUNK_TYPES = frozenset({"text", "delta", "text_delta", "content"})
ARTIFACT_EVENT_PREFIX = "artifact/"


# ---------------------------------------------------------------------------
# Session event mapping (pure)
# ---------------------------------------------------------------------------


def _text_of(chunk: Mapping[str, Any]) -> str | None:
    for key in ("text", "delta", "content"):
        value = chunk.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _token_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def usage_totals(usage: Mapping[str, Any]) -> dict[str, int]:
    """``TokenUsage`` (dsh-session contract) → the three canonical measurements.

    Contract shape: ``{inputTokens, outputTokens, totalTokens?, cacheReadTokens?,
    cacheWriteTokens?, reasoningTokens?}``.

    * ``prompt`` = inputTokens + cacheReadTokens + cacheWriteTokens: a cached
      token was still part of the prompt the provider processed. Note that the
      *price* of cached tokens is usually much lower — that discount is not
      modelled here, so a cost estimate built on this number can be slightly
      high. It never silently reports a smaller prompt than the provider saw.
    * ``completion`` = outputTokens (reasoningTokens are part of what the
      provider charged for, and providers that report them separately still
      include them in ``outputTokens`` on this gateway).
    * ``total`` = totalTokens when reported, otherwise prompt + completion.

    A metric with no measured component is left out rather than reported as 0,
    so the accounting layer keeps its "unknown is not zero" rule.
    """

    def count(name: str) -> int | None:
        return _token_count(usage.get(name))

    prompt_parts = [
        value
        for value in (
            count("inputTokens"),
            count("cacheReadTokens"),
            count("cacheWriteTokens"),
        )
        if value is not None
    ]
    prompt = sum(prompt_parts) if prompt_parts else None
    completion = count("outputTokens")
    total = count("totalTokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    measured: dict[str, int] = {}
    if prompt is not None:
        measured["prompt_tokens"] = prompt
    if completion is not None:
        measured["completion_tokens"] = completion
    if total is not None:
        measured["total_tokens"] = total
    return measured


def tool_result_text(content: object) -> object:
    """Recover the model-facing text of one tool result message.

    A live DSH answers a tool call with a first-class tool-role message whose
    ``content`` is a block list; the text blocks are what the model saw, so they
    are joined exactly as DSH's own projection does (``resultText``). Content
    that carries no text block (an image, a rejected call) keeps its structure
    instead of collapsing into ``null``, so an auditor can still see it.
    """

    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return content
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    if parts or not content:
        return "".join(parts)
    return content


def map_session_event(
    event: Mapping[str, Any],
    tool_names: Mapping[str, str] | None = None,
) -> tuple[RuntimeEventDraft, ...]:
    """Map one DSH session event to zero or more frozen AgentEvent types.

    Only the six contract event types leave this function. DSH's bookkeeping
    events (turn/step/system/request/title/inbox) are intentionally dropped: they
    are a runtime log, not a user-facing event stream.

    ``tool_names`` carries the run's ``callId -> tool name`` facts, because DSH's
    ``tool/result`` message identifies the call but never repeats its name.
    """

    event_type = event.get("type")
    data = event.get("data")
    if not isinstance(event_type, str):
        return ()
    payload: dict[str, Any] = data if isinstance(data, dict) else {}

    if event_type == "assistant/attempt":
        drafts: list[RuntimeEventDraft] = []
        stream = payload.get("stream")
        if isinstance(stream, list):
            for entry in stream:
                if not isinstance(entry, dict):
                    continue
                chunk = entry.get("chunk")
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("type") not in TEXT_CHUNK_TYPES:
                    continue
                text = _text_of(chunk)
                if text:
                    drafts.append(RuntimeEventDraft(type=EventType.TEXT_DELTA, payload={"text": text}))
        return tuple(drafts)

    if event_type == "assistant/message":
        # The one place a real session reports usage: the committed assistant
        # message carries ``usage: TokenUsage`` next to its content. There is no
        # separate usage event — an adapter that waits for one waits forever —
        # and the ``usage`` chunk inside ``assistant/attempt``'s stream repeats
        # the same numbers, so accounting here keeps one row per settled step.
        if event.get("surfaceOp") not in (None, "append"):
            # A rewrite supersedes an earlier message; the replacement carries
            # the numbers that count (same rule as ``tool/result``).
            return ()
        if payload.get("interrupted") is True:
            # The step never settled, so its numbers are not a complete
            # measurement of it. The settled message that follows reports them.
            return ()
        usage = payload.get("usage")
        if isinstance(usage, dict):
            measured = usage_totals(usage)
            if measured:
                return (RuntimeEventDraft(type=EventType.USAGE, payload=measured),)
        return ()

    if event_type == "tool/call":
        return (
            RuntimeEventDraft(
                type=EventType.TOOL_PROPOSED,
                payload={
                    "callId": payload.get("callId") or payload.get("id"),
                    "tool": payload.get("name") or payload.get("tool") or payload.get("toolName"),
                    "arguments": payload.get("args") or payload.get("arguments") or payload.get("input") or {},
                },
            ),
        )

    if event_type == "tool/result":
        # Live DSH shape (dsh-session): ``data.message`` is a tool-role message
        # carrying ``toolCallId``/``content``/``isError``; there is no top-level
        # ``callId``/``name``/``result``. A rewritten result (``surfaceOp`` other
        # than ``append``) supersedes an earlier one rather than adding a new
        # answer, which is how DSH's own projection treats it.
        if event.get("surfaceOp") not in (None, "append"):
            return ()
        message = payload.get("message")
        owner = message if isinstance(message, dict) else payload
        call_id = (
            owner.get("toolCallId")
            or payload.get("toolCallId")
            or owner.get("callId")
            or payload.get("callId")
        )
        tool = (
            owner.get("name") or payload.get("name") or payload.get("tool") or payload.get("toolName")
        )
        if tool is None and tool_names and call_id is not None:
            tool = tool_names.get(str(call_id))
        is_error = owner.get("isError")
        if is_error is None:
            is_error = payload.get("isError")
        return (
            RuntimeEventDraft(
                type=EventType.TOOL_RESULT,
                payload={
                    "callId": call_id,
                    "tool": tool,
                    "ok": not bool(is_error) and not bool(payload.get("error")),
                    "result": tool_result_text(owner.get("content")),
                },
            ),
        )

    lowered = event_type.lower()
    if lowered.startswith(ARTIFACT_EVENT_PREFIX):
        return (RuntimeEventDraft(type=EventType.ARTIFACT_READY, payload=dict(payload)),)

    return ()


def assistant_text(event: Mapping[str, Any]) -> str | None:
    """Extract the committed assistant text from an ``assistant/message`` event."""

    if event.get("type") != "assistant/message":
        return None
    data = event.get("data")
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    owner = message if isinstance(message, dict) else data
    content = owner.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """The parsed ``turn/end`` reason."""

    kind: str
    provider_code: str | None
    message: str | None
    http_status: int | None

    def failure(self, *, model_id: str | None = None) -> ProviderFailure:
        return classify_provider_error(
            provider_code=self.provider_code,
            message=self.message,
            http_status=self.http_status,
            model_id=model_id,
        )


def turn_finish_reason(event: Mapping[str, Any]) -> TurnEnd | None:
    """Return the parsed ``turn/end`` reason, including any HTTP status."""

    if event.get("type") != "turn/end":
        return None
    data = event.get("data")
    reason = data.get("reason") if isinstance(data, dict) else None
    if not isinstance(reason, dict):
        return None
    kind = reason.get("kind")
    if not isinstance(kind, str):
        return None
    error = reason.get("error")
    provider_code = message = None
    http_status = None
    if isinstance(error, dict):
        raw_code = error.get("code")
        provider_code = str(raw_code) if isinstance(raw_code, (str, int)) else None
        raw_message = error.get("message")
        message = str(raw_message) if raw_message is not None else None
        http_status = extract_http_status(error)
    return TurnEnd(
        kind=kind,
        provider_code=provider_code,
        message=message,
        http_status=http_status,
    )

FINISH_REASON_MAP: Mapping[str, FinishReason] = {
    "completed": FinishReason.COMPLETED,
    "max-tokens": FinishReason.MAX_TOKENS,
    "max_tokens": FinishReason.MAX_TOKENS,
    "error": FinishReason.ERROR,
    "aborted": FinishReason.CANCELLED,
    "cancelled": FinishReason.CANCELLED,
    "interrupted": FinishReason.INTERRUPTED,
}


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

    def _take(self, run_id: str) -> "_Session | None":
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
                            error_message=(
                                "the DSH runtime exited before the run finished "
                                f"({self.process.diagnostics()})"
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
                    for draft in map_session_event(event, self._tool_names):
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
                    text = assistant_text(event)
                    if text is not None:
                        final_text = text
                    reason = turn_finish_reason(event)
                    if reason is not None:
                        finish = reason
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
                    error_message=redact_exception(exc, self._redactions),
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
            if isinstance(failure_kwargs.get("error_message"), str):
                failure_kwargs["error_message"] = redact_text(
                    failure_kwargs["error_message"], self._redactions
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


__all__ = [
    "DshError",
    "DshRpcError",
    "DshRuntime",
    "DshRuntimeConfig",
    "DshTimeout",
    "DshTransportClosed",
    "FINISH_REASON_MAP",
    "ProviderFailure",
    "TurnEnd",
    "assistant_text",
    "classify_provider_error",
    "extract_http_status",
    "map_session_event",
    "turn_finish_reason",
]
