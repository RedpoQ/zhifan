"""Per-run MCP stdio server for the Learning Profile's domain tools.

Why hand-written instead of the official ``mcp`` package: the product must not
grow a dependency for this newline-delimited JSON-RPC subset. The server
runs as a per-run subprocess and delegates every call to ``ActionDispatcher``.

The subset implemented here is exactly what DSH's MCP client needs:

    initialize            → protocol version, capabilities, server info
    notifications/initialized → no response
    tools/list            → available tools only, with JSON Schemas
    tools/call            → runs one handler, returns text content
    notifications/cancelled → abandons one in-flight call
    ping                  → {} (cheap liveness check)

Rules from the Desktop V1 contracts and the DSH trial:

* **stdout carries protocol frames only.** Diagnostics go to ``stderr``; a single
  stray ``print`` would corrupt the stream, so nothing here writes to stdout
  except complete JSON-RPC frames.
* The frozen run policy controls tool discovery and every invocation.
* **The declared ``input_schema`` is enforced** (#479) before a call reaches the
  dispatcher: a value outside the schema is refused as ``invalid_arguments`` with
  the field at fault, so it can neither reach a domain rule, nor be absorbed by
  the policy's material-scope comparison, nor be clamped silently downstream.
* ActionDispatcher owns scoped reads, artifact commits and live note proposals.
  Note proposals use the same confirmation path as Native.
* **A cancelled call has no result.** The response for a cancelled request is not
  written at all (the client has abandoned it), and shutdown on EOF does not wait
  for in-flight work to finish producing a half-written answer.

Transport shape: one JSON-RPC 2.0 message per line, UTF-8, ``\\n`` terminated.
This is what MCP's stdio transport defines and what DSH's ``dsh-mcp-client``
speaks; the tool names it exposes are ``mcp__zhifan__<tool>`` where ``<tool>`` is
this server's underscore form (``document.list`` → ``document_list``).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.learning_profile import (
    MCP_SERVER_NAME,
    McpRunConfig,
)
from app.services.agent.policy_snapshot import (
    GRANT_FREE_WRITE_TOOL,
    ToolPolicySnapshot,
    is_dsh_write_tool,
)
from app.services.agent.run_credential_delivery import write_private_text
from app.services.agent.run_service import AgentError, RunService
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolResourceNotFound,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
    domain_refusal_detail,
    validate_tool_arguments,
)
from app.services.agent_store_sqlite import build_store

SERVER_NAME = MCP_SERVER_NAME
MCP_CONFIG_ENV = "ZHIFAN_MCP_CONFIG"
SERVER_VERSION = "0.1.0"
LOG_PREFIX = "zhifan-mcp"

# Versions this server is willing to speak. The client's requested version is
# echoed when it is in this set; otherwise the newest supported one is returned
# so the client can decide whether to continue.
SUPPORTED_PROTOCOL_VERSIONS = (
    "2026-07-28",
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class WriteSlotBusy(AgentError):
    """Another write call of this run still owns the write slot.

    The server runs one write at a time per run so two proposals cannot interleave
    their confirmations. That slot can be held for as long as a confirmation may
    wait, so a second write call has to give up with a name instead of queuing
    behind a wait it cannot observe (``#149`` R-03): the model gets a retryable
    failure, not a tool call that never returns.
    """

    code = "TOOL_BUSY"


def exposed_name(spec_name: str) -> str:
    """Tool name as seen by the MCP client (dots are not portable in names)."""

    return spec_name.replace(".", "_")


@dataclass(slots=True)
class _Call:
    request_id: Any
    cancelled: threading.Event = field(default_factory=threading.Event)


class McpStdioServer:
    """Serves the tool catalog on a pair of text streams."""

    def __init__(
        self,
        *,
        dispatcher: ActionDispatcher,
        run_id: str,
        policy: ToolPolicySnapshot,
        ready_path: Path | None = None,
        catalog: ToolCatalog | None = None,
        stdin: IO[str] | None = None,
        stdout: IO[str] | None = None,
        log: IO[str] | None = None,
        server_name: str = SERVER_NAME,
        server_version: str = SERVER_VERSION,
        instructions: str | None = None,
        write_wait_seconds: float | None = None,
    ) -> None:
        self._dispatcher = dispatcher
        self._run_id = run_id
        self._policy = policy
        self._ready_path = ready_path
        self._catalog = catalog or build_default_catalog()
        self._stdin = stdin if stdin is not None else sys.stdin
        self._stdout = stdout if stdout is not None else sys.stdout
        self._log = log if log is not None else sys.stderr
        self._server_name = server_name
        self._server_version = server_version
        self._instructions = instructions
        self._write_lock = threading.Lock()
        self._action_lock = threading.Lock()
        # How long a write call may queue behind the one holding the slot. It is
        # the dispatcher's confirmation window, not a second number: the call in
        # front is waiting for a decision that long, so this one must be willing
        # to outlast it or it fails for no reason of its own.
        self._write_wait_seconds = (
            dispatcher.confirmation_window_seconds
            if write_wait_seconds is None
            else write_wait_seconds
        )
        self._state_lock = threading.Lock()
        self._calls: dict[Any, _Call] = {}
        self._workers: list[threading.Thread] = []
        self._closing = threading.Event()
        self.by_name: dict[str, ToolSpec] = {}
        for spec in self._catalog.all():
            name = exposed_name(spec.name)
            existing = self.by_name.get(name)
            if existing is not None:
                raise ValueError(
                    f"tool name collision after MCP normalisation: "
                    f"{existing.name!r} and {spec.name!r} both become {name!r}"
                )
            self.by_name[name] = spec

    # -- public ----------------------------------------------------------
    @property
    def catalog(self) -> ToolCatalog:
        return self._catalog

    def serve(self) -> int:
        """Read frames until EOF; return the process exit code."""

        self._note("serving on stdio")
        while True:
            line = self._stdin.readline()
            if not line:
                # EOF: the client is gone. Do not wait for in-flight calls; a
                # half-produced answer must never reach a closed pipe.
                self._closing.set()
                self._note("stdin closed; exiting")
                return 0
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                self._write(
                    _error_frame(None, JSONRPC_PARSE_ERROR, "invalid JSON in request line")
                )
                continue
            if not isinstance(message, dict):
                self._write(
                    _error_frame(None, JSONRPC_INVALID_REQUEST, "request must be an object")
                )
                continue
            self._dispatch(message)

    def close(self) -> None:
        """Stop accepting work and let in-flight threads finish (bounded)."""

        self._closing.set()
        for worker in list(self._workers):
            worker.join(timeout=1.0)

    # -- dispatch --------------------------------------------------------
    def _dispatch(self, message: Mapping[str, Any]) -> None:
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params")
        if not isinstance(method, str):
            self._write(
                _error_frame(
                    request_id, JSONRPC_INVALID_REQUEST, "request is missing a method"
                )
            )
            return
        is_notification = "id" not in message
        if is_notification:
            self._handle_notification(method, params)
            return
        self._handle_request(request_id, method, params if isinstance(params, dict) else {})

    def _handle_notification(self, method: str, params: Any) -> None:
        if method == "notifications/initialized":
            self._note("client initialized")
            return
        if method == "notifications/cancelled":
            payload = params if isinstance(params, dict) else {}
            request_id = payload.get("requestId", payload.get("id"))
            self._cancel(request_id, str(payload.get("reason") or "cancelled"))
            return
        # Unknown notifications are ignored by design (MCP allows a peer to send
        # notifications a server does not understand).
        self._note(f"ignoring unknown notification {method!r}")

    def _handle_request(self, request_id: Any, method: str, params: Mapping[str, Any]) -> None:
        if method == "initialize":
            self._write(_result_frame(request_id, self._initialize_result(params)))
            return
        if method == "tools/list":
            self._write(_result_frame(request_id, {"tools": self._tool_list()}))
            return
        if method == "tools/call":
            self._start_call(request_id, params)
            return
        if method == "ping":
            self._write(_result_frame(request_id, {}))
            return
        self._write(
            _error_frame(request_id, JSONRPC_METHOD_NOT_FOUND, f"unsupported method {method!r}")
        )

    # -- MCP methods -----------------------------------------------------
    def _initialize_result(self, params: Mapping[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = (
            requested
            if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        result: dict[str, Any] = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self._server_name, "version": self._server_version},
        }
        if self._instructions:
            result["instructions"] = self._instructions
        return result

    def _tool_list(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for spec in self._catalog.all():
            if (
                spec.name not in self._policy.allowed_tools
                or not spec.available
                or not (
                    (spec.risk is ToolRisk.READ and not spec.requires_grant)
                    or is_dsh_write_tool(spec)
                )
            ):
                continue
            tools.append(
                {
                    "name": exposed_name(spec.name),
                    "description": spec.description,
                    "inputSchema": dict(spec.input_schema),
                }
            )
        if self._ready_path is not None:
            write_private_text(self._ready_path, json.dumps({
                "serverName": self._server_name,
                "runId": self._run_id,
                "tools": sorted(tool["name"] for tool in tools),
            }, ensure_ascii=False, indent=2) + "\n")
        return tools

    def _start_call(self, request_id: Any, params: Mapping[str, Any]) -> None:
        call = _Call(request_id=request_id)
        with self._state_lock:
            self._calls[request_id] = call
        worker = threading.Thread(
            target=self._run_call,
            args=(call, params),
            name=f"zhifan-mcp-call-{request_id}",
            daemon=True,
        )
        with self._state_lock:
            self._workers.append(worker)
        worker.start()

    def _run_call(self, call: _Call, params: Mapping[str, Any]) -> None:
        try:
            name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(name, str) or not name:
                self._respond(
                    call,
                    _error_frame(
                        call.request_id, JSONRPC_INVALID_PARAMS, "tools/call requires a name"
                    ),
                )
                return
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                self._respond(
                    call,
                    _error_frame(
                        call.request_id,
                        JSONRPC_INVALID_PARAMS,
                        "tools/call arguments must be an object",
                    ),
                )
                return
            spec = self.by_name.get(name)
            if spec is None:
                self._respond(
                    call,
                    _error_frame(
                        call.request_id,
                        JSONRPC_INVALID_PARAMS,
                        f"unknown tool {name!r}",
                    ),
                )
                return
            if call.cancelled.is_set():
                self._note(f"call {call.request_id} cancelled before start")
                return
            try:
                result = self._execute(call, spec, arguments)
            except ToolNotAllowed as exc:
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(str(exc), data=dict(exc.detail or {})),
                    ),
                )
                return
            except ToolResourceNotFound as exc:
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(str(exc), data=dict(exc.detail or {})),
                    ),
                )
                return
            except AgentError as exc:
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(str(exc), data={"code": exc.code, **dict(exc.detail or {})}),
                    ),
                )
                return
            except Exception as exc:  # noqa: BLE001 - a tool bug is a failed tool call
                # A domain refusal is not a broken tool (§7.1 rule 5): it keeps a
                # named reason, the domain's own message and a next step, so the
                # model corrects the call instead of giving up on the capability.
                refusal = domain_refusal_detail(exc)
                if refusal is not None:
                    self._note(f"tool {spec.name} refused: {type(exc).__name__}: {exc}")
                    self._respond(
                        call,
                        _result_frame(
                            call.request_id,
                            _error_result(str(exc), data=refusal),
                        ),
                    )
                    return
                # Unknown: reported as a failed tool, and the stack is kept in the
                # log — this one is a bug, not an argument the model can fix.
                self._note(
                    f"tool {spec.name} raised {type(exc).__name__}: {exc}\n"
                    + traceback.format_exc()
                )
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(
                            f"{spec.name} failed internally ({type(exc).__name__})",
                            data={"reason": "internal_error"},
                        ),
                    ),
                )
                return
            if call.cancelled.is_set():
                # The client abandoned this request; keep the read result out of
                # the stream entirely rather than answering a dead request.
                self._note(f"call {call.request_id} cancelled; dropping result")
                return
            if result is None:
                return
            payload = (
                _error_result("The learner rejected the proposal.", data=result.payload)
                if result.payload.get("status") == "rejected" else _success_result(spec, result)
            )
            self._respond(call, _result_frame(call.request_id, payload))
        finally:
            current = threading.current_thread()
            with self._state_lock:
                self._calls.pop(call.request_id, None)
                self._workers = [worker for worker in self._workers if worker is not current]

    def _execute(self, call: _Call, spec: ToolSpec, arguments: Mapping[str, object]) -> ToolResult | None:
        # The declared schema is the gate (#479): this is the one entry every
        # model call comes through, and a refusal here reaches the model as
        # ``invalid_arguments`` with the field at fault, before any policy scope
        # comparison, before a handler runs and before a grant is spent.
        validate_tool_arguments(spec, arguments)
        if not is_dsh_write_tool(spec):
            return self._dispatcher.execute_read(
                run_id=self._run_id, tool_name=spec.name, arguments=arguments, policy=self._policy,
            )

        def stopped() -> bool:
            return call.cancelled.is_set() or self._closing.is_set()

        if not self._action_lock.acquire(timeout=self._write_wait_seconds):
            # A named, bounded failure instead of an unbounded queue (#149 R-03).
            raise WriteSlotBusy(
                "另一个写操作还在等确认，这次调用没有执行。等它结束后再重试。",
                detail={"reason": "write_busy", "waitedSeconds": self._write_wait_seconds},
            )
        try:
            if stopped():
                return None
            call_id = str(call.request_id)
            key = f"{self._run_id}:mcp:{call_id}"
            if spec.name == GRANT_FREE_WRITE_TOOL:
                return self._dispatcher.execute_artifact(
                    run_id=self._run_id, call_id=call_id, idempotency_key=key,
                    arguments=arguments, policy=self._policy,
                )
            return self._dispatcher.execute_live_proposal(
                run_id=self._run_id, tool_name=spec.name, call_id=call_id, idempotency_key=key,
                arguments=arguments, policy=self._policy, should_stop=stopped,
            )
        finally:
            self._action_lock.release()

    def _cancel(self, request_id: Any, reason: str) -> bool:
        with self._state_lock:
            call = self._calls.get(request_id)
        if call is None:
            self._note(f"cancel for unknown request {request_id!r} ({reason})")
            return False
        call.cancelled.set()
        self._note(f"cancel requested for {request_id!r} ({reason})")
        return True

    # -- output ----------------------------------------------------------
    def _respond(self, call: _Call, frame: dict[str, Any]) -> None:
        if call.cancelled.is_set() or self._closing.is_set():
            return
        self._write(frame)

    def _write(self, frame: dict[str, Any]) -> None:
        data = json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                self._stdout.write(data)
                self._stdout.flush()
            except (BrokenPipeError, ValueError):
                self._closing.set()

    def _note(self, message: str) -> None:
        """Diagnostics go to stderr only; stdout is the protocol stream."""

        try:
            self._log.write(f"{LOG_PREFIX}: {message}\n")
            self._log.flush()
        except (BrokenPipeError, ValueError):
            pass


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------


def _result_frame(request_id: Any, result: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": dict(result)}


def _error_frame(
    request_id: Any, code: int, message: str, *, data: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = dict(data)
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _error_result(text: str, *, data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A tool-level failure: visible to the model as a failed call, not a save."""

    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    result: dict[str, Any] = {"content": content, "isError": True}
    if data:
        result["structuredContent"] = {"error": dict(data)}
    return result


def _success_result(spec: ToolSpec, result: Any) -> dict[str, Any]:
    payload = {
        "tool": spec.name,
        "payload": dict(result.payload),
        "resourceIds": list(result.resource_ids),
        "revisions": dict(result.revisions),
        "observedAt": _now(),
    }
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": False,
    }


def main(argv: list[str] | None = None) -> int:
    """Serve one run's policy-approved tools over stdio."""

    _ = argv
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    raw = os.environ.get(MCP_CONFIG_ENV, "").strip()
    if not raw:
        print(f"mcp_stdio: {MCP_CONFIG_ENV} is required", file=sys.stderr)
        return 2
    try:
        config = McpRunConfig.from_text(Path(raw).read_text(encoding="utf-8"))
        if not config.db_path.is_file():
            raise ValueError("database not found")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"mcp_stdio: invalid run config ({type(exc).__name__})", file=sys.stderr)
        return 2

    store = build_store(config.db_path)
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    dispatcher = ActionDispatcher(
        store=store,
        runs=runs,
        authorizations=AuthorizationService(store),
        catalog=catalog,
        context=ToolContext(db_path=config.db_path),
    )
    server = McpStdioServer(
        dispatcher=dispatcher,
        run_id=config.run_id,
        policy=config.policy,
        ready_path=config.ready_path,
        catalog=catalog,
    )
    try:
        return server.serve()
    finally:
        server.close()


if __name__ == "__main__":  # pragma: no cover - process entry
    raise SystemExit(main(sys.argv[1:]))


__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "McpStdioServer",
    "exposed_name",
    "main",
]
