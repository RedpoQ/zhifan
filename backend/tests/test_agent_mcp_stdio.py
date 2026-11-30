"""Per-run MCP stdio: protocol, policy, material scope and cancellation."""

from __future__ import annotations

import io
import json
import queue
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_profile import McpRunConfig
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.mcp_stdio import McpStdioServer, exposed_name
from app.services.agent.policy_snapshot import ToolPolicyReason
from app.services.agent.run_service import RunNotActive, RunService
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)
from tests.agent_support import default_profile


class BlockingStdin:
    def __init__(self) -> None:
        self._queue: queue.Queue[str] = queue.Queue()

    def push(self, text: str) -> None:
        self._queue.put(text)

    def close(self) -> None:
        self._queue.put("")

    def readline(self) -> str:
        return self._queue.get()


class McpHarness:
    def __init__(
        self,
        *,
        catalog: ToolCatalog,
        runtime_kind: str = "fake",
        selected_tools: tuple[str, ...] | None = None,
        material: MaterialContext | None = None,
        authorized_thread_id: str | None = None,
        authorized_thread_revision: int | None = None,
        ready_path: Path | None = None,
    ) -> None:
        self.store = MemoryAgentStore()
        self.catalog = catalog
        self.runs = RunService(self.store, tool_catalog=catalog)
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=AuthorizationService(self.store),
            catalog=catalog,
            context=ToolContext(db_path="unused.sqlite3"),
        )
        record = self.runs.create_run(
            conversation_id="conv-mcp",
            user_input="read",
            runtime_kind=runtime_kind,
            config=default_profile().snapshot(),
            selected_tools=selected_tools or catalog.names(),
            authorized_material=material,
            authorized_thread_id=authorized_thread_id,
            authorized_thread_revision=(
                authorized_thread_revision
                if authorized_thread_revision is not None
                else (1 if authorized_thread_id else None)
            ),
        )
        self.run_id = record.id
        self.runtime = FakeRuntime(mode="hang")
        self.runs.start_run(self.run_id, adapter=self.runtime)
        self.policy = self.runs.tool_policy_for(self.run_id)
        assert self.policy is not None
        self.stdin = BlockingStdin()
        self.stdout = io.StringIO()
        self.log = io.StringIO()
        self.server = McpStdioServer(
            dispatcher=self.dispatcher,
            run_id=self.run_id,
            policy=self.policy,
            ready_path=ready_path,
            catalog=catalog,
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
        self.stdin.close()
        self._thread.join(timeout=5)
        if self.runs.get_run(self.run_id).state in {"queued", "running", "awaiting_confirmation"}:
            self.runs.cancel(self.run_id)

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.push(json.dumps(message, ensure_ascii=False) + "\n")

    def frames(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.stdout.getvalue().splitlines() if line.strip()]

    def wait_frame(self, request_id: Any, timeout: float = 5) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self.frames():
                if frame.get("id") == request_id:
                    return frame
            time.sleep(0.01)
        raise AssertionError(f"no response for {request_id}: {self.frames()} log={self.log.getvalue()}")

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


def read_spec(name: str, handler) -> ToolSpec:
    return ToolSpec(
        name=name,
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description="test read",
        input_schema={"type": "object", "additionalProperties": True},
        handler=handler,
    )


def material() -> MaterialContext:
    return MaterialContext(
        document_id="doc-a",
        learning_unit_id="unit-a",
        content_revision_id="rev-a",
        document_title="Document A",
        unit_title="Unit A",
        excerpt="AUTHORIZED_EXCERPT_A",
        char_count=19,
        truncated=False,
        unit_status="RESOLVED",
        fingerprint="fingerprint-a",
    )


def test_handshake_and_policy_filtered_tool_list(tmp_path: Path) -> None:
    calls: list[tuple[ToolContext, dict[str, object]]] = []

    def handler(context: ToolContext, arguments: dict[str, object]) -> ToolResult:
        calls.append((context, arguments))
        return ToolResult(payload={"ok": True})

    catalog = ToolCatalog([
        read_spec("test.read", handler),
        replace(read_spec("test.hidden", handler), unavailable_reason="not ready"),
        ToolSpec(
            name="test.write", group=ToolGroup.NOTE, risk=ToolRisk.WRITE,
            description="write", input_schema={"type": "object"}, handler=handler,
            requires_grant=True,
        ),
    ])
    ready = tmp_path / "ready.json"
    with McpHarness(
        catalog=catalog, selected_tools=("test.read", "test.write"), ready_path=ready,
    ) as mcp:
        initialized = mcp.initialize()
        listed = mcp.call(2, "tools/list")
        called = mcp.call(3, "tools/call", {"name": "test_read", "arguments": {"value": 1}})
        refused = mcp.call(4, "tools/call", {"name": "test_write", "arguments": {}})
        unknown = mcp.call(5, "tools/call", {"name": "unknown", "arguments": {}})

    assert mcp.exit_code == 0
    assert unknown["error"]["code"] == -32602
    assert initialized["result"]["serverInfo"]["name"] == "zhifan"
    assert [tool["name"] for tool in listed["result"]["tools"]] == ["test_read"]
    assert called["result"]["isError"] is False
    assert json.loads(called["result"]["content"][0]["text"])["payload"] == {"ok": True}
    assert calls[0][0].run_id == mcp.run_id
    assert refused["result"]["isError"] is True
    assert len(calls) == 1
    assert json.loads(ready.read_text(encoding="utf-8")) == {
        "serverName": "zhifan", "runId": mcp.run_id, "tools": ["test_read"],
    }


def test_dsh_policy_exposes_only_the_authorized_unit() -> None:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog,
        runtime_kind="dsh",
        selected_tools=selected,
        material=material(),
    ) as mcp:
        mcp.initialize()
        listed = mcp.call(2, "tools/list")
        wrong = mcp.call(3, "tools/call", {
            "name": "document_read_unit",
            "arguments": {"documentId": "doc-b", "unitId": "unit-b"},
        })
        allowed = mcp.call(4, "tools/call", {
            "name": "document_read_unit",
            "arguments": {"documentId": "doc-a", "unitId": "unit-a"},
        })

    assert mcp.policy.allowed_tools == frozenset({"document.read_unit"})
    assert [tool["name"] for tool in listed["result"]["tools"]] == ["document_read_unit"]
    assert wrong["result"]["isError"] is True
    assert wrong["result"]["structuredContent"]["error"]["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    payload = json.loads(allowed["result"]["content"][0]["text"])
    assert payload["payload"]["unit"]["excerpt"] == "AUTHORIZED_EXCERPT_A"


def test_dsh_policy_publishes_only_the_authorized_thread_practice_tool() -> None:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog,
        runtime_kind="dsh",
        selected_tools=selected,
        authorized_thread_id="thread-a",
    ) as mcp:
        mcp.initialize()
        listed = mcp.call(2, "tools/list")
        config = McpRunConfig(Path("unused.sqlite3"), mcp.run_id, mcp.policy, Path("ready.json"))
        restored = McpRunConfig.from_text(config.to_text())

    assert mcp.policy.allowed_tools == frozenset({"study_thread.suggest_practice"})
    assert [tool["name"] for tool in listed["result"]["tools"]] == [
        "study_thread_suggest_practice",
    ]
    assert restored.policy.authorized_thread_id == "thread-a"
    assert restored.policy.authorized_thread_revision == 1


def test_dsh_policy_without_material_has_no_domain_tools() -> None:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(catalog=catalog, runtime_kind="dsh", selected_tools=selected) as mcp:
        mcp.initialize()
        listed = mcp.call(2, "tools/list")
    assert mcp.policy.allowed_tools == frozenset()
    assert listed["result"]["tools"] == []


def test_non_active_run_is_refused_before_the_handler() -> None:
    calls = 0

    def handler(_context: ToolContext, _arguments: dict[str, object]) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult(payload={"ok": True})

    with McpHarness(catalog=ToolCatalog([read_spec("test.read", handler)])) as mcp:
        mcp.initialize()
        mcp.runs.cancel(mcp.run_id)
        refused = mcp.call(2, "tools/call", {"name": "test_read", "arguments": {}})
    assert calls == 0
    assert refused["result"]["isError"] is True
    assert refused["result"]["structuredContent"]["error"]["code"] == RunNotActive.code


def test_cancelled_call_drops_its_result() -> None:
    started = threading.Event()
    release = threading.Event()

    def handler(_context: ToolContext, _arguments: dict[str, object]) -> ToolResult:
        started.set()
        release.wait(5)
        return ToolResult(payload={"ok": True})

    with McpHarness(catalog=ToolCatalog([read_spec("test.read", handler)])) as mcp:
        mcp.initialize()
        mcp.send({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                  "params": {"name": "test_read", "arguments": {}}})
        assert started.wait(5)
        mcp.notify("notifications/cancelled", {"requestId": 7, "reason": "test"})
        assert mcp.call(8, "ping")["result"] == {}
        release.set()
        deadline = time.monotonic() + 5
        while "dropping result" not in mcp.log.getvalue() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "dropping result" in mcp.log.getvalue()
    assert not any(frame.get("id") == 7 for frame in mcp.frames())


def test_run_config_round_trip_preserves_policy_and_material(tmp_path: Path) -> None:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog, runtime_kind="dsh", selected_tools=selected, material=material(),
    ) as mcp:
        config = McpRunConfig(tmp_path / "index.sqlite3", mcp.run_id, mcp.policy, tmp_path / "ready.json")
        restored = McpRunConfig.from_text(config.to_text())
    assert restored.run_id == mcp.run_id
    assert restored.policy.allowed_tools == frozenset({"document.read_unit"})
    assert restored.policy.authorized_material == material()
    assert exposed_name("document.read_unit") == "document_read_unit"
