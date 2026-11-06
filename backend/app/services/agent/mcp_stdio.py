"""Minimal MCP stdio server that exposes the read-only tool catalog.

Why hand-written instead of the official ``mcp`` package: the product must not
grow a dependency (15 transitive packages) for four methods over newline-delimited
JSON-RPC, and this server must stay inside the same process boundary that owns
the tool modules (``app.services.agent.tools``). The subset implemented here is
exactly what an MCP client needs to list and call tools:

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
* **A unavailable tool never fakes success.** A tool that is declared but not
  implemented answers with ``isError: true`` and the missing dependency, so the
  model sees a failed call instead of a fabricated save.
* **A write tool is never reachable here.** This transport has no run, no
  proposal, no confirmation and no idempotency key, so a write over stdio would
  bypass ``ActionDispatcher``'s order (run active → tool available → idempotency
  → authorization → revision → execute). Write tools are therefore not listed,
  and a direct call by name is refused before any handler runs. The rule reads
  ``ToolSpec.risk`` / ``ToolSpec.requires_grant``, so the next wired write tool
  is covered without touching this file.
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
import sys
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Mapping

from app.services.agent.run_service import AgentError
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolResourceNotFound,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)

SERVER_NAME = "zhifan"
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


def exposed_name(spec_name: str) -> str:
    """Tool name as seen by the MCP client (dots are not portable in names)."""

    return spec_name.replace(".", "_")


def is_write_tool(spec: ToolSpec) -> bool:
    """Whether running this tool writes, and therefore needs a dispatcher path.

    The classification comes from the registry (``risk`` / ``requires_grant``),
    never from a name list, so a newly wired write tool is refused here without
    any change to this module.
    """

    return spec.risk is ToolRisk.WRITE or spec.requires_grant


@dataclass(slots=True)
class _Call:
    request_id: Any
    cancelled: threading.Event = field(default_factory=threading.Event)


class McpStdioServer:
    """Serves the tool catalog on a pair of text streams."""

    def __init__(
        self,
        *,
        context: ToolContext,
        catalog: ToolCatalog | None = None,
        stdin: IO[str] | None = None,
        stdout: IO[str] | None = None,
        log: IO[str] | None = None,
        server_name: str = SERVER_NAME,
        server_version: str = SERVER_VERSION,
        instructions: str | None = None,
    ) -> None:
        self._context = context
        self._catalog = catalog or build_default_catalog()
        self._stdin = stdin if stdin is not None else sys.stdin
        self._stdout = stdout if stdout is not None else sys.stdout
        self._log = log if log is not None else sys.stderr
        self._server_name = server_name
        self._server_version = server_version
        self._instructions = instructions
        self._write_lock = threading.Lock()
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
            if not spec.available:
                # Unavailable tools are not advertised: the model must not plan
                # around a capability this build cannot perform. A direct call
                # still answers with the explicit reason (see _run_tool).
                continue
            if is_write_tool(spec):
                # Not advertised: a write is only reachable through the action
                # dispatcher, and this session has no run to dispatch in.
                continue
            tools.append(
                {
                    "name": exposed_name(spec.name),
                    "description": spec.description,
                    "inputSchema": dict(spec.input_schema),
                }
            )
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
                        data={"knownTools": sorted(self.by_name)},
                    ),
                )
                return
            if is_write_tool(spec):
                # Refused *before* the handler: a rejected call must not create
                # an artifact, an action row, or an event. The frozen tool code
                # is reused; no new error code is invented here.
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(
                            f"{spec.name} is a write tool: writes are executed only "
                            "through the action dispatcher (propose → confirm), "
                            "not over MCP stdio",
                            data={
                                "reason": "tool_not_allowed",
                                "tool": spec.name,
                                "code": ToolNotAllowed.code,
                            },
                        ),
                    ),
                )
                return
            if call.cancelled.is_set():
                self._note(f"call {call.request_id} cancelled before start")
                return
            if not spec.available or spec.handler is None:
                # Declared but not implemented: fail with the dependency instead
                # of pretending the write happened.
                self._respond(
                    call,
                    _result_frame(
                        call.request_id,
                        _error_result(
                            f"{spec.name} is not available: "
                            f"{(spec.unavailable_reason or 'dependency not ready')}"
                            f" (depends on {spec.depends_on or 'an unimplemented slice'})",
                            data={
                                "reason": "dependency_not_ready",
                                "tool": spec.name,
                                "dependsOn": spec.depends_on,
                            },
                        ),
                    ),
                )
                return
            try:
                result = spec.handler(self._context, arguments)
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
                self._note(f"tool {spec.name} raised {type(exc).__name__}: {exc}")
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
            self._respond(
                call,
                _result_frame(call.request_id, _success_result(spec, result)),
            )
        finally:
            current = threading.current_thread()
            with self._state_lock:
                self._calls.pop(call.request_id, None)
                self._workers = [worker for worker in self._workers if worker is not current]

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
    """Entry point used as a stdio MCP server (``python -m app.services.agent.mcp_stdio``)."""

    from app.storage import database

    _ = argv
    db_path = Path(database.get_default_database_path())
    server = McpStdioServer(context=ToolContext(db_path=db_path))
    try:
        return server.serve()
    finally:
        server.close()


if __name__ == "__main__":  # pragma: no cover - process entry
    raise SystemExit(main(sys.argv[1:]))


__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "McpStdioServer",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "exposed_name",
    "is_write_tool",
    "main",
]
