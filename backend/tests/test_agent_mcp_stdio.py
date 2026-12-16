"""Per-run MCP stdio: protocol, policy, material scope and cancellation."""

from __future__ import annotations

import io
import json
import queue
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.services import activity_service, goal_intent_service, note_service
from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MAX_MATERIAL_CHARS, MaterialContext
from app.services.agent.learning_profile import McpRunConfig
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.mcp_stdio import McpStdioServer, exposed_name
from app.services.agent.policy_snapshot import ToolPolicyReason
from app.services.agent.run_service import RunNotActive, RunService
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_reading import read_learning_unit
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)
from app.storage import database
from app.storage.repositories import (
    insert_chunks,
    insert_chunks_fts,
    insert_document,
    insert_learning_unit,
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
        db_path: Path | str = "unused.sqlite3",
        write_wait_seconds: float | None = None,
    ) -> None:
        self.store = MemoryAgentStore()
        self.catalog = catalog
        self.runs = RunService(self.store, tool_catalog=catalog)
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=AuthorizationService(self.store),
            catalog=catalog,
            context=ToolContext(db_path=db_path),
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
            write_wait_seconds=write_wait_seconds,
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


def test_dsh_policy_exposes_only_the_authorized_unit(tmp_path: Path) -> None:
    db_path = _empty_db(tmp_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_document(
            connection,
            id="doc-a",
            title="Document A",
            file_name="document-a.md",
            file_path=str(tmp_path / "missing-document-a.md"),
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            connection,
            id="unit-a",
            document_id="doc-a",
            title="Unit A",
            summary="",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog,
        runtime_kind="dsh",
        selected_tools=selected,
        material=material(),
        db_path=db_path,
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

    assert mcp.policy.allowed_tools == frozenset(
        {"attempt.detail", "attempt.search", "document.read_unit"}
    )
    assert [tool["name"] for tool in listed["result"]["tools"]] == [
        "attempt_detail",
        "attempt_search",
        "document_read_unit",
    ]
    assert wrong["result"]["isError"] is True
    assert wrong["result"]["structuredContent"]["error"]["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value
    assert allowed["result"]["isError"] is False
    payload = json.loads(allowed["result"]["content"][0]["text"])
    unit = payload["payload"]["unit"]
    assert unit["status"] == "UNLOCATABLE"
    assert unit["segment"] is None
    assert "AUTHORIZED_EXCERPT_A" not in allowed["result"]["content"][0]["text"]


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

    assert mcp.policy.allowed_tools == frozenset(
        {"attempt.detail", "attempt.search", "study_thread.suggest_practice"}
    )
    assert [tool["name"] for tool in listed["result"]["tools"]] == [
        "attempt_detail",
        "attempt_search",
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


# ---------------------------------------------------------------------------
# One write at a time per run, with a bounded wait (#149 R-03)
# ---------------------------------------------------------------------------


def _await_state(mcp: "McpHarness", state: str, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if mcp.runs.get_run(mcp.run_id).state == state:
            return
        time.sleep(0.01)
    raise AssertionError(
        f"run never reached {state}: {mcp.runs.get_run(mcp.run_id).state} "
        f"log={mcp.log.getvalue()}"
    )


def test_a_second_write_does_not_queue_behind_an_unanswered_confirmation() -> None:
    """The write slot is held while a decision is waited for, but not forever.

    Before the fix the second call blocked on a plain ``threading.Lock``: no
    timeout, no cancel, nothing the model could react to until the first call's
    wait ended. It now gives up with a named failure bounded by the same window
    the first call may wait in.
    """

    catalog = build_default_catalog()
    note_writes = tuple(
        spec.name for spec in catalog.all() if spec.name in ("note.create", "note.patch")
    )
    assert note_writes
    with McpHarness(
        catalog=catalog, selected_tools=note_writes, write_wait_seconds=0.05,
    ) as mcp:
        mcp.initialize()
        # 1. A real write proposal: the server holds the slot while it waits.
        mcp.send({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                  "params": {"name": "note_create",
                             "arguments": {"title": "循环不变量", "body": "保持区间不变。"}}})
        _await_state(mcp, "awaiting_confirmation")

        # 2. A second write call: bounded, named failure instead of a queue.
        second = mcp.call(12, "tools/call",
                          {"name": "note_create",
                           "arguments": {"title": "第二条", "body": "第二条正文。"}})

    error = second["result"]
    assert error["isError"] is True
    assert error["structuredContent"]["error"]["code"] == "TOOL_BUSY"
    assert error["structuredContent"]["error"]["reason"] == "write_busy"
    # The first call was never answered (still waiting when the stream closed).
    assert not any(frame.get("id") == 11 for frame in mcp.frames())


# ---------------------------------------------------------------------------
# A domain refusal reaches the model as itself (contracts §7.1 rule 5)
# ---------------------------------------------------------------------------

#: The domain error classes a tool handler may raise, and the reason each one
#: must keep on the wire. ``LookupError`` is the read services' "this id does not
#: exist" (``document_reading.read_learning_unit``).
DOMAIN_REFUSALS = (
    pytest.param(
        note_service.NoteError("INVALID_NOTE_INPUT", "标题不能超过 200 个字符。"),
        "note_error",
        "INVALID_NOTE_INPUT",
        id="note_error",
    ),
    pytest.param(
        activity_service.ActivityError("INVALID_EXTERNAL_RECORD", "日期不合法。"),
        "activity_error",
        "INVALID_EXTERNAL_RECORD",
        id="activity_error",
    ),
    pytest.param(
        goal_intent_service.GoalError("INVALID_GOAL_INPUT", "目标标题不能为空。"),
        "goal_error",
        "INVALID_GOAL_INPUT",
        id="goal_error",
    ),
    pytest.param(LookupError("学习单元或文档不存在。"), "lookup_error", None, id="lookup_error"),
)


def _raising_handler(raised: BaseException):
    def handler(_context: ToolContext, _arguments: dict[str, object]) -> ToolResult:
        raise raised

    return handler


@pytest.mark.parametrize(("raised", "reason", "domain_code"), DOMAIN_REFUSALS)
def test_a_domain_refusal_keeps_its_own_reason(
    raised: BaseException, reason: str, domain_code: str | None,
) -> None:
    """A domain rejection is reported as a rejection, not as a broken tool.

    ``internal_error`` tells the model the tool crashed, so it stops retrying and
    tells the learner the feature is broken; a named reason plus the domain's own
    message and a next step let it correct the call instead.
    """

    with McpHarness(catalog=ToolCatalog([read_spec("test.read", _raising_handler(raised))])) as mcp:
        mcp.initialize()
        frame = mcp.call(2, "tools/call", {"name": "test_read", "arguments": {}})

    result = frame["result"]
    error = result["structuredContent"]["error"]
    assert result["isError"] is True
    assert error["reason"] == reason
    assert error["reason"] != "internal_error"
    assert error["message"] == str(raised)
    assert error["fix"].strip()
    if domain_code is None:
        assert "domainCode" not in error
    else:
        assert error["domainCode"] == domain_code
    assert "failed internally" not in result["content"][0]["text"]
    assert str(raised) in result["content"][0]["text"]


@pytest.mark.parametrize(
    "raised",
    [
        pytest.param(RuntimeError("boom"), id="runtime-error"),
        pytest.param(ValueError("boom"), id="plain-value-error"),
        # KeyError / IndexError subclass LookupError; they are handler bugs, not
        # "the document does not exist" refusals.
        pytest.param(KeyError("boom"), id="key-error"),
        pytest.param(IndexError("boom"), id="index-error"),
    ],
)
def test_an_unexpected_failure_is_still_an_internal_error(raised: BaseException) -> None:
    with McpHarness(catalog=ToolCatalog([read_spec("test.read", _raising_handler(raised))])) as mcp:
        mcp.initialize()
        frame = mcp.call(2, "tools/call", {"name": "test_read", "arguments": {}})
        log = mcp.log.getvalue()

    result = frame["result"]
    error = result["structuredContent"]["error"]
    assert error["reason"] == "internal_error"
    assert "domainCode" not in error
    assert result["content"][0]["text"] == (
        f"test.read failed internally ({type(raised).__name__})"
    )
    # The diagnostic keeps the stack: an unexpected failure is a bug to fix.
    assert "Traceback (most recent call last)" in log


def _empty_db(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _seed_segmented_unit(tmp_path: Path) -> tuple[Path, str, str]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    source = "# 分段资料\n\n" + "\n\n".join(
        f"第{index}段：" + "内容" * 350 for index in range(1, 5)
    ) + "\n"
    source_path = tmp_path / "segmented.md"
    source_path.write_text(source, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    assert len(units) == 1
    return db_path, ingested.documentId, units[0].id


def test_document_read_unit_returns_segment_two_and_outline_to_the_model_tool_result(
    tmp_path: Path,
) -> None:
    db_path, document_id, unit_id = _seed_segmented_unit(tmp_path)
    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    authorized = replace(
        material(),
        document_id=document_id,
        learning_unit_id=unit_id,
        content_revision_id=str(reading["contentRevisionId"]),
        document_title="分段资料",
        unit_title="分段资料",
    )
    catalog = build_default_catalog()
    with McpHarness(
        catalog=catalog,
        runtime_kind="dsh",
        selected_tools=("document.read_unit",),
        material=authorized,
        db_path=db_path,
    ) as mcp:
        mcp.initialize()
        first_frame = mcp.call(
            2,
            "tools/call",
            {
                "name": "document_read_unit",
                "arguments": {"documentId": document_id, "unitId": unit_id},
            },
        )
        second_frame = mcp.call(
            3,
            "tools/call",
            {
                "name": "document_read_unit",
                "arguments": {
                    "documentId": document_id,
                    "unitId": unit_id,
                    "segment": 2,
                },
            },
        )

    first_result = first_frame["result"]
    second_result = second_frame["result"]
    assert first_result["isError"] is False
    assert second_result["isError"] is False
    first_text = first_result["content"][0]["text"]
    second_text = second_result["content"][0]["text"]
    first_unit = json.loads(first_text)["payload"]["unit"]
    second_unit = json.loads(second_text)["payload"]["unit"]
    assert first_unit["segment"]["index"] == 1
    assert first_unit["nextSegment"] == 2
    assert len(first_unit["segment"]["text"]) <= MAX_MATERIAL_CHARS
    assert second_unit["segment"]["index"] == 2
    assert second_unit["segment"]["charStart"] == first_unit["segment"]["charEnd"]
    assert second_unit["segment"]["text"] != first_unit["segment"]["text"]
    assert "第2段：" in second_unit["segment"]["text"]
    assert second_unit["outline"] == first_unit["outline"]
    assert len(second_unit["outline"]) == second_unit["segmentCount"]
    assert second_unit["nextSegment"] == 3
    assert "第2段：" in second_text
    assert len(second_unit["segment"]["text"]) <= MAX_MATERIAL_CHARS


def test_a_missing_unit_is_reported_as_a_lookup_refusal(tmp_path: Path) -> None:
    """The real ``document.read_unit`` path: an unknown unit is not a crash."""

    with McpHarness(
        catalog=build_default_catalog(),
        selected_tools=("document.read_unit",),
        db_path=_empty_db(tmp_path),
    ) as mcp:
        mcp.initialize()
        frame = mcp.call(2, "tools/call", {
            "name": "document_read_unit",
            "arguments": {"documentId": "doc-1", "unitId": "nope"},
        })

    result = frame["result"]
    error = result["structuredContent"]["error"]
    assert result["isError"] is True
    assert error["reason"] == "lookup_error"
    assert "学习单元或文档不存在" in error["message"]
    assert "学习单元或文档不存在" in result["content"][0]["text"]


def test_run_config_round_trip_preserves_policy_and_material(tmp_path: Path) -> None:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog, runtime_kind="dsh", selected_tools=selected, material=material(),
    ) as mcp:
        config = McpRunConfig(tmp_path / "index.sqlite3", mcp.run_id, mcp.policy, tmp_path / "ready.json")
        restored = McpRunConfig.from_text(config.to_text())
    assert restored.run_id == mcp.run_id
    assert restored.policy.allowed_tools == frozenset(
        {"attempt.detail", "attempt.search", "document.read_unit"}
    )
    assert restored.policy.authorized_material == material()
    assert exposed_name("document.read_unit") == "document_read_unit"


# ---------------------------------------------------------------------------
# #479: a declared ``input_schema`` is a gate, not a comment
# ---------------------------------------------------------------------------


def _seed_search_index(db_path: Path) -> Path:
    """One document with one chunk: enough for ``document.search`` to answer."""

    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as connection:
        insert_document(
            connection,
            id="doc-1",
            title="binary search",
            file_name="binary-search.md",
            file_path=str(db_path.parent / "binary-search.md"),
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunk = {
            "id": "chunk-1",
            "document_id": "doc-1",
            "page_start": 1,
            "page_end": 1,
            "section": "binary search",
            "content": "binary search halves the interval each step 二分查找",
            "token_count": 12,
            "created_at": timestamp,
        }
        insert_chunks(connection, [chunk])
        insert_chunks_fts(connection, [chunk])
    return db_path


def _argument_refusal(frame: dict[str, Any]) -> dict[str, Any]:
    result = frame["result"]
    assert result["isError"] is True, result
    error = result["structuredContent"]["error"]
    assert error["reason"] == "invalid_arguments", error
    return error


def test_an_argument_outside_the_declared_schema_never_reaches_the_handler() -> None:
    """The gate runs before the handler; a refused call has no side effect."""

    calls = 0

    def handler(_context: ToolContext, _arguments: dict[str, object]) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult(payload={"ok": True})

    spec = replace(
        read_spec("test.read", handler),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["value"],
            "properties": {"value": {"type": "integer", "minimum": 1}},
        },
    )
    with McpHarness(catalog=ToolCatalog([spec])) as mcp:
        mcp.initialize()
        frame = mcp.call(
            2, "tools/call", {"name": "test_read", "arguments": {"value": 0}}
        )

    error = _argument_refusal(frame)
    assert calls == 0
    assert error["field"] == "value"
    assert error["rule"] == "minimum"
    assert error["fix"].strip()


#: One refusal per constraint class, against the real catalog. ``argument`` is the
#: path the model has to fix: a refusal that blames the wrong field is the bug
#: #479 reports, so the assertion is on the field name, not only on the reason.
SCHEMA_REFUSALS = (
    pytest.param(
        "document.read_unit",
        {"documentId": "doc-a", "unitId": "unit-a", "document_id": "doc-a"},
        "document_id",
        "additionalProperties",
        id="read-unit-extra-key",
    ),
    pytest.param(
        "document.search", {"query": 5}, "query", "type", id="search-query-not-a-string"
    ),
    pytest.param(
        "document.search", {"query": "binary", "topK": 1000}, "topK", "maximum",
        id="search-top-k-above-maximum",
    ),
    pytest.param(
        "document.search", {"query": "binary", "topK": 0}, "topK", "minimum",
        id="search-top-k-below-minimum",
    ),
    pytest.param(
        "artifact.create", {"title": "t", "blocks": [], "kind": "pdf"}, "kind", "enum",
        id="artifact-kind-outside-enum",
    ),
    pytest.param(
        "note.create", {"title": "长" * 201, "body": ""}, "title", "maxLength",
        id="note-title-above-max-length",
    ),
    pytest.param(
        "note.patch",
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"revision": 2}},
        "patch.revision",
        "additionalProperties",
        id="note-patch-unknown-patch-key",
    ),
    pytest.param(
        "note.patch",
        {"noteId": "note-a", "expectedRevision": 1, "patch": {"title": 7}},
        "patch.title",
        "type",
        id="note-patch-title-not-a-string",
    ),
)


@pytest.mark.parametrize(("tool", "arguments", "field", "rule"), SCHEMA_REFUSALS)
def test_the_declared_schema_refuses_an_invalid_call_with_the_field_at_fault(
    tool: str, arguments: dict[str, object], field: str, rule: str,
) -> None:
    """Every refusal names the field and the rule, so the model can correct it."""

    with McpHarness(catalog=build_default_catalog()) as mcp:
        mcp.initialize()
        frame = mcp.call(
            2, "tools/call", {"name": exposed_name(tool), "arguments": arguments}
        )

    error = _argument_refusal(frame)
    assert error["field"] == field
    assert error["rule"] == rule
    assert field.split(".")[-1] in error["message"]
    assert error["fix"].strip()


def test_a_dirty_argument_is_not_reported_as_a_scope_violation() -> None:
    """An extra key is "your arguments are wrong", not "you asked for too much".

    The scoped read compares the whole argument object, so a stray key used to be
    refused as ``outside_read_scope`` — which tells the model its material is the
    problem and hides the field it actually has to fix.
    """

    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    with McpHarness(
        catalog=catalog,
        runtime_kind="dsh",
        selected_tools=selected,
        material=material(),
    ) as mcp:
        mcp.initialize()
        dirty = mcp.call(
            2,
            "tools/call",
            {
                "name": "document_read_unit",
                "arguments": {
                    "documentId": "doc-a",
                    "unitId": "unit-a",
                    "document_id": "doc-a",
                },
            },
        )
        out_of_scope = mcp.call(
            3,
            "tools/call",
            {
                "name": "document_read_unit",
                "arguments": {"documentId": "doc-b", "unitId": "unit-b"},
            },
        )

    error = _argument_refusal(dirty)
    assert error["field"] == "document_id"
    other = out_of_scope["result"]["structuredContent"]["error"]
    assert other["reason"] == ToolPolicyReason.OUTSIDE_READ_SCOPE.value


def test_an_out_of_range_top_k_is_refused_instead_of_silently_clamped(
    tmp_path: Path,
) -> None:
    """``topK=1000`` must not answer as a success with a quieter number of hits.

    The retrieval service clamps to its own bound, so the caller used to receive
    fewer hits than it asked for and no way to tell that from "no more hits".
    """

    db_path = _seed_search_index(tmp_path / "data" / "index" / "zhifan.sqlite3")
    with McpHarness(
        catalog=build_default_catalog(),
        selected_tools=("document.search",),
        db_path=db_path,
    ) as mcp:
        mcp.initialize()
        refused = mcp.call(
            2,
            "tools/call",
            {"name": "document_search", "arguments": {"query": "binary", "topK": 1000}},
        )
        accepted = mcp.call(
            3,
            "tools/call",
            {"name": "document_search", "arguments": {"query": "binary", "topK": 20}},
        )

    error = _argument_refusal(refused)
    assert error["field"] == "topK"
    assert "20" in error["fix"]
    assert accepted["result"]["isError"] is False
    payload = json.loads(accepted["result"]["content"][0]["text"])
    assert payload["payload"]["total"] == 1


def test_an_unwired_tool_is_validated_then_still_reports_its_missing_slice() -> None:
    """The gate covers the tools whose write path has not landed (#479).

    Their schema drifts from the implementation just as easily, and a model that
    is told "unsupported" for a malformed call learns the wrong lesson; a sealed
    schema first, then the honest "not wired yet".
    """

    with McpHarness(catalog=build_default_catalog()) as mcp:
        mcp.initialize()
        invalid = mcp.call(
            2,
            "tools/call",
            {"name": "review_record_attempt", "arguments": {"reviewScopeId": "scope-1"}},
        )
        valid = mcp.call(
            3,
            "tools/call",
            {
                "name": "review_record_attempt",
                "arguments": {"reviewScopeId": "scope-1", "answer": "因为区间每次折半。"},
            },
        )

    assert _argument_refusal(invalid)["field"] == "answer"
    error = valid["result"]["structuredContent"]["error"]
    assert error["reason"] == ToolPolicyReason.UNAVAILABLE.value
    assert error["dependsOn"] == "W6-02"
