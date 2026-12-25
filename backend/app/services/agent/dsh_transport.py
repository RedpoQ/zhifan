"""One DSH subprocess: framing, request correlation and termination.

Every piece of concurrency here - the request table, the two reader threads, the
termination path and the close path - is part of the same contract: what happens
to an in-flight request when the process dies, and what happens to the process
when a caller stops waiting. Splitting those across owners would spread one
protocol over several files, so this module owns the whole of it.

The adapter above it (``dsh_runtime``) decides *what* to say; this module only
carries the bytes and reports how the child behaved.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import signal
import subprocess
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services.agent.child_env import child_environment
from app.services.agent.dsh_redaction import redact_text

logger = logging.getLogger(__name__)

MAX_STDERR_LINES = 200

#: Sentinel a reader/terminator puts on the notification queue when the child
#: can no longer produce anything. Identity compared, so it travels by import.
EOF = object()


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
# Process + JSON-RPC transport
# ---------------------------------------------------------------------------


class RuntimeProcess:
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
        # The spawn boundary is where the child environment is finally fixed, so
        # the inherited platform variables are added here for every launch path
        # (``env`` carries only the run-owned half). One owner decides the list;
        # see ``child_env`` for why POSIX needs ``PATH`` and ``LD_LIBRARY_PATH``.
        child_env = child_environment(env)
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
        if item is EOF:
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
            waiter.put(EOF)
        self._notifications.put(EOF)
__all__ = [
    "EOF",
    "DshError",
    "DshRpcError",
    "DshTimeout",
    "DshTransportClosed",
    "RuntimeProcess",
]
