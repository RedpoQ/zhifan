"""MCP stdio server: framing, tool listing, failures, cancellation, EOF.

The server runs in-process on injected streams. A blocking fake stdin keeps the
session open like a real client, so a response is asserted after it is actually
written (not after an artificial sleep).
"""

from __future__ import annotations

import io
import json
import queue
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.services.agent.mcp_stdio import (
    DEFAULT_PROTOCOL_VERSION,
    JSONRPC_INVALID_PARAMS,
    JSONRPC_METHOD_NOT_FOUND,
    JSONRPC_PARSE_ERROR,
    McpStdioServer,
    exposed_name,
)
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
        # W2 wired the first write tool, so it is advertised here too.
        "artifact_create",
    }
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]
        assert "." not in tool["name"]
    # Declared-but-unimplemented write tools are not advertised.
    assert "note_create" not in names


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


def test_write_tool_returns_unavailable_instead_of_faking_success() -> None:
    with McpHarness() as mcp:
        mcp.initialize()
        frame = mcp.call(
            5, "tools/call", {"name": "note_create", "arguments": {"title": "t", "body": "b"}}
        )

    result = frame["result"]
    assert result["isError"] is True
    assert "not available" in result["content"][0]["text"]
    assert "W4" in result["content"][0]["text"] or "has not landed" in result["content"][0]["text"]
    assert result["structuredContent"]["error"]["reason"] == "dependency_not_ready"
    # Nothing claims a saved note.
    assert "resourceIds" not in result["structuredContent"]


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
