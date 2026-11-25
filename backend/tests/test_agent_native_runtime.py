"""Focused tests for NativeOpenAIRuntime (tool calling, fallback, auth & redaction)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.services import artifact_service
from app.services.agent.conversation_service import ConversationService
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.native_runtime import NativeOpenAIRuntime
from app.services.agent.provider_service import (
    CREDENTIAL_OK,
    CREDENTIAL_REF_PREFIX,
    CREDENTIAL_TARGET_MISMATCH,
    CredentialResolution,
)
from app.services.agent.run_credential_delivery import CredentialUnavailable
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import RuntimeStartRequest
from app.services.agent.tools import ToolContext, build_default_catalog
from app.services.agent.usage_service import ProviderProfile
from app.services.agent_store_sqlite import build_store
from app.storage import init_database

SECRET = "sk-native-secret-123456"
BASE_URL = "https://api.example.invalid/v1"


class FakeCredentials:
    def __init__(self, status: str = CREDENTIAL_OK, secret: str | None = SECRET) -> None:
        self._resolution = CredentialResolution(status=status, secret=secret)
        self.calls: list[tuple[str, str]] = []

    def resolve_credential(
        self, provider_id: str, *, base_url: str
    ) -> CredentialResolution:
        self.calls.append((provider_id, base_url))
        return self._resolution


class FakeResponse:
    def __init__(self, status_code: int, body: object, *, text: str | None = None) -> None:
        self.status_code = status_code
        self._body = body
        self.text = text if text is not None else json.dumps(body, ensure_ascii=False)

    def json(self) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeHttpClientFactory:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.requests: list[dict[str, Any]] = []

    def __call__(self, *args, **kwargs):
        factory = self

        class _Client:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, url: str, *, headers=None, json=None):
                factory.requests.append(
                    {"url": url, "headers": dict(headers or {}), "json": dict(json or {})}
                )
                return factory._handler(url, headers or {}, json or {})

            def close(self) -> None:
                pass

        return _Client()


def _profile(
    *,
    credential_ref: str = f"{CREDENTIAL_REF_PREFIX}prov-1",
    base_url: str = BASE_URL,
    model_id: str = "deepseek-chat",
) -> ProviderProfile:
    return ProviderProfile(
        profile_id="prov-1",
        provider="deepseek",
        model_id=model_id,
        base_url=base_url,
        protocol="openai-compatible",
        credential_ref=credential_ref,
        capabilities=frozenset({"tools"}),
        max_output_tokens=2048,
        timeout_seconds=30,
    )


def _wait_terminal(runs: RunService, run_id: str):
    import time

    for _ in range(200):
        record = runs.get_run(run_id)
        if record.state in {"completed", "failed", "cancelled", "interrupted"}:
            return record
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not settle")


def test_native_runtime_rejects_mismatched_credential_before_starting(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    store = MemoryAgentStore()
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(status=CREDENTIAL_TARGET_MISMATCH, secret=None),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="教我二分查找",
        runtime_kind="native",
        config=_profile().snapshot(),
    )
    class _DummyCallbacks:
        def on_event(self, _draft) -> None:
            pass

        def on_finished(self, _outcome) -> None:
            pass

    with pytest.raises(CredentialUnavailable):
        runtime.start(
            RuntimeStartRequest(
                run_id=run.id,
                config=_profile().snapshot(),
                user_input="教我二分查找",
            ),
            _DummyCallbacks(),
        )
    settled = runs.start_run(run.id, adapter=runtime)
    assert settled.state == "failed"
    assert settled.error_code == "MODEL_NOT_CONFIGURED"


def test_native_runtime_executes_artifact_tool_and_emits_artifact_ready(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    # The artifact is a dispatched write: its row, its receipt and its
    # ``artifact_ready`` event commit in the run's own database, so the run has
    # to live there too (a process-local store would put them in two places).
    store = build_store(db_path)
    ConversationService(store).create(conversation_id="conv-1", title="二分查找")
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    calls = 0

    def handler(_url, _headers, payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert "tools" in payload
            tool_names = [t["function"]["name"] for t in payload["tools"]]
            assert "artifact_create" in tool_names
            # Native note writes are offered as proposals only; the unchanged
            # ``note.link`` declaration stays off because it is unavailable.
            assert "note_create" in tool_names
            assert "note_patch" in tool_names
            assert "note_link" not in tool_names
            # #131: the outgoing request (captured here at the HTTP boundary) must
            # carry the v2 catalog guidance in the system message. This proves the
            # runtime wires the prompt; it does not prove a model obeys it.
            system = payload["messages"][0]
            assert system["role"] == "system"
            assert "Catalog v2" in system["content"]
            for component in ("diagram", "codeTrace", "plot", "bindSliderId"):
                assert component in system["content"]
            assert "不要硬画图" in system["content"]
            return FakeResponse(
                200,
                {
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "artifact_create",
                                            "arguments": json.dumps(
                                                {
                                                    "title": "二分查找边界探测",
                                                    "blocks": [
                                                        {
                                                            "component": "shortAnswer",
                                                            "prompt": "为什么循环条件是 left <= right？",
                                                        }
                                                    ],
                                                },
                                                ensure_ascii=False,
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                },
            )
        return FakeResponse(
            200,
            {
                "usage": {"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "### 诊断判断\n先在左侧卡片用自己的话回答边界条件。",
                        }
                    }
                ],
            },
        )

    http_factory = FakeHttpClientFactory(handler)
    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=http_factory,
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="教我二分查找",
        runtime_kind="native",
        config=_profile().snapshot(),
    )
    runs.start_run(run.id, adapter=runtime)
    settled = _wait_terminal(runs, run.id)

    assert settled.state == "completed"
    assert http_factory.requests[0]["headers"]["Authorization"] == f"Bearer {SECRET}"
    events = store.list_events(run.id, after_seq=0, limit=50)
    event_types = [e.type for e in events]
    assert "artifact_ready" in event_types
    assert "text_delta" in event_types
    ready_event = next(e for e in events if e.type == "artifact_ready")
    artifact_id = str(ready_event.payload["artifactId"])
    stored = artifact_service.get_artifact(artifact_id, db_path=db_path)
    assert stored["title"] == "二分查找边界探测"
    assert stored["document"][0]["id"] == "el_1"
    assert stored["document"][0]["props"]["prompt"] == "为什么循环条件是 left <= right？"


def test_native_runtime_retries_without_tools_on_http_400_and_supports_keyless(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    store = MemoryAgentStore()
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)

    def handler(_url, headers, payload):
        assert "Authorization" not in headers
        if "tools" in payload:
            return FakeResponse(400, {"error": {"message": "tools unsupported"}})
        return FakeResponse(
            200,
            {"choices": [{"message": {"role": "assistant", "content": "无工具降级回答"}}]},
        )

    http_factory = FakeHttpClientFactory(handler)
    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(secret=None),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=http_factory,
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="你好",
        runtime_kind="native",
        # Keyless is legal for a loopback endpoint only (#173); a remote endpoint
        # with no credential reference is refused before the first request.
        config=_profile(
            credential_ref="", base_url="http://127.0.0.1:3425/v1"
        ).snapshot(),
    )
    runs.start_run(run.id, adapter=runtime)
    settled = _wait_terminal(runs, run.id)

    assert settled.state == "completed"
    assert len(http_factory.requests) == 2
    assert "tools" in http_factory.requests[0]["json"]
    assert "tools" not in http_factory.requests[1]["json"]


def test_native_runtime_redacts_secret_on_401(tmp_path: Path) -> None:
    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    store = MemoryAgentStore()
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)

    def handler(_url, _headers, _payload):
        return FakeResponse(
            401,
            {"error": {"code": "invalid_api_key", "message": f"bad key {SECRET}"}},
        )

    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=FakeHttpClientFactory(handler),
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="你好",
        runtime_kind="native",
        config=_profile().snapshot(),
    )
    runs.start_run(run.id, adapter=runtime)
    settled = _wait_terminal(runs, run.id)

    assert settled.state == "failed"
    assert settled.error_code == "AUTH_INVALID"
    assert SECRET not in (settled.error_message or "")
    assert "***" in (settled.error_message or "")


def _terminal_event(store, run_id: str):
    events = store.list_events(run_id, after_seq=0, limit=50)
    return next(event for event in events if event.type == "terminal")


def _run_once_with_handler(
    tmp_path: Path, handler, *, config=None, credentials: FakeCredentials | None = None
):
    """Start one native run against ``handler`` and return (run record, factory)."""

    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    store = MemoryAgentStore()
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    http_factory = FakeHttpClientFactory(handler)
    runtime = NativeOpenAIRuntime(
        providers=credentials or FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=http_factory,
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="你好",
        runtime_kind="native",
        config=config or _profile().snapshot(),
    )
    runs.start_run(run.id, adapter=runtime)
    return _wait_terminal(runs, run.id), store, http_factory


def test_a_remote_endpoint_without_a_credential_fails_before_any_request(
    tmp_path: Path,
) -> None:
    """#173: no stored key + a remote base URL is refused, not sent unauthenticated.

    The failure is a local configuration error, so it carries the existing
    ``MISSING_CREDENTIAL`` provider code (the domain code stays the frozen
    ``MODEL_NOT_CONFIGURED``, the shape the settings page already explains).
    """

    settled, store, http_factory = _run_once_with_handler(
        tmp_path,
        lambda *args: pytest.fail(f"a request was sent without a credential: {args}"),
        config=_profile(
            credential_ref="", base_url="https://api.xiaomimimo.com/v1"
        ).snapshot(),
        credentials=FakeCredentials(secret=None),
    )

    assert http_factory.requests == [], "no HTTP request may be sent without a credential"
    assert settled.state == "failed"
    assert settled.error_code == "MODEL_NOT_CONFIGURED"
    terminal = _terminal_event(store, settled.id)
    assert terminal.payload["providerCode"] == "MISSING_CREDENTIAL"
    message = settled.error_message or ""
    assert "no_credential" in message
    assert "api.xiaomimimo.com" in message


def test_b_401_is_auth_invalid(tmp_path: Path) -> None:
    """#173: a refused key keeps its own code, with the call's context."""

    settled, store, _factory = _run_once_with_handler(
        tmp_path,
        lambda _url, _headers, _payload: FakeResponse(
            401, {"error": {"code": "invalid_api_key", "message": "Invalid API Key"}}
        ),
    )

    assert settled.state == "failed"
    assert settled.error_code == "AUTH_INVALID"
    terminal = _terminal_event(store, settled.id)
    assert terminal.payload["httpStatus"] == 401
    assert terminal.payload["providerCode"] == "invalid_api_key"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # The key was accepted; this model is not available to it.
        ("model deepseek-chat is not enabled for this key", "MODEL_NOT_ENTITLED"),
        # Nothing names the model, so the status alone cannot split it: unchanged.
        ("forbidden", "AUTH_INVALID"),
    ],
)
def test_c_403_naming_the_model_is_model_not_entitled(
    tmp_path: Path, message: str, expected: str
) -> None:
    """#173: 403 + the model id is a model-entitlement failure, not a bad key."""

    settled, store, _factory = _run_once_with_handler(
        tmp_path,
        lambda _url, _headers, _payload: FakeResponse(
            403, {"error": {"code": "forbidden", "message": message}}
        ),
    )

    assert settled.state == "failed"
    assert settled.error_code == expected
    terminal = _terminal_event(store, settled.id)
    assert terminal.payload["httpStatus"] == 403


def test_d_failure_message_names_the_call_and_never_the_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """#173: provider + model + endpoint host, and no credential anywhere."""

    secret = "sk-173-sentinel-do-not-leak"
    userinfo = "api-user-173:hunter2-173"
    query = "api_key=sk-query-173"
    base_url = f"https://{userinfo}@api.example.invalid/v1?{query}"

    with caplog.at_level("DEBUG"):
        settled, _store, _factory = _run_once_with_handler(
            tmp_path,
            lambda _url, _headers, _payload: FakeResponse(
                401,
                {
                    "error": {
                        "code": "invalid_api_key",
                        # The gateway echoing the key must not survive either.
                        "message": f"Invalid API Key {secret}",
                    }
                },
            ),
            config=_profile(base_url=base_url, model_id="mimo-v2.5-pro").snapshot(),
            credentials=FakeCredentials(secret=secret),
        )

    message = settled.error_message or ""
    assert settled.error_code == "AUTH_INVALID"
    # Which call failed: provider, model and endpoint host are all present.
    assert "provider=deepseek/prov-1" in message
    assert "model=mimo-v2.5-pro" in message
    assert "endpoint=api.example.invalid/v1" in message
    # Nothing that could authenticate a caller is in the message...
    for leak in (secret, "hunter2-173", "sk-query-173"):
        assert leak not in message, f"{leak!r} leaked into the failure message"
    # ...nor in any log line captured while the run failed.
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for leak in (secret, "hunter2-173", "sk-query-173"):
        assert leak not in logged, f"{leak!r} leaked into the logs"


def _artifact_document_from_native(
    tmp_path: Path, blocks: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Run the real native tool path once and return the stored artifact document."""

    db_path = tmp_path / "zhifan.sqlite3"
    init_database(db_path)
    # Same reason as above: the write is committed by the dispatch transaction,
    # whose run state is read from this database.
    store = build_store(db_path)
    ConversationService(store).create(conversation_id="conv-1", title="字段兼容")
    catalog = build_default_catalog()
    runs = RunService(store, tool_catalog=catalog)
    calls = 0

    def handler(_url, _headers, _payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            return FakeResponse(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "artifact_create",
                                            "arguments": json.dumps(
                                                {"title": "字段兼容", "blocks": blocks},
                                                ensure_ascii=False,
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return FakeResponse(
            200,
            {"choices": [{"message": {"role": "assistant", "content": "已生成卡片"}}]},
        )

    runtime = NativeOpenAIRuntime(
        providers=FakeCredentials(),
        catalog=catalog,
        context=ToolContext(db_path=db_path),
        http_client=FakeHttpClientFactory(handler),
    )
    run = runs.create_run(
        conversation_id="conv-1",
        user_input="生成对比卡片",
        runtime_kind="native",
        config=_profile().snapshot(),
    )
    runs.start_run(run.id, adapter=runtime)
    settled = _wait_terminal(runs, run.id)
    assert settled.state == "completed", settled.error_message
    events = store.list_events(run.id, after_seq=0, limit=50)
    ready = next(event for event in events if event.type == "artifact_ready")
    stored = artifact_service.get_artifact(
        str(ready.payload["artifactId"]), db_path=db_path
    )
    return stored["document"]


def test_native_runtime_maps_legacy_comparison_and_hint_fields(tmp_path: Path) -> None:
    document = _artifact_document_from_native(
        tmp_path,
        [
            {
                "component": "comparison",
                "leftTitle": "线性",
                "rightTitle": "二分",
                "rows": [{"label": "复杂度", "left": "O(n)", "right": "O(log n)"}],
            },
            {
                "component": "hint",
                "title": "先想区间定义",
                "text": "每次只保留可能包含答案的一半。",
            },
        ],
    )

    comparison = document[0]["props"]
    assert comparison["leftLabel"] == "线性"
    assert comparison["rightLabel"] == "二分"
    assert "leftTitle" not in comparison
    assert "rightTitle" not in comparison

    hint = document[1]["props"]
    assert hint["summary"] == "先想区间定义"
    assert hint["body"] == "每次只保留可能包含答案的一半。"
    assert "title" not in hint
    assert "text" not in hint


def test_native_runtime_prefers_canonical_fields_when_both_are_present(
    tmp_path: Path,
) -> None:
    document = _artifact_document_from_native(
        tmp_path,
        [
            {
                "component": "comparison",
                "leftLabel": "规范左",
                "leftTitle": "旧左",
                "rightLabel": "规范右",
                "rightTitle": "旧右",
                "rows": [{"left": "a", "right": "b"}],
            },
            {
                "component": "slider",
                "title": "旧标题",
                "label": "学习阈值",
                "min": 0,
                "max": 100,
                "step": 5,
                "value": 20,
                "initialValue": 80,
            },
        ],
    )

    comparison = document[0]["props"]
    assert comparison["leftLabel"] == "规范左"
    assert comparison["rightLabel"] == "规范右"
    assert "leftTitle" not in comparison
    assert "rightTitle" not in comparison

    slider = document[1]["props"]
    assert slider["value"] == 20
    assert slider["step"] == 5
    assert "initialValue" not in slider
    assert "title" not in slider


@pytest.mark.parametrize(
    ("slider", "expected_step"),
    [
        ({"label": "进度", "min": 0, "max": 100, "initialValue": 30}, 1.0),
        ({"label": "进度", "min": 0, "max": 10}, 0.1),
        ({"label": "进度", "min": -50, "max": 50, "step": 0}, 1.0),
        ({"label": "进度", "min": 0, "max": 100, "step": -5}, 1.0),
    ],
)
def test_native_runtime_derives_a_usable_slider_step(
    tmp_path: Path, slider: dict[str, object], expected_step: float
) -> None:
    document = _artifact_document_from_native(tmp_path, [{"component": "slider", **slider}])
    props = document[0]["props"]
    assert props["step"] == pytest.approx(expected_step)
    if "initialValue" in slider:
        assert props["value"] == slider["initialValue"]
    assert "initialValue" not in props


def test_native_runtime_uses_slider_title_only_when_label_is_missing(
    tmp_path: Path,
) -> None:
    document = _artifact_document_from_native(
        tmp_path,
        [{"component": "slider", "title": "旧标题", "min": 0, "max": 10}],
    )
    props = document[0]["props"]
    assert props["label"] == "旧标题"
    assert "title" not in props


def test_session_header_is_sent_only_to_gateways_that_route_per_session() -> None:
    """OpenCode Go answers 400 without ``x-opencode-session``.

    The failure only appears at the first real turn (``PROVIDER_UNAVAILABLE`` /
    ``HTTP 400 ... missing x-opencode-session``), so the header rule is pinned
    here rather than discovered again from a user report.
    """

    from app.services.agent.native_runtime import request_headers

    opencode = request_headers(
        base_url="https://opencode.ai/inference/go/openai/v1",
        secret=SECRET,
        conversation_id="conversation-abc",
    )
    assert opencode["x-opencode-session"] == "conversation-abc"

    # The same conversation keeps the same value across turns; a different
    # conversation must not share it, or prompt caching would cross threads.
    other = request_headers(
        base_url="https://opencode.ai/inference/go/openai/v1",
        secret=SECRET,
        conversation_id="conversation-def",
    )
    assert other["x-opencode-session"] != opencode["x-opencode-session"]

    # Unknown x-opencode-* headers must not leak to unrelated gateways.
    plain = request_headers(
        base_url=BASE_URL,
        secret=SECRET,
        conversation_id="conversation-abc",
    )
    assert "x-opencode-session" not in plain


def test_request_identifies_the_client_and_omits_empty_authorization() -> None:
    from app.services.agent.native_runtime import request_headers

    headers = request_headers(base_url=BASE_URL, secret=None, conversation_id=None)
    assert headers["User-Agent"].startswith("zhifan-desktop/")
    assert "python-httpx" not in headers["User-Agent"].lower()
    assert "Authorization" not in headers
    assert "x-opencode-session" not in headers
