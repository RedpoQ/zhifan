"""Shared deterministic contract tests for the DSH and in-process runtimes.

Both runtimes drive the same real RunService, SQLite store and ActionDispatcher.
Only the model transport is deterministic: a scripted loopback SSE provider for
NativePythonRuntime, and the existing scripted DSH subprocess fixture for
DshRuntime. The four contracts are permission scope, stripping an uncommitted
challenge answer from the wire prompt, confirmation suspend/resume, and no
commit before a cancellation.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from app.services import study_thread_service
from app.services.agent import learning_context
from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.learning_profile import (
    MCP_CONFIG_FILENAME,
    materialize_learning_profile,
)
from app.services.agent.native_runtime import NativePythonRuntime
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CredentialResolution,
)
from app.services.agent.runtime_adapter import EventType, RunHandle, RunState
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.agent.tools import build_default_catalog
from app.storage import database
from tests.agent_support import default_profile, make_services

BACKEND = Path(__file__).resolve().parents[1]
STUB_DSH = Path(__file__).parent / "fixtures" / "stub_dsh.py"
TITLE = "循环不变量笔记"
BODY = "保持 [lo, hi) 不变，退出时看 lo。"
STEM = "两台主机都用 /24 掩码，192.168.1.200 与 192.168.1.20 在同一网段吗？"
ANSWER_MARKER = "ANSWER-ONLY-7Q4"
AS_OF = "2026-01-02T00:00:00+00:00"


class FakeCredentials:
    def resolve_credential(
        self, provider_id: str, *, base_url: str
    ) -> CredentialResolution:
        _ = provider_id, base_url
        return CredentialResolution(
            status=CREDENTIAL_OK, secret="sk-contract-not-a-key"
        )


def _teaching_context() -> dict[str, object]:
    return {
        "teaching": {
            "mode": "independent_practice",
            "route": {
                "semanticSelection": IN_RUN_SELECTION,
                "candidates": ["retrieval-practice"],
                "selected": None,
                "versions": {"retrieval-practice": "1"},
            },
        }
    }


def _services(db_path: Path, *, confirmation_window_seconds: float | None = None):
    database.init_database(db_path)
    from app.services.agent_store_sqlite import build_store

    store = build_store(db_path)
    catalog = build_default_catalog()
    services, _, clock = make_services(
        store=store,
        db_path=db_path,
        catalog=catalog,
        confirmation_window_seconds=confirmation_window_seconds,
    )
    return services, store, catalog, clock


def _notes(db_path: Path) -> list[dict[str, object]]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in conn.execute(
                "SELECT n.id, r.title, r.body_markdown FROM notes n"
                " JOIN note_revisions r ON r.note_id = n.id"
                " AND r.revision = n.current_revision"
                " WHERE n.deleted_at IS NULL"
            )
        ]


def _events(store, run_id: str):
    return list(store.list_events(run_id, after_seq=0, limit=500))


def _wait_state(services, run_id: str, states: set[str], timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        last = str(services.runs.get_run(run_id).state)
        if last in states:
            return last
        time.sleep(0.02)
    raise AssertionError(
        f"run {run_id} stayed {last}, expected one of {sorted(states)}"
    )


def _wait_terminal(services, run_id: str, timeout: float = 15.0):
    _wait_state(
        services,
        run_id,
        {"completed", "failed", "cancelled", "interrupted"},
        timeout,
    )
    return services.runs.get_run(run_id)


def _proposed_action_id(store, run_id: str) -> str:
    for event in _events(store, run_id):
        if str(event.type) != EventType.TOOL_PROPOSED:
            continue
        action_id = event.payload.get("actionId")
        if isinstance(action_id, str) and action_id:
            return action_id
    raise AssertionError("no actionId in tool_proposed events")


class ScriptedProvider:
    """Loopback OpenAI-compatible SSE endpoint, scripted per request."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.stop = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def __enter__(self) -> ScriptedProvider:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                _ = format, args

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    body = {}
                owner.requests.append({"headers": dict(self.headers), "body": body})
                index = len(owner.requests) - 1
                step = (
                    owner.script[min(index, len(owner.script) - 1)]
                    if owner.script
                    else {"text": "好的。"}
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

                def chunk(payload: dict[str, Any]) -> None:
                    data = json.dumps(payload, ensure_ascii=False)
                    self.wfile.write(f"data: {data}\n\n".encode())
                    self.wfile.flush()

                try:
                    if "hang_after" in step:
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": step["hang_after"]},
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                        deadline = time.monotonic() + float(step.get("wait", 30))
                        while time.monotonic() < deadline and not owner.stop.is_set():
                            time.sleep(0.05)
                        if owner.stop.is_set():
                            return
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": "stop",
                                    }
                                ]
                            }
                        )
                    elif "tool" in step:
                        args = json.dumps(step.get("arguments", {}), ensure_ascii=False)
                        half = max(1, len(args) // 2)
                        call_id = step.get("call_id", "call-1")
                        if step.get("text"):
                            chunk(
                                {
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": step["text"]},
                                            "finish_reason": None,
                                        }
                                    ]
                                }
                            )
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {
                                            "tool_calls": [
                                                {
                                                    "index": 0,
                                                    "id": call_id,
                                                    "type": "function",
                                                    "function": {
                                                        "name": step["tool"],
                                                        "arguments": args[:half],
                                                    },
                                                }
                                            ]
                                        },
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {
                                            "tool_calls": [
                                                {
                                                    "index": 0,
                                                    "function": {
                                                        "arguments": args[half:]
                                                    },
                                                }
                                            ]
                                        },
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": "tool_calls",
                                    }
                                ]
                            }
                        )
                    else:
                        text = str(step.get("text", "好的。"))
                        if text:
                            chunk(
                                {
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": text},
                                            "finish_reason": None,
                                        }
                                    ]
                                }
                            )
                        chunk(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": "stop",
                                    }
                                ]
                            }
                        )
                    chunk(
                        {
                            "choices": [],
                            "usage": {
                                "prompt_tokens": 10,
                                "completion_tokens": 3,
                                "total_tokens": 13,
                            },
                        }
                    )
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="contract-provider", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)


def _native_runtime(services, catalog) -> NativePythonRuntime:
    return NativePythonRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=services.context,
        dispatcher=services.dispatcher,
    )


def _dsh_runtime(
    tmp_path: Path,
    *,
    mode: str = "ok",
    profile_root: Path | None = None,
    db_path: Path | None = None,
    extra_env: dict[str, str] | None = None,
    keep_home: bool = True,
) -> DshRuntime:
    env = {"FAKE_DSH_MODE": mode, **(extra_env or {})}
    return DshRuntime(
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            launch_args=(sys.executable, str(STUB_DSH)),
            patches=(),
            profile_root=profile_root,
            db_path=db_path,
            env=env,
            keep_home=keep_home,
            initialize_timeout_seconds=10.0,
            request_timeout_seconds=10.0,
            shutdown_timeout_seconds=1.0,
            cancel_timeout_seconds=1.0,
            run_timeout_seconds=30.0,
        )
    )


def _snapshot(base_url: str):
    return default_profile(
        base_url=base_url,
        protocol="openai-compatible",
        credential_ref=f"{CREDENTIAL_REF_PREFIX}profile-test",
    ).snapshot()


def _start(
    services,
    *,
    run_id: str,
    adapter,
    context: dict[str, object],
    selected_tools: tuple[str, ...],
    base_url: str,
    input_text: str = "请开始",
    config=None,
):
    conversation = services.conversations.create(title="contract")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input=input_text,
        runtime_kind=adapter.kind,
        config=config if config is not None else _snapshot(base_url),
        context=context,
        run_id=run_id,
        selected_tools=selected_tools,
    )
    services.runs.start_run(record.id, adapter=adapter)
    return record


def _close(adapter, run_id: str, timeout: float = 3.0) -> None:
    try:
        adapter.close(
            RunHandle(run_id=run_id, kind=adapter.kind), timeout_seconds=timeout
        )
    except Exception:
        return


# ---------------------------------------------------------------------------
# 1. Permission scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["dsh", "native"])
def test_out_of_scope_tool_never_reaches_the_handler(tmp_path: Path, kind: str) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    context = _teaching_context()
    if kind == "dsh":
        assets = materialize_learning_profile(tmp_path / "profile")
        run_id = "run-scope-dsh"
        adapter = _dsh_runtime(
            tmp_path,
            mode="ok",
            profile_root=assets.root,
            db_path=db_path,
            extra_env={
                "ZHIFAN_MCP_CONFIG": str(
                    tmp_path / "homes" / run_id / MCP_CONFIG_FILENAME
                )
            },
        )
        record = _start(
            services,
            run_id=run_id,
            adapter=adapter,
            context=context,
            selected_tools=("artifact.create",),
            base_url="https://api.example.invalid/v1",
        )
        try:
            settled = _wait_terminal(services, record.id, timeout=20.0)
            receipt_path = tmp_path / "homes" / record.id / ".zhifan-mcp-ready.json"
            surface = set(json.loads(receipt_path.read_text(encoding="utf-8"))["tools"])
        finally:
            _close(adapter, record.id)
        declared = {
            str(decision["tool"]).replace(".", "_")
            for decision in record.config["toolPolicy"]["decisions"]
            if decision["allowed"]
        }
        assert surface == declared
        assert settled.state == "failed"
        assert settled.error_code == "TOOL_NOT_ALLOWED"
    else:
        with ScriptedProvider(
            [
                {"tool": "document_list", "arguments": {}, "call_id": "scope-1"},
                {"text": "完成。"},
            ]
        ) as provider:
            adapter = _native_runtime(services, catalog)
            record = _start(
                services,
                run_id="run-scope-native",
                adapter=adapter,
                context=context,
                selected_tools=("artifact.create",),
                base_url=provider.base_url,
            )
            try:
                settled = _wait_terminal(services, record.id)
            finally:
                _close(adapter, record.id)
            sent_tools = provider.requests[0]["body"].get("tools", [])
            surface = {tool["function"]["name"] for tool in sent_tools}
            declared = {
                str(decision["tool"])
                for decision in record.config["toolPolicy"]["decisions"]
                if decision["allowed"]
            }
            assert declared == {
                name for name in catalog.names()
                if name.replace(".", "_") in surface
            }
            results = [
                event
                for event in _events(store, record.id)
                if event.type == EventType.TOOL_RESULT
            ]
            assert any(
                event.payload.get("tool") == "document_list"
                and event.payload.get("ok") is False
                for event in results
            )
            assert not any(
                event.payload.get("tool") == "document_list"
                and event.payload.get("ok") is True
                for event in results
            )
    assert "document_list" not in surface
    assert "artifact_create" in surface
    # Both runtimes settle the same way on an out-of-scope tool call.
    assert settled.state == "failed"
    assert settled.error_code == "TOOL_NOT_ALLOWED"
    for event in _events(store, record.id):
        if event.type == EventType.TOOL_RESULT:
            assert not (
                event.payload.get("tool") == "document_list"
                and event.payload.get("ok") is True
            )


# ---------------------------------------------------------------------------
# 2. Uncommitted answer stripping
# ---------------------------------------------------------------------------


def _seed_open_challenge(db_path: Path) -> dict[str, object]:
    timestamp = "2026-01-01T00:00:00+00:00"
    document_id = "doc-contract"
    unit_id = "doc-contract-unit-001"
    question_id = "question-contract"
    with database.connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?,?,?,?,1,'ready',?,?,?)",
            (
                document_id,
                "子网掩码笔记",
                "subnet.md",
                "/tmp/subnet.md",
                timestamp,
                timestamp,
                "rev-contract",
            ),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,'[]','[]','[]',?, 'active',?,?)",
            (
                unit_id,
                document_id,
                "子网划分",
                "摘要",
                "rev-contract",
                timestamp,
                timestamp,
            ),
        )
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, interaction_mode,"
            " stem, answer, explanation, options_json, correct_answers_json,"
            " source_refs_json, difficulty, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,'[]','L2',?)",
            (
                question_id,
                unit_id,
                "single_choice",
                "single_choice",
                STEM,
                f"{ANSWER_MARKER}: A",
                f"{ANSWER_MARKER}: 解释",
                json.dumps(
                    [
                        {"key": "A", "text": "在同一网段"},
                        {"key": "B", "text": "不在同一网段"},
                    ],
                    ensure_ascii=False,
                ),
                json.dumps(["A"]),
                timestamp,
            ),
        )
    thread = study_thread_service.create_thread(
        db_path=db_path,
        problem_statement="讲清子网掩码如何改变同网判断",
        idempotency_key="contract-thread",
        source={"documentId": document_id, "learningUnitId": unit_id},
    )["bundle"]["thread"]
    thread_id = str(thread["id"])
    revision = int(
        study_thread_service.get_thread_bundle(thread_id, db_path=db_path)["thread"][
            "revision"
        ]
    )
    study_thread_service.start_challenge(
        thread_id,
        db_path=db_path,
        idempotency_key="contract-challenge",
        expected_thread_revision=revision,
        mode="manual",
        practice_question_id=question_id,
    )
    context = learning_context.resolve_learning_context(
        db_path=db_path, study_thread_id=thread_id, snapshot_at=AS_OF
    )
    return context.to_wire()


@pytest.mark.parametrize("kind", ["dsh", "native"])
def test_uncommitted_challenge_answer_is_never_sent_to_the_model(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)

    def fake_reading(document_id: str, unit_id: str, *, db_path: object):
        _ = db_path
        return {
            "documentId": document_id,
            "learningUnitId": unit_id,
            "contentRevisionId": "rev-contract",
            "documentTitle": "子网掩码笔记",
            "unitTitle": "子网划分",
            "status": "RESOLVED",
            "blocks": [{"id": "b1", "text": "/24 的块大小是 256。", "sources": []}],
            "limitations": [],
        }

    monkeypatch.setattr(
        learning_context.document_reading, "read_learning_unit", fake_reading
    )
    learning = _seed_open_challenge(db_path)
    assert ANSWER_MARKER not in json.dumps(learning, ensure_ascii=False)
    with database.connection(db_path) as conn:
        row = conn.execute(
            "SELECT answer, explanation FROM questions WHERE id = ?",
            ("question-contract",),
        ).fetchone()
    assert ANSWER_MARKER in row["answer"]
    assert ANSWER_MARKER in row["explanation"]
    context = {**_teaching_context(), "learningContext": learning}
    if kind == "dsh":
        prompt_log = tmp_path / "prompts.jsonl"
        adapter = _dsh_runtime(
            tmp_path,
            mode="message_only",
            extra_env={"STUB_DSH_PROMPT_LOG": str(prompt_log)},
        )
        record = _start(
            services,
            run_id="run-strip-dsh",
            adapter=adapter,
            context=context,
            selected_tools=(),
            base_url="https://api.example.invalid/v1",
            input_text="这题怎么做",
        )
        try:
            settled = _wait_terminal(services, record.id, timeout=20.0)
        finally:
            _close(adapter, record.id)
        assert settled.state == "completed"
        frames = [
            json.loads(line)
            for line in prompt_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        prompt_frame = next(
            frame for frame in frames if frame.get("method") == "session/prompt"
        )
        sent_text = prompt_frame["params"]["contentBlocks"][0]["text"]
    else:
        with ScriptedProvider([{"text": "完成。"}]) as provider:
            adapter = _native_runtime(services, catalog)
            record = _start(
                services,
                run_id="run-strip-native",
                adapter=adapter,
                context=context,
                selected_tools=(),
                base_url=provider.base_url,
                input_text="这题怎么做",
            )
            try:
                settled = _wait_terminal(services, record.id)
            finally:
                _close(adapter, record.id)
            assert settled.state == "completed"
            messages = provider.requests[0]["body"]["messages"]
            sent_text = "\n".join(
                str(message.get("content") or "") for message in messages
            )
    assert STEM in sent_text
    assert ANSWER_MARKER not in sent_text
    assert ANSWER_MARKER not in json.dumps(learning, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 3. Confirmation suspend / resume
# ---------------------------------------------------------------------------


def _start_note_proposal(
    tmp_path: Path, kind: str, *, run_id: str
) -> tuple[Any, Any, Any, Path, ScriptedProvider | None]:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    context = _teaching_context()
    provider: ScriptedProvider | None = None
    if kind == "dsh":
        assets = materialize_learning_profile(tmp_path / "profile")
        adapter = _dsh_runtime(
            tmp_path,
            mode="mcp_call",
            profile_root=assets.root,
            db_path=db_path,
            extra_env={
                "STUB_DSH_MCP_TOOL": "note_create",
                "STUB_DSH_MCP_ARGS": json.dumps(
                    {"title": TITLE, "body": BODY}, ensure_ascii=False
                ),
                "STUB_DSH_MCP_CALL_ID": "call-note-1",
                "STUB_DSH_MCP_FINAL": "记好了。",
                "STUB_DSH_MCP_PYTHON": sys.executable,
                "STUB_DSH_MCP_BACKEND": str(BACKEND),
                "ZHIFAN_MCP_CONFIG": str(
                    tmp_path / "homes" / run_id / MCP_CONFIG_FILENAME
                ),
            },
        )
        _start(
            services,
            run_id=run_id,
            adapter=adapter,
            context=context,
            selected_tools=("note.create", "note.patch"),
            base_url="https://api.example.invalid/v1",
        )
        return services, store, adapter, db_path, provider
    provider = ScriptedProvider(
        [
            {
                "tool": "note_create",
                "arguments": {"title": TITLE, "body": BODY},
                "call_id": "call-note-1",
            },
            {"text": "记好了。"},
        ]
    ).__enter__()
    adapter = _native_runtime(services, catalog)
    _start(
        services,
        run_id=run_id,
        adapter=adapter,
        context=context,
        selected_tools=("note.create", "note.patch"),
        base_url=provider.base_url,
    )
    return services, store, adapter, db_path, provider


@pytest.mark.parametrize("kind", ["dsh", "native"])
def test_confirmation_suspends_then_resumes_and_commits_once(
    tmp_path: Path, kind: str
) -> None:
    services, store, adapter, db_path, provider = _start_note_proposal(
        tmp_path, kind, run_id=f"run-confirm-{kind}"
    )
    run_id = f"run-confirm-{kind}"
    try:
        assert _wait_state(services, run_id, {"awaiting_confirmation"}) == (
            "awaiting_confirmation"
        )
        assert _notes(db_path) == []
        action_id = _proposed_action_id(store, run_id)
        assert store.get_action(action_id).status == "proposed"
        record = services.runs.get_run(run_id)
        services.dispatcher.confirm(
            action_id, run_id=run_id, conversation_id=record.conversation_id
        )
        settled = _wait_terminal(services, run_id)
        assert settled.state == "completed"
        notes = _notes(db_path)
        assert [(row["title"], row["body_markdown"]) for row in notes] == [
            (TITLE, BODY)
        ]
        assert store.get_action(action_id).status == "applied"
        if kind == "native" and provider is not None:
            usage_events = [
                event for event in _events(store, run_id)
                if event.type == EventType.USAGE
            ]
            assert len(usage_events) == len(provider.requests) == 2
    finally:
        _close(adapter, run_id)
        if provider is not None:
            provider.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# 4. No commit before cancellation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["dsh", "native"])
def test_cancel_before_confirmation_commits_nothing(tmp_path: Path, kind: str) -> None:
    run_id = f"run-cancel-{kind}"
    services, store, adapter, db_path, provider = _start_note_proposal(
        tmp_path, kind, run_id=run_id
    )
    try:
        assert _wait_state(services, run_id, {"awaiting_confirmation"}) == (
            "awaiting_confirmation"
        )
        action_id = _proposed_action_id(store, run_id)
        cancelled = services.runs.cancel(run_id, reason="user")
        assert cancelled.state == RunState.CANCELLED
        _wait_state(services, run_id, {"cancelled"})
        assert _notes(db_path) == []
        assert store.get_action(action_id).status == "proposed"
        events = _events(store, run_id)
        assert len([e for e in events if e.type == EventType.TERMINAL]) == 1
        assert not any(
            e.type == EventType.TOOL_RESULT and e.payload.get("ok") is True
            for e in events
        )
    finally:
        _close(adapter, run_id, timeout=2.0)
        if provider is not None:
            provider.__exit__(None, None, None)
    assert _notes(db_path) == []


# ---------------------------------------------------------------------------
# 5. Cancellation during a streamed answer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["dsh", "native"])
def test_cancel_during_answer_leaves_no_late_events_or_writes(
    tmp_path: Path, kind: str
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    context = _teaching_context()
    provider: ScriptedProvider | None = None
    if kind == "native":
        # A real tool surface is advertised, and the follow-up provider step
        # would write a note if a cancelled runtime ever issued it: the
        # no-tool-result and no-note assertions can now fail.
        provider = ScriptedProvider(
            [
                {"hang_after": "半句答案", "wait": 10},
                {
                    "tool": "note_create",
                    "arguments": {"title": TITLE, "body": BODY},
                    "call_id": "call-late",
                },
                {"text": "迟到的完成。"},
            ]
        ).__enter__()
        adapter = _native_runtime(services, catalog)
        record = _start(
            services,
            run_id="run-hang-native",
            adapter=adapter,
            context=context,
            selected_tools=("note.create", "note.patch"),
            base_url=provider.base_url,
        )
        try:
            # Text deltas are buffered until the run settles, so the provider
            # request is the observable proof that the stream is in flight.
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not provider.requests:
                time.sleep(0.02)
            assert provider.requests
            time.sleep(0.2)
            sent_tools = provider.requests[0]["body"].get("tools", [])
            assert "note_create" in {
                tool["function"]["name"] for tool in sent_tools
            }
            services.runs.cancel(record.id, reason="user")
            settled = _wait_terminal(services, record.id, timeout=5.0)
        finally:
            _close(adapter, record.id)
    else:
        adapter = _dsh_runtime(tmp_path, mode="hang")
        record = _start(
            services,
            run_id="run-hang-dsh",
            adapter=adapter,
            context=context,
            selected_tools=("note.create", "note.patch"),
            base_url="https://api.example.invalid/v1",
        )
        try:
            _wait_state(services, record.id, {"running"})
            services.runs.cancel(record.id, reason="user")
            settled = _wait_terminal(services, record.id, timeout=5.0)
        finally:
            _close(adapter, record.id)
    assert settled.state == RunState.CANCELLED
    assert _notes(db_path) == []
    events = _events(store, record.id)
    assert len([e for e in events if e.type == EventType.TERMINAL]) == 1
    assert not any(e.type == EventType.TOOL_RESULT for e in events)
    assert not any(e.type == EventType.TOOL_PROPOSED for e in events)
    # The transcript may hold the streamed partial text, but the run service
    # commits it labelled with the real terminal state - never as a completed
    # answer.
    messages = services.conversations.list_messages(record.conversation_id).messages
    assistant = [message for message in messages if message.role == "assistant"]
    run_refs = [
        ref
        for message in assistant
        for ref in message.refs
        if ref.get("kind") == "agent_run"
    ]
    assert all(ref.get("state") == "cancelled" for ref in run_refs)
    if kind == "native":
        assert [message.content for message in assistant] == ["半句答案"]
    # Nothing is written and no event arrives after the terminal transition.
    seqs_before = [(event.seq, str(event.type)) for event in events]
    message_count_before = len(messages)
    time.sleep(0.4)
    assert [
        (event.seq, str(event.type))
        for event in _events(store, record.id)
    ] == seqs_before
    assert (
        len(services.conversations.list_messages(record.conversation_id).messages)
        == message_count_before
    )
    assert _notes(db_path) == []
    if provider is not None:
        assert len(provider.requests) == 1
        provider.__exit__(None, None, None)


def test_native_keyless_provider_sends_the_keyless_marker(tmp_path: Path) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, _store, catalog, _clock = _services(db_path)
    with ScriptedProvider([{"text": "完成。"}]) as provider:
        adapter = _native_runtime(services, catalog)
        config = default_profile(
            base_url=provider.base_url,
            protocol="openai-compatible",
            credential_ref=None,
            keyless_allowed=True,
        ).snapshot()
        record = _start(
            services,
            run_id="run-keyless-native",
            adapter=adapter,
            context=_teaching_context(),
            selected_tools=(),
            base_url=provider.base_url,
            config=config,
        )
        try:
            settled = _wait_terminal(services, record.id)
        finally:
            _close(adapter, record.id)
        headers = {
            name.lower(): value
            for name, value in provider.requests[0]["headers"].items()
        }
        assert settled.state == "completed"
        assert headers.get("authorization") == "none"


def test_artifact_contract_error_enters_the_trace_and_tool_result(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, store, catalog, _clock = _services(db_path)
    invalid_blocks = [
        {"component": "markdown", "props": {"text": "正文", "extra": "未知"}}
    ]
    with ScriptedProvider(
        [
            {
                "tool": "artifact_create",
                "arguments": {"title": TITLE, "blocks": invalid_blocks},
                "call_id": "call-card-contract",
            },
            {"text": "改用文字说明。"},
        ]
    ) as provider:
        adapter = _native_runtime(services, catalog)
        record = _start(
            services,
            run_id="run-card-contract",
            adapter=adapter,
            context=_teaching_context(),
            selected_tools=("artifact.create",),
            base_url=provider.base_url,
            input_text="给我一张卡",
        )
        try:
            settled = _wait_terminal(services, record.id)
        finally:
            _close(adapter, record.id)
        tool_messages = [
            message
            for message in provider.requests[1]["body"].get("messages", [])
            if message.get("role") == "tool"
        ]
        sent_tools = provider.requests[0]["body"].get("tools", [])

    assert settled.state == "completed"
    assert any(
        tool["function"]["name"] == "artifact_create" for tool in sent_tools
    )
    results = [
        event.payload
        for event in _events(store, record.id)
        if event.type == EventType.TOOL_RESULT
    ]
    assert len(results) == 1
    assert results[0]["tool"] == "artifact.create"
    assert results[0]["ok"] is False
    trace_error = json.loads(str(results[0]["result"]))
    assert "extra" in trace_error["error"]
    assert trace_error["data"]["reason"] == "invalid_arguments"
    assert trace_error["data"]["field"] == "blocks[0].props.extra"
    assert trace_error["data"]["fix"].strip()
    assert tool_messages
    assert "extra" in str(tool_messages[-1].get("content"))
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute("SELECT id FROM artifacts").fetchall()
    assert rows == []


def test_native_runtime_assembly_is_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent.runtime_assembly import register_persisted_runtime

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, _store, _catalog, _clock = _services(db_path)
    monkeypatch.setenv("ZHIFAN_AGENT_RUNTIME", "native")
    assert register_persisted_runtime(services, data_dir=tmp_path / "data") is True
    assert services.runtimes.kinds() == ("native",)


def test_dsh_runtime_stays_the_default_without_the_opt_in_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.agent import runtime_assembly

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    services, _store, _catalog, _clock = _services(db_path)
    monkeypatch.delenv(runtime_assembly.AGENT_RUNTIME_ENV, raising=False)
    # With no DSH launch vector the assembly must report no runtime instead of
    # quietly selecting the in-process native adapter.
    monkeypatch.setattr(
        runtime_assembly, "resolve_dsh_launch", lambda explicit=None: ()
    )
    assert runtime_assembly.register_persisted_runtime(
        services, data_dir=tmp_path / "data"
    ) is False
    assert services.runtimes.kinds() == ()
