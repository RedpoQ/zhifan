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

import hashlib
import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from app.services.agent.learning_profile import (
    MCP_CONFIG_FILENAME,
    MCP_READY_FILENAME,
    MODEL_TOOL_NAMES,
    READY_FILENAME,
    McpRunConfig,
    mcp_patch_text,
    mcp_public_tool_name,
    publish_run_skills,
    run_skill_patch_text,
    validate_mcp_receipt,
    validate_profile_receipt,
)
from app.services.agent.policy_snapshot import GRANT_FREE_WRITE_TOOL
from app.services.agent.prompt import build_prompt, build_system_prompt, render_dsh_persona_patch
from app.services.agent.run_credential_delivery import write_private_text
from app.services.agent.run_service import RunInterrupted
from app.services.agent.runtime_adapter import (
    PROVIDER_ERROR_TO_DOMAIN,
    EventType,
    FinishReason,
    RunHandle,
    RuntimeAdapter,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    ProviderErrorKind,
    RunPreparation,
    RunPreparationSource,
    RuntimeStartError,
    RuntimeStartRequest,
    RuntimeUnavailable,
)

logger = logging.getLogger(__name__)

DEFAULT_PROFILE = "sdk"
DEFAULT_PROVIDER_ROUTE = "deepseek-official"
MAX_STDERR_LINES = 200
POLL_SECONDS = 0.2

_EOF = object()
_CANCELLED = object()

# Session event types this adapter turns into the frozen AgentEvent types. Every
# other DSH event (turn/step/system/request/title bookkeeping) is deliberately
# dropped: the event stream in the UI is the six contract types, not DSH's log.
TEXT_CHUNK_TYPES = frozenset({"text", "delta", "text_delta", "content"})
ARTIFACT_EVENT_PREFIX = "artifact/"


# ---------------------------------------------------------------------------
# Errors (all carry a frozen domain code)
# ---------------------------------------------------------------------------


class DshError(RuntimeError):
    code = "PROVIDER_UNAVAILABLE"


class DshTransportClosed(DshError):
    """The runtime closed stdout or the write failed."""


class DshTimeout(DshError):
    """A request exceeded its bounded wait."""


class DshRpcError(DshError):
    """The runtime answered with a JSON-RPC error."""

    def __init__(self, code: int | None, message: str, data: object = None) -> None:
        super().__init__(message)
        self.rpc_code = code
        self.data = data


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DshRuntimeConfig:
    """Launch configuration for one DSH runtime factory.

    ``home_root`` must be an absolute path: every run gets
    ``<home_root>/<run_id>`` as its ``DSH_HOME``, so the user's ``~/.dsh`` is
    never read or written (the SDK has the same rule).
    """

    home_root: Path
    dsh_bin: Path | None = None
    profile: str = DEFAULT_PROFILE
    patches: tuple[Path, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    #: Static Learning Profile assets. ``None`` preserves the convergence-only
    #: adapter used by focused tests and the rollback path.
    profile_root: Path | None = None
    #: Database the per-run MCP server may read. Required only when the run's
    #: policy allows domain tools.
    db_path: Path | str | None = None
    #: Per-run launch preparation (credential delivery). ``None`` means "launch
    #: with the static ``patches``/``env`` only" - the mode the adapter's own
    #: tests use, and the mode a future non-credential runtime would use.
    run_preparation: RunPreparationSource | None = None
    #: When False (the production default), the run's DSH home is removed when
    #: the run settles: it holds session transcripts, not product data. Set True
    #: only for a debugging session that needs to inspect the home afterwards.
    keep_home: bool = False
    initialize_timeout_seconds: float = 30.0
    request_timeout_seconds: float = 30.0
    shutdown_timeout_seconds: float = 2.0
    cancel_timeout_seconds: float = 3.0
    run_timeout_seconds: float = 900.0
    launch_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        root = Path(self.home_root)
        if not root.is_absolute():
            raise ValueError("home_root must be an absolute path")
        if self.profile_root is not None and not Path(self.profile_root).is_absolute():
            raise ValueError("profile_root must be an absolute path")
        if self.run_preparation is not None and not self.patches:
            # A credential-delivering runtime is a production runtime. Without a
            # static patch nothing replaces DSH's default tool roster (shell,
            # filesystem, web), which would bypass ActionDispatcher entirely.
            # This is the hard precondition behind the empty-patches guard in
            # ``_validated_patches``: that guard can only check the patches it is
            # given, so the requirement is enforced here.
            raise ValueError(
                "a run-preparation runtime requires at least one static patch "
                "(the tool-roster convergence layer)"
            )


# ---------------------------------------------------------------------------
# Diagnostic redaction
# ---------------------------------------------------------------------------

#: An env var whose *name* looks like a credential is redacted from diagnostics
#: even outside the per-run preparation (trial/config injections).
_CREDENTIAL_ENV_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH)", re.IGNORECASE
)
REDACTION_PLACEHOLDER = "***"


def _redact_exception(exc: BaseException, redactions: Sequence[str]) -> str:
    return redact_text(f"{type(exc).__name__}: {exc}", redactions)


def redact_text(text: str, redactions: Sequence[str]) -> str:
    """Replace every known credential value in ``text`` with ``***``.

    Truncation is not redaction: a runtime or provider may echo a key in a
    stderr tail, an error body or a JSON-RPC message, and that string must never
    reach a run row, an event, an HTTP response or a log line. Longer values are
    replaced first so a value that contains another one is not half-redacted.
    """

    result = text
    for value in sorted({v for v in redactions if v}, key=len, reverse=True):
        result = result.replace(value, REDACTION_PLACEHOLDER)
    return result


# ---------------------------------------------------------------------------
# Process + JSON-RPC transport
# ---------------------------------------------------------------------------


def _remove_runtime_home(path: Path) -> None:
    # Windows can briefly retain directory handles after the launcher exits.
    for delay in (0, 0.05, 0.1, 0.2, 0.4):
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            if not path.exists():
                return
        except OSError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 145}:
                break
    logger.warning("could not remove DSH runtime home %s", path.name)


class _RuntimeProcess:
    """One spawned runtime: framing, correlation, diagnostics."""

    def __init__(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: Path | None,
        redactions: Sequence[str] = (),
    ) -> None:
        self.args = tuple(args)
        self._redactions = tuple(value for value in redactions if value)
        child_env = dict(env)
        if os.name == "nt" and (system_root := os.environ.get("SystemRoot")):
            child_env.setdefault("SystemRoot", system_root)
        self.proc = subprocess.Popen(
            list(args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=child_env,
            cwd=None if cwd is None else str(cwd),
            # Own process group/session: cancellation must be able to stop the
            # whole tree the runtime may have spawned.
            start_new_session=True,
        )
        if os.name == "nt" and self.proc.stderr is not None:
            self.proc.stderr.reconfigure(errors="replace")
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._responses: dict[str, queue.Queue[Any]] = {}
        self._notifications: queue.Queue[Any] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._stdout_violations: list[str] = []
        self._closed = threading.Event()
        self._next_id = 0
        self._reader = threading.Thread(target=self._read_stdout, name="dsh-stdout", daemon=True)
        self._stderr_reader = threading.Thread(
            target=self._read_stderr, name="dsh-stderr", daemon=True
        )
        self._reader.start()
        self._stderr_reader.start()

    # -- state -----------------------------------------------------------
    def _redact(self, text: str) -> str:
        return redact_text(text, self._redactions)

    @property
    def pid(self) -> int | None:
        return self.proc.pid

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    @property
    def stdout_violations(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._stdout_violations)

    @property
    def stderr_tail(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._stderr_lines[-20:])

    def diagnostics(self) -> str:
        tail = " | ".join(self.stderr_tail)
        exit_code = self.proc.poll()
        parts = [f"exit={exit_code}"]
        if tail:
            parts.append(f"stderr={tail}")
        violations = len(self.stdout_violations)
        if violations:
            parts.append(f"stdout_violations={violations}")
        # Every consumer of diagnostics (error messages, logs, run rows) gets the
        # redacted form, so a credential echoed to stderr cannot leak.
        return redact_text("; ".join(parts), self._redactions)

    # -- requests --------------------------------------------------------
    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float | None,
    ) -> dict[str, Any]:
        if self._closed.is_set():
            raise DshTransportClosed(f"runtime is not running ({self.diagnostics()})")
        with self._lock:
            self._next_id += 1
            request_id = f"zhifan-{self._next_id}"
            waiter: queue.Queue[Any] = queue.Queue()
            self._responses[request_id] = waiter
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = dict(params)
        try:
            self._write(message)
        except BaseException:
            with self._lock:
                self._responses.pop(request_id, None)
            raise
        try:
            item = waiter.get(timeout=timeout_seconds)
        except queue.Empty:
            with self._lock:
                self._responses.pop(request_id, None)
            raise DshTimeout(
                f"{method} timed out after {timeout_seconds}s ({self.diagnostics()})"
            ) from None
        finally:
            with self._lock:
                self._responses.pop(request_id, None)
        if item is _EOF:
            raise DshTransportClosed(f"{method} failed: runtime exited ({self.diagnostics()})")
        if isinstance(item, DshRpcError):
            raise item
        if not isinstance(item, dict):
            return {}
        return item

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = dict(params)
        self._write(message)

    def next_notification(self, timeout: float) -> Any:
        try:
            return self._notifications.get(timeout=timeout)
        except queue.Empty:
            return None

    # -- termination -----------------------------------------------------
    def terminate(self, *, timeout_seconds: float) -> None:
        """Stop the whole process group; the runtime treats SIGTERM as a clean exit."""

        self._close_stdin()
        if os.name == "nt":
            self._terminate_windows(timeout_seconds=timeout_seconds)
            return
        if self.proc.poll() is None:
            self._signal_group(signal.SIGTERM)
            try:
                self.proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                self._signal_group(signal.SIGKILL)
                try:
                    self.proc.wait(timeout=timeout_seconds)
                except subprocess.TimeoutExpired:  # pragma: no cover - defensive
                    logger.warning("dsh runtime %s did not exit after SIGKILL", self.pid)

    def _terminate_windows(self, *, timeout_seconds: float) -> None:
        # EOF lets the SDK close its MCP children before the launcher exits.
        try:
            self.proc.wait(timeout=timeout_seconds)
            return
        except subprocess.TimeoutExpired:
            pass
        system_root = os.environ.get("SystemRoot")
        if system_root and self.proc.poll() is None:
            taskkill = Path(system_root) / "System32" / "taskkill.exe"
            try:
                subprocess.run(
                    [str(taskkill), "/PID", str(self.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=timeout_seconds, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            logger.warning("dsh runtime %s did not exit after termination", self.pid)

    def shutdown(self, *, timeout_seconds: float) -> None:
        """Ask politely, then terminate."""

        if self.proc.poll() is None:
            try:
                self.request("shutdown", None, timeout_seconds=timeout_seconds)
            except DshError as exc:
                logger.debug("dsh shutdown request failed: %s", self._redact(str(exc)))
        self.terminate(timeout_seconds=timeout_seconds)

    # -- internals -------------------------------------------------------
    def _signal_group(self, signum: int) -> None:
        try:
            if hasattr(os, "killpg"):
                os.killpg(os.getpgid(self.proc.pid), signum)
            else:  # pragma: no cover - non-POSIX
                self.proc.send_signal(signum)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                self.proc.send_signal(signum)
            except (ProcessLookupError, OSError):
                pass

    def _close_stdin(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except (OSError, ValueError):
            pass

    def _write(self, message: Mapping[str, Any]) -> None:
        if self.proc.stdin is None:
            raise DshTransportClosed("runtime stdin is closed")
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
        try:
            with self._write_lock:
                self.proc.stdin.write(payload)
                self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise DshTransportClosed(
                f"failed to write to the runtime ({self.diagnostics()})"
            ) from exc

    def _read_stdout(self) -> None:
        stdout = self.proc.stdout
        assert stdout is not None
        try:
            for raw in stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    # stdout is the protocol stream. Record the pollution, never
                    # treat it as data: a stray print means a broken deployment.
                    with self._lock:
                        self._stdout_violations.append(line[:200])
                    logger.warning(
                        "dsh runtime polluted stdout: %s",
                        self._redact(line[:200]),
                    )
                    continue
                if not isinstance(message, dict):
                    with self._lock:
                        self._stdout_violations.append(line[:200])
                    logger.warning("dsh runtime wrote a non-object frame")
                    continue
                self._handle_message(message)
        finally:
            # The process is gone; give the stderr reader a moment to drain so a
            # diagnostic built right after EOF contains its tail (which is then
            # redacted before any consumer sees it).
            self._stderr_reader.join(timeout=0.5)
            self._closed.set()
            self._fail_all()

    def _read_stderr(self) -> None:
        stderr = self.proc.stderr
        assert stderr is not None
        for raw in stderr:
            line = raw.rstrip()
            if not line:
                continue
            with self._lock:
                self._stderr_lines.append(line)
                if len(self._stderr_lines) > MAX_STDERR_LINES:
                    del self._stderr_lines[: len(self._stderr_lines) - MAX_STDERR_LINES]

    def _handle_message(self, message: Mapping[str, Any]) -> None:
        request_id = message.get("id")
        method = message.get("method")
        if isinstance(request_id, str) and isinstance(method, str):
            self._answer_server_request(request_id, method, message.get("params"))
            return
        if isinstance(request_id, str):
            with self._lock:
                waiter = self._responses.get(request_id)
            if waiter is None:
                return
            error = message.get("error")
            if isinstance(error, dict):
                waiter.put(
                    DshRpcError(
                        error.get("code") if isinstance(error.get("code"), int) else None,
                        self._redact(str(error.get("message") or "JSON-RPC error")),
                        error.get("data"),
                    )
                )
            else:
                result = message.get("result")
                waiter.put(result if isinstance(result, dict) else {})
            return
        if isinstance(method, str):
            self._notifications.put({"method": method, "params": message.get("params")})

    def _answer_server_request(self, request_id: str, method: str, params: Any) -> None:
        """Answer the two interactive requests this slice does not support.

        An unanswered server request blocks the runtime, so the answer must be an
        explicit refusal, not silence: approvals are rejected (no interactive
        approval in Desktop V1 yet) and user questions are dismissed.
        """

        _ = params
        if method == "approval/request":
            logger.info("dsh requested approval; rejecting (no interactive approval yet)")
            reply: dict[str, Any] = {"outcome": "rejected"}
        elif method == "user-question/ask":
            logger.info("dsh asked the user a question; dismissing")
            reply = {"cancelled": True}
        else:
            logger.warning("unsupported dsh server request %r; replying with an error", method)
            try:
                self._write(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32601, "message": f"unsupported request {method}"},
                    }
                )
            except DshError:
                pass
            return
        try:
            self._write({"jsonrpc": "2.0", "id": request_id, "result": reply})
        except DshError:
            pass

    def _fail_all(self) -> None:
        with self._lock:
            waiters = list(self._responses.values())
            self._responses.clear()
        for waiter in waiters:
            waiter.put(_EOF)
        self._notifications.put(_EOF)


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


# Matches the leading HTTP status some adapters put in front of the body, e.g.
# llm-pi-ai's `"401: {\"message\": \"…\"}"`. Deliberately anchored: a bare
# three-digit match anywhere would also hit stack-trace line numbers.
_LEADING_HTTP_STATUS = re.compile(r"^\s*([1-5]\d{2})\s*[:\-\u2013]")
# Labelled form, e.g. "HTTP 502" or "statusCode: 429". The label is required: a
# bare number anywhere in a message is usually a line number, not a status.
_LABELLED_HTTP_STATUS = re.compile(
    r"\b(?:HTTP|status(?:Code)?)\b\W{0,4}([1-5]\d{2})\b", re.IGNORECASE
)

# Message shapes that identify a local configuration problem rather than an
# outage. Kept as patterns, not equality checks, because the wording belongs to
# the adapter and changes between releases.
_MISSING_CREDENTIAL_HINTS = (
    "no api key",
    "missing credential",
    "missing_credential",
    "api key is not set",
    "no credential",
)
_AUTH_HINTS = ("unauthorized", "invalid api key", "invalid_api_key", "authentication")
_MODEL_HINTS = (
    "no configured model",
    "unsupported model",
    "unknown model",
    "no adapter registered",
    "model not found",
    "model is not configured",
)
_UNAVAILABLE_HINTS = (
    "econnrefused",
    "etimedout",
    "enotfound",
    "econnreset",
    "fetch failed",
    "network",
    "socket hang up",
    "timed out",
    "timeout",
    "service unavailable",
    "bad gateway",
)


@dataclass(frozen=True, slots=True)
class ProviderFailure:
    """A classified provider failure, ready to become a terminal run outcome."""

    kind: ProviderErrorKind
    domain_code: str
    provider_code: str | None
    http_status: int | None
    message: str | None

    def outcome_kwargs(self) -> dict[str, object]:
        return {
            "error_code": self.domain_code,
            "error_message": self.message,
            "provider_code": self.provider_code,
            "http_status": self.http_status,
        }


def extract_http_status(*values: object) -> int | None:
    """First HTTP status found in a structured field or a message prefix."""

    for value in values:
        if isinstance(value, dict):
            for key in ("status", "statusCode", "httpStatus", "status_code"):
                candidate = value.get(key)
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    if 100 <= candidate <= 599:
                        return candidate
            found = extract_http_status(*value.values())
            if found is not None:
                return found
        elif isinstance(value, list):
            found = extract_http_status(*value)
            if found is not None:
                return found
        elif isinstance(value, str):
            # Only a bounded prefix is inspected: an error message can be huge,
            # and the status this adapter reports sits at the start of it.
            head = value[:200]
            match = _LEADING_HTTP_STATUS.match(head) or _LABELLED_HTTP_STATUS.search(head)
            if match:
                return int(match.group(1))
    return None


def classify_provider_error(
    *,
    provider_code: str | None = None,
    message: str | None = None,
    http_status: int | None = None,
    model_id: str | None = None,
) -> ProviderFailure:
    """Map an adapter's error report onto the provider failure kinds.

    Order matters: an explicit status code beats an adapter code, which beats
    message hints. ``MISSING_CREDENTIAL`` is checked before the generic auth hint
    so "no API key" is not reported as a rejected key.

    ``model_id`` is what the caller asked for. A 403/404 that names that model is
    not "the credential was refused" - the key was accepted and this model is not
    available to it - so it gets its own kind. Without the model id in the
    message the distinction cannot be made and the status decides.
    """

    lowered = (message or "").lower()
    code_upper = (provider_code or "").upper()
    status = http_status
    model = (model_id or "").strip().lower()
    names_model = bool(model) and model in lowered

    if code_upper == "MISSING_CREDENTIAL" or any(
        hint in lowered for hint in _MISSING_CREDENTIAL_HINTS
    ):
        kind = ProviderErrorKind.MISSING_CREDENTIAL
    elif status in (403, 404) and names_model:
        kind = ProviderErrorKind.MODEL_NOT_ENTITLED
    elif status in (401, 403) or code_upper in {"AUTH", "AUTH_INVALID", "UNAUTHORIZED"}:
        kind = ProviderErrorKind.AUTH_INVALID
        # An auth failure without a status is still an auth failure: 401 is the
        # only status the gateway documents for it.
        status = status or 401
    elif code_upper in {"MODEL_NOT_CONFIGURED", "MODEL_UNKNOWN"} or any(
        hint in lowered for hint in _MODEL_HINTS
    ):
        kind = ProviderErrorKind.MODEL_NOT_CONFIGURED
    elif any(hint in lowered for hint in _AUTH_HINTS):
        kind = ProviderErrorKind.AUTH_INVALID
        status = status or 401
    elif status is not None and status >= 500:
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE
    elif status in (408, 429):
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE
    else:
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE

    return ProviderFailure(
        kind=kind,
        domain_code=PROVIDER_ERROR_TO_DOMAIN[kind],
        provider_code=provider_code,
        http_status=status if kind is not ProviderErrorKind.MISSING_CREDENTIAL else status,
        message=message,
    )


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
        # Freeze static profile patch contents by slot position (keyed off the
        # raw un-resolved path) at adapter construction. Per-run provider
        # patches are separate and intentionally generated later.
        records: list[tuple[Path, Path, bytes | None]] = []
        for patch in config.patches:
            raw_path = Path(patch).expanduser()
            resolved_path = raw_path.resolve()
            if raw_path.is_symlink():
                digest = None
            else:
                try:
                    digest = hashlib.sha256(raw_path.read_bytes()).digest()
                except OSError:
                    digest = None
            records.append((raw_path, resolved_path, digest))
        self._static_patch_records: tuple[tuple[Path, Path, bytes | None], ...] = tuple(records)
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
        preparation = self._prepare(request)
        home: Path | None = None
        process: _RuntimeProcess | None = None
        try:
            patches = self._validated_patches(
                () if preparation is None else preparation.patches
            )
            home = self._home_for(request.run_id)
            # The home holds session transcripts (user input / model output), so
            # it is private from creation and removed when the run settles.
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(home, 0o700)
            policy = request.tool_policy
            persona = home / "zhifan-teaching.yaml"
            write_private_text(
                persona,
                render_dsh_persona_patch(
                    build_system_prompt(
                        request,
                        include_artifacts=(
                            self._config.profile_root is not None and policy is not None
                            and GRANT_FREE_WRITE_TOOL in policy.allowed_tools
                        ),
                        artifact_tool_name=mcp_public_tool_name(GRANT_FREE_WRITE_TOOL),
                        native_skills=self._config.profile_root is not None,
                    )
                ),
            )
            patches = (*patches, persona)
            receipt: Path | None = None
            mcp_receipt: Path | None = None
            allowed_model_tools = set(MODEL_TOOL_NAMES)
            if self._config.profile_root is not None:
                skills = home / "skills"
                # A reused run id must not retain candidates from an older route.
                shutil.rmtree(skills, ignore_errors=True)
                allowed_skills = publish_run_skills(request, skills)
                profile_run_patch = home / "zhifan-learning-profile-run.json"
                write_private_text(
                    profile_run_patch,
                    run_skill_patch_text(skills, enabled=bool(allowed_skills)),
                )
                patches = (*patches, profile_run_patch)
                receipt = home / READY_FILENAME
                # A reused run id must never satisfy readiness with a stale file.
                receipt.unlink(missing_ok=True)
                if policy is not None and policy.allowed_tools:
                    if self._config.db_path is None:
                        raise RuntimeStartError(
                            "MCP domain tools require a run database",
                            code="MODEL_NOT_CONFIGURED",
                        )
                    mcp_receipt = home / MCP_READY_FILENAME
                    mcp_receipt.unlink(missing_ok=True)
                    mcp_config = home / MCP_CONFIG_FILENAME
                    write_private_text(mcp_config, McpRunConfig(
                        Path(self._config.db_path).resolve(),
                        request.run_id,
                        policy,
                        mcp_receipt,
                    ).to_text())
                    mcp_patch = home / "zhifan-mcp.patch.json"
                    write_private_text(mcp_patch, mcp_patch_text(
                        mcp_config, timeout_ms=int(self._config.run_timeout_seconds * 1000),
                    ))
                    patches = (*patches, mcp_patch)
                    allowed_model_tools.update(
                        mcp_public_tool_name(name) for name in policy.allowed_tools
                    )

            env = {
                "DSH_HOME": str(home),
                "DSH_TELEMETRY_DISABLED": "1",
                **dict(self._config.env),
            }
            if receipt is not None:
                env["ZHIFAN_PROFILE_READY"] = str(receipt)
            provider_route = request.config.provider or DEFAULT_PROVIDER_ROUTE
            if preparation is not None:
                # Child-process environment only: never os.environ. The value
                # is the credential; the preparation's name is unique per run.
                env.update(preparation.env)
                if preparation.provider_route:
                    provider_route = preparation.provider_route
            # DSH derives OpenCode's affinity header from the SDK session ID.
            # Each run has its own DSH_HOME even when the ID follows the conversation.
            provider_host = urlsplit(request.config.base_url).hostname or ""
            if request.conversation_id and provider_host == "opencode.ai":
                session_id = request.conversation_id
            else:
                session_id = f"zhifan-{request.run_id}"
            args = (*launch_args, "--profile", self._config.profile)
            for patch in patches:
                args = (*args, "--patch", str(patch))

            redactions = self._redactions(preparation, env)
            try:
                process = _RuntimeProcess(
                    args, env=env, cwd=home, redactions=redactions
                )
            except OSError as exc:
                raise RuntimeStartError(
                    f"could not start the DSH runtime: {_redact_exception(exc, redactions)}"
                ) from exc

            try:
                process.request(
                    "initialize",
                    {
                        "cwd": str(home),
                        "provider": provider_route,
                        "model": request.config.model_id,
                        **(
                            {"maxTokens": request.config.max_output_tokens}
                            if request.config.max_output_tokens
                            else {}
                        ),
                    },
                    timeout_seconds=self._config.initialize_timeout_seconds,
                )
                if receipt is not None:
                    validate_profile_receipt(receipt)
                if mcp_receipt is not None and request.tool_policy is not None:
                    validate_mcp_receipt(
                        mcp_receipt,
                        run_id=request.run_id,
                        tools=frozenset(
                            name.replace(".", "_")
                            for name in request.tool_policy.allowed_tools
                        ),
                    )
                process.request(
                    "session/prompt",
                    {
                        "sessionId": session_id,
                        "contentBlocks": [
                            {
                                "type": "text",
                                "text": build_prompt(request),
                            }
                        ],
                    },
                    timeout_seconds=self._config.request_timeout_seconds,
                )
            except DshError as exc:
                process.terminate(timeout_seconds=self._config.cancel_timeout_seconds)
                message = redact_text(str(exc), redactions)
                failure = classify_provider_error(
                    message=message,
                    http_status=extract_http_status(message),
                    model_id=request.config.model_id,
                )
                raise RuntimeStartError(
                    message,
                    code=failure.domain_code,
                    http_status=failure.http_status,
                    provider_code=failure.provider_code,
                ) from exc

            session = _Session(
                run_id=request.run_id,
                session_id=session_id,
                process=process,
                callbacks=callbacks,
                config=request.config,
                runtime=self._config,
                allowed_model_tools=(
                    frozenset(allowed_model_tools)
                    if self._config.profile_root is not None else None
                ),
                clock=self._clock,
                preparation=preparation,
                home=home,
                redactions=redactions,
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
            if process is not None and process.proc.poll() is None:
                try:
                    process.terminate(
                        timeout_seconds=self._config.cancel_timeout_seconds
                    )
                except BaseException:  # noqa: BLE001 - best effort on a failure path
                    pass
            if preparation is not None:
                preparation.cleanup()
            if home is not None and not self._config.keep_home:
                _remove_runtime_home(home)
            raise

    def _redactions(
        self, preparation: RunPreparation | None, env: Mapping[str, str]
    ) -> tuple[str, ...]:
        """Every value that must never reach a log line, event or response.

        The per-run preparation reports its credential; static config ``env``
        can also carry a credential in experiment mode, so a credential-looking
        name contributes its value too.
        """

        values: list[str] = []
        if preparation is not None:
            values.extend(preparation.redactions)
        for name, value in env.items():
            if value and _CREDENTIAL_ENV_NAME.search(name):
                values.append(value)
        return tuple(dict.fromkeys(values))

    def _prepare(self, request: RuntimeStartRequest) -> RunPreparation | None:
        source = self._config.run_preparation
        if source is None:
            return None
        try:
            return source.prepare(
                request.config, run_id=request.run_id, conversation_id=request.conversation_id,
            )
        except RuntimeStartError:
            raise
        except Exception as exc:  # noqa: BLE001 - a local config failure, not a 500
            raise RuntimeStartError(
                "the run's runtime configuration could not be prepared",
                code="MODEL_NOT_CONFIGURED",
            ) from exc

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
    def _take(self, run_id: str) -> "_Session | None":
        with self._lock:
            session = self._sessions.pop(run_id, None)
            if session is not None:
                violations = session.process.stdout_violations
                if violations:
                    self._violation_log[run_id] = violations
            return session

    def _home_for(self, run_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in run_id)
        home = (self._config.home_root / safe).resolve()
        root = self._config.home_root.resolve()
        if home != root and root not in home.parents:
            raise RuntimeStartError("refusing a DSH home outside home_root")
        return home

    def _validated_patches(self, extra: tuple[Path, ...] = ()) -> tuple[Path, ...]:
        resolved: list[Path] = []
        if len(self._config.patches) != len(self._static_patch_records):
            raise RuntimeStartError("DSH profile patch inventory changed after assembly")
        for patch, (expected_raw, expected_resolved, expected_hash) in zip(
            self._config.patches, self._static_patch_records, strict=True
        ):
            raw_path = Path(patch).expanduser()
            if raw_path != expected_raw:
                raise RuntimeStartError("DSH profile patch slot changed after assembly")
            if raw_path.is_symlink():
                raise RuntimeStartError(f"DSH profile patch cannot be a symlink: {raw_path}")
            path = raw_path.resolve()
            if not path.is_file():
                # A missing convergence patch would silently restore the default
                # tool roster (shell, filesystem). Fail instead of running an
                # unexpectedly powerful runtime.
                raise RuntimeStartError(f"DSH profile patch does not exist: {path}")
            if path != expected_resolved:
                raise RuntimeStartError("DSH profile patch target changed after assembly")
            try:
                current_hash = hashlib.sha256(raw_path.read_bytes()).digest()
            except OSError:
                raise RuntimeStartError("DSH profile patch cannot be read") from None
            if expected_hash is None or current_hash != expected_hash:
                raise RuntimeStartError("DSH profile patch changed after assembly")
            resolved.append(path)
        for patch in extra:
            raw_path = Path(patch).expanduser()
            if raw_path.is_symlink():
                raise RuntimeStartError(f"DSH profile patch cannot be a symlink: {raw_path}")
            path = raw_path.resolve()
            if not path.is_file():
                raise RuntimeStartError(f"DSH profile patch does not exist: {path}")
            resolved.append(path)
        return tuple(resolved)

    def _resolve_launch_args(self) -> tuple[str, ...]:
        if self._config.launch_args:
            return self._config.launch_args
        if self._config.dsh_bin is not None:
            return (str(Path(self._config.dsh_bin).expanduser().resolve()),)
        try:
            from deepseek_harness_runtime import resolve_bundled_launch_args  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeUnavailable(
                "the DSH runtime is not installed: neither an explicit dsh binary "
                "nor the deepseek-harness-runtime-bin package is available"
            ) from exc
        return tuple(resolve_bundled_launch_args())


class _Session:
    """Drives one run: notifications in, events out, bounded lifetime."""

    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        process: _RuntimeProcess,
        callbacks: RuntimeCallbacks,
        config: RuntimeConfigSnapshot,
        runtime: DshRuntimeConfig,
        clock: Callable[[], datetime],
        preparation: RunPreparation | None = None,
        home: Path | None = None,
        redactions: Sequence[str] = (),
        allowed_model_tools: frozenset[str] | None = None,
    ) -> None:
        self.run_id = run_id
        self.session_id = session_id
        self.process = process
        self.callbacks = callbacks
        self.config = config
        self.runtime_config = runtime
        self.clock = clock
        self.preparation = preparation
        self.home = home
        self._redactions = tuple(value for value in redactions if value)
        self._allowed_model_tools = allowed_model_tools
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
        self.process.terminate(timeout_seconds=self.runtime_config.cancel_timeout_seconds)
        self._finished.set()
        self._cleanup_preparation()
        self._cleanup_home()

    def close(self, *, timeout_seconds: float) -> None:
        self.process.shutdown(timeout_seconds=timeout_seconds)
        self._finished.set()
        self._worker.join(timeout=timeout_seconds)
        self._cleanup_preparation()
        self._cleanup_home()

    def _redact(self, text: str) -> str:
        return redact_text(text, self._redactions)

    def _cleanup_preparation(self) -> None:
        if self.preparation is not None:
            self.preparation.cleanup()

    def _cleanup_home(self) -> None:
        """Remove this run's DSH home once its process is stopped.

        The home holds session transcripts (user input and model output), so the
        retention policy is "run end", not "keep forever". A crashed process
        leaves one behind; the composition root sweeps those older than a day.
        """

        if self.home is None or self.runtime_config.keep_home:
            return
        if self.process.proc.poll() is None:
            # The runtime is still alive; deleting its home under it would be a
            # read/write against a vanishing directory.
            return
        _remove_runtime_home(self.home)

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
                self._redact(_redact_exception(exc, self._redactions)),
            )
            self._finish(
                RuntimeOutcome(
                    finish_reason=FinishReason.ERROR,
                    error_code="PROVIDER_UNAVAILABLE",
                    error_message=_redact_exception(exc, self._redactions),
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
        self._cleanup_preparation()
        self._cleanup_home()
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
