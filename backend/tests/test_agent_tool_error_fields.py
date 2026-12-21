"""A refused tool call names the argument to change and how to change it (#762).

The measurement behind this file: in the harness ``long`` scenario the coach's
``artifact_create`` call was refused three times out of seven, and every refusal
said only "检查题的可见题干与标准文本答案无法建立一致契约" — a sentence that
names no argument, so the model could only retry the same call unchanged.

What these tests pin, through the same MCP stdio path a model's call takes
(``validate_tool_arguments`` -> ``ActionDispatcher`` -> handler):

* the refusal body carries ``field`` (the argument path) and ``fix`` (the edit);
* the transport does not drop them on the way to the model;
* the ``fix`` is enough: applying it verbatim makes the next call succeed.

The runtime is the fake one in ``hang`` mode, so nothing here depends on a model
being configured or on a real provider answering.
"""

from __future__ import annotations

import io
import json
import queue
import sqlite3
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.authorization import AuthorizationService
from app.services.agent.conversation_service import ConversationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.mcp_stdio import McpStdioServer, exposed_name
from app.services.agent.run_service import RunService
from app.services.agent.tools import ToolContext, build_default_catalog
from app.services.agent.tools.artifacts import _PRACTICE_QUESTION_FIX
from app.services.agent.tools.spec import ArgumentRefusal
from app.services.agent_store_sqlite import build_store
from app.storage import init_database
from tests.agent_support import default_profile

ARTIFACT_TOOL = "artifact.create"

TITLE = "教我二分查找"

CARD_BLOCKS: tuple[dict[str, object], ...] = (
    {"component": "markdown", "props": {"text": "先看正文"}},
    {"component": "choice", "props": {"prompt": "占位", "options": ["占位一", "占位二"]}},
)

REJECTED_STEM = "下面哪一项是二分查找的结论？"

CORRECTED_STEM = "二分查找对数组提出的前提是什么？"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


class BlockingStdin:
    """A stdin the server blocks on, so a test drives every frame itself."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str] = queue.Queue()

    def push(self, text: str) -> None:
        self._queue.put(text)

    def close(self) -> None:
        self._queue.put("")

    def readline(self) -> str:
        return self._queue.get()


class ToolCallHarness:
    """One active run whose tools are reachable over the real tool-call path.

    A real database file is used, not the in-memory store: ``artifact.create``
    writes the card's question through the dispatch transaction, and a memory
    store's transaction has no connection to hand that write.
    """

    def __init__(self, db_path: Path, *, tool: str = ARTIFACT_TOOL) -> None:
        self.db_path = db_path
        self.catalog = build_default_catalog()
        self.store = build_store(db_path)
        self.runs = RunService(self.store, tool_catalog=self.catalog)
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=AuthorizationService(self.store),
            catalog=self.catalog,
            context=ToolContext(db_path=db_path),
        )
        record = self.runs.create_run(
            conversation_id=str(ConversationService(self.store).create(title=TITLE).id),
            user_input=TITLE,
            runtime_kind="dsh",
            config=default_profile().snapshot(),
            selected_tools=(tool,),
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
            catalog=self.catalog,
            stdin=self.stdin,
            stdout=self.stdout,
            log=self.log,
        )
        self.exit_code: int | None = None
        self._thread = threading.Thread(
            target=self._serve, name="tool-error-mcp", daemon=True
        )

    def _serve(self) -> None:
        self.exit_code = self.server.serve()

    def __enter__(self) -> ToolCallHarness:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stdin.close()
        self._thread.join(timeout=5)
        if self.runs.get_run(self.run_id).state in {
            "queued",
            "running",
            "awaiting_confirmation",
        }:
            self.runs.cancel(self.run_id)

    def send(self, message: Mapping[str, Any]) -> None:
        self.stdin.push(json.dumps(message, ensure_ascii=False) + "\n")

    def frames(self) -> list[dict[str, Any]]:
        return [
            json.loads(line)
            for line in self.stdout.getvalue().splitlines()
            if line.strip()
        ]

    def frame_for(self, request_id: Any, timeout: float = 5) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for frame in self.frames():
                if frame.get("id") == request_id:
                    return frame
            time.sleep(0.01)
        raise AssertionError(
            f"no response for {request_id}: {self.frames()} log={self.log.getvalue()}"
        )

    def call(
        self, request_id: Any, method: str, params: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = dict(params)
        self.send(message)
        return self.frame_for(request_id)

    def initialize(self) -> dict[str, Any]:
        frame = self.call(
            1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return frame

    def tool_call(
        self, request_id: Any, tool: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        return self.call(
            request_id,
            "tools/call",
            {"name": exposed_name(tool), "arguments": dict(arguments)},
        )["result"]

    def rows(self, table: str, columns: str) -> list[Any]:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(f"select {columns} from {table}").fetchall()


def _refusal(result: Mapping[str, Any]) -> dict[str, Any]:
    """The error body the model receives for a refused tool call."""

    assert result["isError"] is True, result
    error = result["structuredContent"]["error"]
    assert error["reason"] == "invalid_arguments", error
    return error


def _text(result: Mapping[str, Any]) -> str:
    return " ".join(
        block["text"] for block in result["content"] if block["type"] == "text"
    )


def _card_question(stem: str) -> dict[str, object]:
    return {
        "type": "single_choice",
        "stem": stem,
        "options": [
            {"key": "A", "text": "有序数组可以折半"},
            {"key": "B", "text": "无序数组可以折半"},
        ],
        "correctKeys": ["A"],
    }


def test_a_missing_argument_names_the_field_and_the_retry_succeeds(
    db_path: Path,
) -> None:
    """``blocks`` is missing: the body says so, and adding it is enough.

    The refusal is the one the benchmark met: a required argument was absent and
    the model was told nothing it could act on. What makes it correctable is the
    pair — ``field`` names the argument, ``fix`` names the edit — and the second
    call below is that fix applied verbatim.
    """

    with ToolCallHarness(db_path) as harness:
        harness.initialize()
        refused = harness.tool_call(2, ARTIFACT_TOOL, {"title": TITLE})

        error = _refusal(refused)
        assert error["field"] == "blocks"
        assert error["fix"].strip()
        assert "blocks" in error["fix"]
        assert "blocks" in _text(refused)
        assert harness.rows("artifacts", "id") == []

        retried = harness.tool_call(
            3, ARTIFACT_TOOL, {"title": TITLE, "blocks": list(CARD_BLOCKS)}
        )

    assert retried["isError"] is False, retried
    artifact = retried["structuredContent"]["payload"]["artifact"]
    assert artifact["title"] == TITLE
    assert [row[1] for row in harness.rows("artifacts", "id, title")] == [TITLE]


def test_a_refused_practice_question_names_the_argument_and_the_retry_succeeds(
    db_path: Path,
) -> None:
    """The refusal the benchmark hit, naming the argument it never named.

    A choice question whose stem carries option language breaks the learner-text
    contract. The refusal used to say ``argument: "practiceQuestion"`` plus the
    contract's sentence, which points at no argument inside the object, so the
    model retried the same nested call. Here the body names
    ``practiceQuestion.stem`` and the retry rewrites exactly that one string.
    """

    payload = {
        "title": TITLE,
        "blocks": list(CARD_BLOCKS),
        "practiceQuestion": _card_question(REJECTED_STEM),
    }

    with ToolCallHarness(db_path) as harness:
        harness.initialize()
        refused = harness.tool_call(2, ARTIFACT_TOOL, payload)

        error = _refusal(refused)
        assert error["field"] == "practiceQuestion.stem"
        assert error["fix"].strip()
        assert error["field"] in _text(refused)
        assert harness.rows("questions", "id") == []
        assert harness.rows("artifacts", "id") == []

        corrected = {**payload, "practiceQuestion": _card_question(CORRECTED_STEM)}
        retried = harness.tool_call(3, ARTIFACT_TOOL, corrected)

    assert retried["isError"] is False, retried
    stored = retried["structuredContent"]["payload"]["artifact"]
    assert stored["artifactId"] == retried["structuredContent"]["resourceIds"][0]
    assert [row[1] for row in harness.rows("questions", "id, stem")] == [CORRECTED_STEM]


def test_a_missing_reference_answer_names_that_argument(db_path: Path) -> None:
    """An open discussion prompt without its reference answer names that field."""

    payload = {
        "title": TITLE,
        "blocks": [
            {"component": "markdown", "props": {"text": "先看正文"}},
            {"component": "shortAnswer", "props": {"prompt": "（占位）"}},
        ],
        "practiceQuestion": {
            "type": "open_discussion",
            "stem": "二分查找为什么会比顺序查找快？",
        },
    }

    with ToolCallHarness(db_path) as harness:
        harness.initialize()
        refused = harness.tool_call(2, ARTIFACT_TOOL, payload)

        error = _refusal(refused)
        assert error["field"] == "practiceQuestion.referencePoints"
        assert error["fix"].strip()
        assert harness.rows("questions", "id") == []

        corrected = {
            **payload,
            "practiceQuestion": {
                **payload["practiceQuestion"],
                "referencePoints": "每一步都能排除一半的候选区间。",
            },
        }
        retried = harness.tool_call(3, ARTIFACT_TOOL, corrected)

    assert retried["isError"] is False, retried
    assert len(harness.rows("questions", "id")) == 1


def test_every_argument_refusal_body_has_the_same_keys() -> None:
    """One shape for every argument refusal, whichever layer refused it.

    The gate names a schema keyword and a handler cannot, so ``rule`` is the only
    optional key: ``field`` and ``fix`` are what the model corrects a call with,
    and neither may be missing.
    """

    gate = ArgumentRefusal(
        field="patch.title", message="m", fix="f", rule="maxLength"
    ).detail()
    handler = ArgumentRefusal(field="occurredAt", message="m", fix="f").detail()

    assert set(gate) == {"reason", "field", "message", "fix", "rule"}
    assert set(handler) == {"reason", "field", "message", "fix"}


def test_every_practice_question_fix_names_a_declared_argument() -> None:
    """A ``fix`` for an argument the tool does not accept is a wrong fix.

    ``_PRACTICE_QUESTION_FIX`` is keyed by the argument inside ``practiceQuestion``
    that a refusal is about, so the keys have to stay a subset of the declared
    schema: a fix that tells the model to edit ``practiceQuestion.foo`` would send
    it to the same refusal again.
    """

    spec = build_default_catalog().require(ARTIFACT_TOOL)
    declared = spec.input_schema["properties"]["practiceQuestion"]["properties"]
    assert set(_PRACTICE_QUESTION_FIX) <= set(declared)
    for name, fix in _PRACTICE_QUESTION_FIX.items():
        assert f"practiceQuestion.{name}" in fix, name
