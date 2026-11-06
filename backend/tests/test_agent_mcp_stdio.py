"""MCP stdio server: framing, tool listing, failures, cancellation, EOF.

The server runs in-process on injected streams. A blocking fake stdin keeps the
session open like a real client, so a response is asserted after it is actually
written (not after an artificial sleep).
"""

from __future__ import annotations

import io
import json
import queue
import sqlite3
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.services.agent.action_dispatcher import (
    ActionDispatcher,
    WriteCommand,
    fingerprint_of,
)
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.mcp_stdio import (
    DEFAULT_PROTOCOL_VERSION,
    JSONRPC_INVALID_PARAMS,
    JSONRPC_METHOD_NOT_FOUND,
    JSONRPC_PARSE_ERROR,
    McpStdioServer,
    exposed_name,
    is_write_tool,
)
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_service import RunService
from app.services.agent.tool_catalog import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)
from app.storage import database
from app.storage.repositories import insert_chunks, insert_chunks_fts, insert_document
from tests.agent_support import CounterIds, MutableClock, default_profile


# ---------------------------------------------------------------------------
# Harness: a stdin the server can block on, and a captured stdout
# ---------------------------------------------------------------------------


class BlockingStdin:
    def __init__(self) -> None:
        self._queue: queue.Queue[str] = queue.Queue()
        self.written: list[str] = []

    def push(self, text: str) -> None:
        self.written.append(text)
        self._queue.put(text)

    def close(self) -> None:
        self._queue.put("")

    def readline(self) -> str:  # noqa: D401 - stream protocol
        return self._queue.get()


class McpHarness:
    def __init__(self, *, catalog: ToolCatalog | None = None, db_path: Path | str = "unused.sqlite3") -> None:
        self.stdin = BlockingStdin()
        self.stdout = io.StringIO()
        self.log = io.StringIO()
        self.server = McpStdioServer(
            context=ToolContext(db_path=db_path),
            catalog=catalog or build_default_catalog(),
            stdin=self.stdin,  # type: ignore[arg-type]
            stdout=self.stdout,
            log=self.log,
        )
        self.exit_code: int | None = None
        self._thread = threading.Thread(target=self._run, name="mcp-server", daemon=True)

    def _run(self) -> None:
        self.exit_code = self.server.serve()

    def __enter__(self) -> "McpHarness":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def stop(self) -> None:
        self.stdin.close()
        self._thread.join(timeout=5.0)

    # -- client side -----------------------------------------------------
    def send(self, message: dict[str, Any]) -> None:
        self.stdin.push(json.dumps(message, ensure_ascii=False) + "\n")

    def send_raw(self, text: str) -> None:
        self.stdin.push(text + "\n")

    def frames(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.stdout.getvalue().splitlines() if line.strip()]

    def wait_frame(self, request_id: Any, timeout: float = 5.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self.frames():
                if frame.get("id") == request_id:
                    return frame
            time.sleep(0.01)
        raise AssertionError(
            f"no response for {request_id!r}; frames={self.frames()} log={self.log.getvalue()}"
        )

    def call(self, request_id: Any, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        return self.wait_frame(request_id)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def initialize(self) -> dict[str, Any]:
        frame = self.call(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.notify("notifications/initialized")
        return frame


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _seed(db_path: Path) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_document(
            connection,
            id="doc-1",
            title="二分查找",
            file_name="binary-search.md",
            file_path=str(db_path.parent / "binary-search.md"),
            page_count=2,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": "chunk-1",
                "document_id": "doc-1",
                "page_start": 1,
                "page_end": 1,
                "section": "二分查找",
                "content": "binary search halves the interval",
                "token_count": 8,
                "created_at": timestamp,
            }
        ]
        insert_chunks(connection, chunks)
        insert_chunks_fts(connection, chunks)
    return db_path


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return _seed(tmp_path / "index" / "zhifan.sqlite3")


# ---------------------------------------------------------------------------
# Handshake and tool listing
# ---------------------------------------------------------------------------


def test_initialize_returns_version_capabilities_and_server_info() -> None:
    with McpHarness() as mcp:
        frame = mcp.initialize()

    result = frame["result"]
    assert frame["jsonrpc"] == "2.0"
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "zhifan"
    assert result["serverInfo"]["version"]


def test_initialize_falls_back_to_a_supported_version() -> None:
    with McpHarness() as mcp:
        frame = mcp.call(1, "initialize", {"protocolVersion": "1999-01-01"})
    assert frame["result"]["protocolVersion"] == DEFAULT_PROTOCOL_VERSION


def test_initialized_notification_produces_no_frame() -> None:
    with McpHarness() as mcp:
        mcp.notify("notifications/initialized")
        mcp.call(9, "ping")
    assert [frame.get("id") for frame in mcp.frames()] == [9]


def test_tools_list_exposes_only_available_tools() -> None:
    with McpHarness() as mcp:
        mcp.initialize()
        frame = mcp.call(2, "tools/list")

    tools = frame["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert names == {
        "document_list",
        "document_read_unit",
        "document_chunk_sources",
        "document_search",
        "review_queue",
        "review_task",
    }
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]
        assert "." not in tool["name"]
    # Declared-but-unimplemented write tools are not advertised either.
    assert "note_create" not in names


def test_tools_list_never_advertises_a_write_tool() -> None:
    """The rule is the registry's, not a hand-maintained name list."""

    catalog = build_default_catalog()
    write_specs = {spec.name for spec in catalog.all() if is_write_tool(spec)}
    readable_specs = {
        spec.name for spec in catalog.all() if spec.available and not is_write_tool(spec)
    }
    # Guard against a vacuous pass: the default catalog must still have both.
    assert "artifact.create" in write_specs
    assert readable_specs

    with McpHarness(catalog=catalog) as mcp:
        mcp.initialize()
        frame = mcp.call(2, "tools/list")

    advertised = {tool["name"] for tool in frame["result"]["tools"]}
    assert advertised.isdisjoint({exposed_name(name) for name in write_specs})
    assert advertised == {exposed_name(name) for name in readable_specs}
    assert "artifact_create" not in advertised


def test_exposed_name_is_stable() -> None:
    assert exposed_name("document.list") == "document_list"
    assert exposed_name("note.create") == "note_create"


# ---------------------------------------------------------------------------
# Tool calls
# ---------------------------------------------------------------------------


def test_tools_call_reads_real_data(db_path: Path) -> None:
    with McpHarness(db_path=db_path) as mcp:
        mcp.initialize()
        frame = mcp.call(3, "tools/call", {"name": "document_list", "arguments": {}})

    result = frame["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert payload["tool"] == "document.list"
    assert payload["payload"]["total"] == 1
    assert payload["payload"]["documents"][0]["documentId"] == "doc-1"
    assert payload["resourceIds"] == []
    assert result["structuredContent"]["observedAt"]


def test_tools_call_search_uses_the_local_index(db_path: Path) -> None:
    with McpHarness(db_path=db_path) as mcp:
        mcp.initialize()
        frame = mcp.call(4, "tools/call", {"name": "document_search", "arguments": {"query": "binary"}})

    payload = json.loads(frame["result"]["content"][0]["text"])
    assert payload["payload"]["total"] >= 1


def test_unavailable_tool_returns_its_reason_instead_of_faking_success() -> None:
    """An unimplemented *read* tool still answers with the missing dependency."""

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.pending",
            group=ToolGroup.QUERY,
            risk=ToolRisk.READ,
            description="declared but not implemented",
            input_schema={"type": "object", "additionalProperties": True},
            handler=None,
            depends_on="W9-99",
            unavailable_reason="the agent read path is not wired yet (slice W9-99)",
        )
    )

    with McpHarness(catalog=catalog) as mcp:
        mcp.initialize()
        frame = mcp.call(5, "tools/call", {"name": "test_pending", "arguments": {}})

    result = frame["result"]
    assert result["isError"] is True
    assert "not available" in result["content"][0]["text"]
    assert "W9-99" in result["content"][0]["text"]
    assert result["structuredContent"]["error"]["reason"] == "dependency_not_ready"
    # Nothing claims a saved note.
    assert "resourceIds" not in result["structuredContent"]


# ---------------------------------------------------------------------------
# Write tools: refused by name, before anything is written
# ---------------------------------------------------------------------------


def _write_counts(db_path: Path) -> dict[str, int]:
    """Rows a write would create (artifact, action) plus anything announced."""

    with sqlite3.connect(db_path) as connection:
        return {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("artifacts", "agent_actions", "run_events")
        }


def test_tools_call_rejects_artifact_create_without_writing(db_path: Path) -> None:
    """The MCP stdio path has no run, so it must not perform a write at all."""

    before = _write_counts(db_path)
    with McpHarness(db_path=db_path) as mcp:
        mcp.initialize()
        frame = mcp.call(
            6,
            "tools/call",
            {
                "name": "artifact_create",
                # Arguments a successful write would accept, so this test fails
                # loudly if the refusal ever stops happening before the handler.
                "arguments": {
                    "title": "教我二分查找",
                    "blocks": [
                        {"id": "intro", "component": "markdown", "props": {"text": "正文"}}
                    ],
                },
            },
        )

    result = frame["result"]
    assert result["isError"] is True
    assert "artifact.create" in result["content"][0]["text"]
    assert "not over MCP stdio" in result["content"][0]["text"]
    error = result["structuredContent"]["error"]
    # The frozen code is reused; no MCP-specific error code is invented.
    assert error["code"] == "MODEL_CAPABILITY_UNSUPPORTED"
    assert error["reason"] == "tool_not_allowed"
    assert error["tool"] == "artifact.create"
    # No artifact row, no action row, no announced event.
    assert _write_counts(db_path) == before


def test_write_tool_is_refused_before_its_handler_runs(db_path: Path) -> None:
    """A write tool the client calls by name never reaches its handler."""

    calls: list[dict[str, Any]] = []
    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.write",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=lambda context, arguments: (
                calls.append(dict(arguments)) or ToolResult(resource_ids=("note-1",))
            ),
            requires_grant=True,
        )
    )
    before = _write_counts(db_path)

    with McpHarness(catalog=catalog, db_path=db_path) as mcp:
        mcp.initialize()
        frame = mcp.call(
            7, "tools/call", {"name": "test_write", "arguments": {"title": "t", "body": "b"}}
        )

    assert frame["result"]["isError"] is True
    assert calls == []
    assert _write_counts(db_path) == before


def test_a_propose_only_tool_without_a_grant_stays_callable(db_path: Path) -> None:
    """The guard keys on ``risk``/``requires_grant``, not on the group name."""

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.propose",
            group=ToolGroup.GOAL,
            risk=ToolRisk.PROPOSE,
            description="proposes, writes nothing",
            input_schema={"type": "object", "additionalProperties": True},
            handler=lambda context, arguments: ToolResult(payload={"proposed": True}),
            requires_grant=False,
        )
    )

    with McpHarness(catalog=catalog, db_path=db_path) as mcp:
        mcp.initialize()
        frame = mcp.call(8, "tools/call", {"name": "test_propose", "arguments": {}})

    assert frame["result"]["isError"] is False
    assert json.loads(frame["result"]["content"][0]["text"])["payload"] == {"proposed": True}


def test_unknown_tool_and_bad_arguments_are_protocol_errors() -> None:
    with McpHarness() as mcp:
        mcp.initialize()
        unknown = mcp.call(6, "tools/call", {"name": "shell_exec", "arguments": {}})
        missing_name = mcp.call(7, "tools/call", {"arguments": {}})
        bad_arguments = mcp.call(8, "tools/call", {"name": "document_list", "arguments": "nope"})

    assert unknown["error"]["code"] == JSONRPC_INVALID_PARAMS
    assert "unknown tool" in unknown["error"]["message"]
    assert missing_name["error"]["code"] == JSONRPC_INVALID_PARAMS
    assert bad_arguments["error"]["code"] == JSONRPC_INVALID_PARAMS


def test_tool_argument_validation_returns_a_failed_call_not_a_success() -> None:
    with McpHarness() as mcp:
        mcp.initialize()
        frame = mcp.call(10, "tools/call", {"name": "document_read_unit", "arguments": {"documentId": "doc-1"}})

    assert frame["result"]["isError"] is True
    assert frame["result"]["structuredContent"]["error"]["reason"] == "invalid_arguments"


def test_unknown_method_is_a_method_not_found_error() -> None:
    with McpHarness() as mcp:
        frame = mcp.call(11, "resources/list")
    assert frame["error"]["code"] == JSONRPC_METHOD_NOT_FOUND


def test_malformed_json_line_is_reported_as_a_parse_error() -> None:
    with McpHarness() as mcp:
        mcp.send_raw("{not json")
        mcp.call(12, "ping")
    frames = mcp.frames()
    assert frames[0]["error"]["code"] == JSONRPC_PARSE_ERROR
    assert frames[0]["id"] is None
    assert frames[1]["id"] == 12


# ---------------------------------------------------------------------------
# stdout purity and cancellation
# ---------------------------------------------------------------------------


def test_stdout_carries_only_protocol_frames(db_path: Path) -> None:
    with McpHarness(db_path=db_path) as mcp:
        mcp.initialize()
        mcp.call(2, "tools/list")
        mcp.call(3, "tools/call", {"name": "document_list", "arguments": {}})

    lines = [line for line in mcp.stdout.getvalue().splitlines() if line.strip()]
    assert lines
    for line in lines:
        frame = json.loads(line)  # every line is a complete JSON object
        assert frame["jsonrpc"] == "2.0"
        assert "id" in frame
    # Diagnostics went to the log stream, never to stdout.
    assert "serving on stdio" in mcp.log.getvalue()
    assert "serving on stdio" not in mcp.stdout.getvalue()


class _SlowTool:
    """A catalog with one tool that blocks until the test releases it."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()
        catalog = ToolCatalog()

        def handler(context: ToolContext, arguments: dict[str, Any]) -> ToolResult:
            self.started.set()
            self.release.wait(timeout=10)
            self.completed.set()
            return ToolResult(payload={"slow": True})

        catalog.register(
            ToolSpec(
                name="test.slow",
                group=ToolGroup.QUERY,
                risk=ToolRisk.READ,
                description="blocks until the test releases it",
                input_schema={"type": "object", "additionalProperties": False, "properties": {}},
                handler=handler,
            )
        )
        self.catalog = catalog


def test_cancelled_call_gets_no_response_frame() -> None:
    slow = _SlowTool()
    with McpHarness(catalog=slow.catalog) as mcp:
        mcp.initialize()
        mcp.send({"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": "test_slow", "arguments": {}}})
        assert slow.started.wait(timeout=5), "the tool never started"

        mcp.notify("notifications/cancelled", {"requestId": 21, "reason": "user"})
        # Wait until the server has actually marked the call cancelled, so the
        # assertion cannot depend on thread scheduling.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            call = mcp.server._calls.get(21)  # noqa: SLF001 - test observes the cancel flag
            if call is not None and call.cancelled.is_set():
                break
            time.sleep(0.01)
        else:
            raise AssertionError("cancel was never applied")
        slow.release.set()
        assert slow.completed.wait(timeout=5), "the handler never finished"

        # Give the worker a moment; it must drop the result instead of writing it.
        time.sleep(0.2)
        assert [frame for frame in mcp.frames() if frame.get("id") == 21] == []
        # The session is still usable afterwards.
        mcp.call(22, "ping")
        assert [frame.get("id") for frame in mcp.frames()] == [1, 22]


def test_eof_mid_call_exits_without_a_partial_frame() -> None:
    slow = _SlowTool()
    mcp = McpHarness(catalog=slow.catalog)
    with mcp:
        mcp.initialize()
        mcp.send({"jsonrpc": "2.0", "id": 31, "method": "tools/call", "params": {"name": "test_slow", "arguments": {}}})
        assert slow.started.wait(timeout=5)
        mcp.stop()  # EOF while the call is in flight

    assert mcp.exit_code == 0
    lines = [line for line in mcp.stdout.getvalue().splitlines() if line.strip()]
    for line in lines:
        json.loads(line)  # no truncated frame
    assert [frame for frame in mcp.frames() if frame.get("id") == 31] == []
    slow.release.set()


def test_ping_is_answered() -> None:
    with McpHarness() as mcp:
        assert mcp.call(41, "ping")["result"] == {}


def test_colliding_exposed_names_fail_at_construction() -> None:
    """Two catalog names that normalise to one MCP name must not shadow silently."""

    catalog = ToolCatalog()
    for name in ("doc.one", "doc_one"):
        catalog.register(
            ToolSpec(
                name=name,
                group=ToolGroup.QUERY,
                risk=ToolRisk.READ,
                description="collision probe",
                input_schema={"type": "object", "properties": {}},
                handler=lambda context, arguments: ToolResult(),
            )
        )

    with pytest.raises(ValueError) as excinfo:
        McpHarness(catalog=catalog)
    assert "collision" in str(excinfo.value)


def test_mcp_refusal_leaves_dispatcher_authorization_and_idempotency_intact() -> None:
    """Refusing a write over MCP changes nothing about who owns the write path.

    The dispatcher still demands a run, a proposal, a one-shot grant and an
    idempotency key; the MCP refusal only removes a path that never had them.
    """

    calls: list[dict[str, Any]] = []
    catalog = ToolCatalog()

    def handler(context: ToolContext, arguments: dict[str, Any]) -> ToolResult:
        calls.append(dict(arguments))
        return ToolResult(
            payload={"saved": True}, resource_ids=("note-1",), revisions={"note-1": 1}
        )

    catalog.register(
        ToolSpec(
            name="test.write",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=handler,
            requires_grant=True,
        )
    )

    store = MemoryAgentStore()
    clock = MutableClock()
    runs = RunService(store, clock=clock, id_factory=CounterIds("run"))
    authorizations = AuthorizationService(store, clock=clock)
    dispatcher = ActionDispatcher(
        store=store,
        runs=runs,
        authorizations=authorizations,
        catalog=catalog,
        context=ToolContext(db_path="unused.sqlite3"),
        clock=clock,
        id_factory=CounterIds("act"),
    )
    runtime = FakeRuntime(mode="hang")
    record = runs.create_run(
        conversation_id="conv-1",
        user_input="写一个笔记",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    runs.start_run(record.id, adapter=runtime)

    # 1. The MCP stdio path behaves exactly as before: refused, handler never runs.
    with McpHarness(catalog=catalog) as mcp:
        mcp.initialize()
        frame = mcp.call(
            51, "tools/call", {"name": "test_write", "arguments": {"title": "t", "body": "b"}}
        )
    assert frame["result"]["isError"] is True
    assert frame["result"]["structuredContent"]["error"]["reason"] == "tool_not_allowed"
    assert calls == []
    # The refusal left no action behind, so nothing can be replayed as applied.
    assert store.find_action(run_id=record.id, idempotency_key="key-1") is None

    # 2. Authorization is still the dispatcher's, and still mandatory.
    command = WriteCommand(
        command_id="cmd-1", idempotency_key="key-1", payload={"title": "t", "body": "b"}
    )
    with pytest.raises(AuthorizationError) as excinfo:
        dispatcher.dispatch(run_id=record.id, tool_name="test.write", command=command)
    assert excinfo.value.detail == {"reason": "missing"}
    assert calls == []

    # 3. Through the dispatcher the same write still executes, once.
    grant = authorizations.issue(
        run_id=record.id,
        action_category="test.write",
        scope={
            "runId": record.id,
            "tool": "test.write",
            "fingerprint": fingerprint_of("test.write", command),
        },
    )
    result = dispatcher.dispatch(
        run_id=record.id,
        tool_name="test.write",
        command=replace(command, authorization_ref=grant.ref),
    )
    assert calls == [{"title": "t", "body": "b"}]
    assert result.status == "applied"
    assert result.resource_ids == ("note-1",)
