"""One structured record per failed direct model call (#524 F2).

A direct call (question generation, commentary, explainer, probe, Q&A) used to
fail into nothing: ``finish_reason``, elapsed time and ``usage`` lived in process
memory, ``provider_calls`` only ever had Agent-run rows, and the learner got a
502 with one generic sentence. These tests drive the real client through a fake
transport — the provider is never contacted — and assert the record the operator
can actually read.

Nothing secret may ride along: no prompt text, no reply text, no credential.
"""

from __future__ import annotations

import logging
import re

import httpx
import pytest

from app.services.llm_client import (
    DeepSeekClient,
    LLMResponseError,
    LLMTimeoutError,
)
from app.services import model_budget

PROMPT_MARKER = "单元测试用的题干标记-PROMPT"
CONTEXT_MARKER = "单元测试用的资料标记-CONTEXT"
KEY_MARKER = "sk-test-key-marker"
REPLY_MARKER = "单元测试用的响应标记-REPLY"


def _client(response: httpx.Response | Exception) -> DeepSeekClient:
    return DeepSeekClient(api_key=KEY_MARKER, model="deepseek-v4-flash")


class _FakeTransport:
    """Stands in for ``httpx.Client``; never opens a socket."""

    def __init__(self, result: httpx.Response | Exception, **_: object) -> None:
        self._result = result

    def post(self, url: str, **_: object) -> httpx.Response:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result

    def __enter__(self) -> _FakeTransport:
        return self

    def __exit__(self, *_: object) -> bool:
        return False


def _response(status_code: int, body: dict) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json=body,
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )


def _truncated_reply() -> httpx.Response:
    """The #522 shape: the budget ran out before any content was emitted."""

    return _response(
        200,
        {
            "model": "deepseek-v4-flash",
            "choices": [
                {"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}
            ],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 8000, "total_tokens": 9200},
        },
    )


def _record(caplog: pytest.LogCaptureFixture) -> str:
    records = [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.services.model_call_record"
        and "status=" in record.getMessage()
    ]
    assert len(records) == 1, records
    return records[0]


def _fields(record: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", record))


def _call(client: DeepSeekClient, budget=model_budget.QUESTION_GENERATION) -> None:
    with pytest.raises(LLMResponseError):
        client.answer_with_context(
            question=PROMPT_MARKER, context=CONTEXT_MARKER, budget=budget
        )


def test_truncated_reply_leaves_one_record(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = _client(_truncated_reply())
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client", lambda **kwargs: _FakeTransport(
            _truncated_reply(), **kwargs
        )
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        _call(client)

    fields = _fields(_record(caplog))
    assert fields["status"] == "error"
    # 入口: the action that made the call owns the name, not a second vocabulary.
    assert fields["entry"] == "question_generation"
    assert fields["model_id"] == "deepseek-v4-flash"
    assert fields["finish_reason"] == "length"
    # 解析错误位置: which part of the reply failed, so a 502 is diagnosable.
    assert fields["position"] == "choices[0].message.content"
    assert fields["reason"] == "LLMResponseError"
    # 耗时
    assert fields["elapsed_ms"].isdigit()
    # usage, named after provider_calls's own columns.
    assert fields["usage_source"] == "provider"
    assert fields["prompt_tokens"] == "1200"
    assert fields["completion_tokens"] == "8000"
    assert fields["total_tokens"] == "9200"


def test_record_carries_no_prompt_no_reply_no_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(_truncated_reply(), **kwargs),
    )
    client = _client(_truncated_reply())

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        _call(client)
        failing = caplog.text
        # A non-JSON body carries provider text; it must not reach the record.
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kwargs: _FakeTransport(
                httpx.Response(
                    status_code=200,
                    content=REPLY_MARKER.encode(),
                    headers={"content-type": "text/plain"},
                    request=httpx.Request(
                        "POST", "https://api.deepseek.com/chat/completions"
                    ),
                ),
                **kwargs,
            ),
        )
        with pytest.raises(LLMResponseError):
            client.answer_with_context(
                question=PROMPT_MARKER, context=CONTEXT_MARKER,
                budget=model_budget.QUESTION_GENERATION,
            )

    everything = caplog.text
    assert PROMPT_MARKER not in everything
    assert CONTEXT_MARKER not in everything
    assert KEY_MARKER not in everything
    assert REPLY_MARKER not in everything
    assert "status=error" in failing


def test_provider_refusal_records_http_status(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A 502 from the gateway used to arrive as one sentence with no cause."""

    refusal = _response(502, {"error": {"message": REPLY_MARKER}})
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(refusal, **kwargs),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        with pytest.raises(Exception):  # noqa: B017 - the client's own error type
            DeepSeekClient(
                api_key=KEY_MARKER, model="deepseek-v4-flash"
            ).answer_with_context(
                question=PROMPT_MARKER,
                context=CONTEXT_MARKER,
                budget=model_budget.RESPONSE_COMMENTARY,
            )

    fields = _fields(_record(caplog))
    assert fields["entry"] == "response_commentary"
    assert fields["status"] == "error"
    assert fields["http_status"] == "502"
    assert fields["position"] == "http"
    assert fields["finish_reason"] == "-"
    assert fields["usage_source"] == "unknown"
    assert REPLY_MARKER not in caplog.text


def test_timeout_is_recorded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(
            httpx.TimeoutException("timed out"), **kwargs
        ),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        with pytest.raises(LLMTimeoutError):
            DeepSeekClient(
                api_key=KEY_MARKER, model="deepseek-v4-flash"
            ).answer_with_context(
                question=PROMPT_MARKER,
                context=CONTEXT_MARKER,
                budget=model_budget.EXPLAINER,
            )

    fields = _fields(_record(caplog))
    assert fields["entry"] == "explainer"
    assert fields["reason"] == "LLMTimeoutError"
    assert fields["position"] == "request"
    assert fields["http_status"] == "-"


# ---------------------------------------------------------------------------
# the provider probe ("test connection") leaves the same record
# ---------------------------------------------------------------------------


class _ProbeTransport:
    """``/models`` answers, ``chat/completions`` refuses with 401."""

    def __init__(self, *_: object, **__: object) -> None:
        pass

    def __enter__(self) -> "_ProbeTransport":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def get(self, url: str, **_: object) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            json={"data": [{"id": "deepseek-v4-flash"}]},
            request=httpx.Request("GET", url),
        )

    def post(self, url: str, *, json: object = None, **_: object) -> httpx.Response:
        return httpx.Response(
            status_code=401,
            json={"error": {"message": REPLY_MARKER}},
            request=httpx.Request("POST", url, json=json),
        )


def test_probe_refusal_is_recorded(caplog: pytest.LogCaptureFixture) -> None:
    from datetime import UTC, datetime

    from app.services.agent.provider_probe import probe_connection
    from app.services.agent.provider_service import (
        AUTH_STATUS_READY,
        CREDENTIAL_OK,
        CredentialResolution,
        ProviderAuthReadiness,
        ProviderConfig,
        ProviderModel,
    )

    now = datetime.now(UTC)
    model = ProviderModel(id="deepseek-v4-flash", name="flash")
    config = ProviderConfig(
        id="p1",
        name="p1",
        kind="remote",
        protocol="openai-compatible",
        base_url="https://api.deepseek.com",
        credential_ref="secret://p1",
        models=(model,),
        current_model_id=model.id,
        created_at=now,
        updated_at=now,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        probe = probe_connection(
            config=config,
            resolution=CredentialResolution(CREDENTIAL_OK, secret=KEY_MARKER),
            readiness=ProviderAuthReadiness(
                auth_mode="api_key",
                auth_status=AUTH_STATUS_READY,
                credential_configured=True,
                credential_readable=True,
            ),
            delivery="sent",
            http_client=_ProbeTransport,
            clock=lambda: now,
            verify_chat=True,
        )

    assert probe.chat_verified is False
    assert probe.chat_http_status == 401
    fields = _fields(_record(caplog))
    assert fields["entry"] == "chat_probe"
    assert fields["model_id"] == "deepseek-v4-flash"
    assert fields["http_status"] == "401"
    assert fields["position"] == "http"
    assert fields["finish_reason"] == "-"
    assert fields["usage_source"] == "unknown"
    assert KEY_MARKER not in caplog.text
    assert REPLY_MARKER not in caplog.text
