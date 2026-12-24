"""DeepSeekClient 测试。

使用 monkeypatch 替换 httpx.Client，不得真实联网。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.services.model_budget import Budget
from app.services.llm_client import (
    DeepSeekClient,
    LLMClientError,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponseError,
    LLMTimeoutError,
    NotConfiguredLLMClient,
)

#: 本次调用用的预算行。适配器只读这一行的值，环境变量不再决定任何预算（#527）。
BUDGET = Budget(action="test", max_tokens=1200, timeout_seconds=30.0)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _ok_response(content: str = "这是回答。") -> httpx.Response:
    """构造一个成功的 DeepSeek API 响应。"""
    body = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": content,
                },
            }
        ],
    }
    return httpx.Response(
        status_code=200,
        json=body,
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )


def _json_response(status_code: int, body: dict) -> httpx.Response:
    """构造指定状态码和 JSON body 的响应。"""
    return httpx.Response(
        status_code=status_code,
        json=body,
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )


def _text_response(status_code: int, text: str) -> httpx.Response:
    """构造纯文本响应。"""
    return httpx.Response(
        status_code=status_code,
        content=text.encode(),
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        headers={"content-type": "text/plain"},
    )


class _FakeClient:
    """替换 httpx.Client 的 fake，返回预设响应。"""

    def __init__(self, response: httpx.Response, **kwargs: Any) -> None:
        self._response = response

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._response


class _RaisingClient:
    """替换 httpx.Client 的 fake，post() 抛出指定异常。"""

    def __init__(self, exc: Exception, **kwargs: Any) -> None:
        self._exc = exc

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        raise self._exc


def test_blank_api_key_in_constructor_raises() -> None:
    with pytest.raises(LLMConfigurationError, match="不能为空"):
        DeepSeekClient(api_key="   ")


def test_defaults_when_only_key_is_supplied() -> None:
    client = DeepSeekClient(api_key="sk-test-not-a-real-key")

    assert client._api_key == "sk-test-not-a-real-key"
    assert client._base_url == "https://api.deepseek.com"
    assert client._model == "deepseek-v4-flash"
    assert client._temperature == pytest.approx(0.2)


class TestAnswerSuccess:
    """answer_with_context 成功场景。"""

    def test_returns_content(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response("测试回答"), **kw),
        )
        client = DeepSeekClient(api_key="sk-test")
        result = client.answer_with_context(
            question="什么是机器学习？", context="some context", budget=BUDGET
        )
        assert result == "测试回答"

    def test_request_url_is_chat_completions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["url"] = url
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)
        assert captured["url"] == "https://api.deepseek.com/chat/completions"

    def test_request_headers_contain_bearer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["headers"] = kwargs.get("headers", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-secret-key")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)
        assert captured["headers"]["Authorization"] == "Bearer sk-secret-key"
        assert captured["headers"]["Content-Type"] == "application/json"

    def test_request_payload_structure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(
            api_key="sk-test",
            model="deepseek-v4-pro",
            temperature=0.5,
        )
        client.answer_with_context(
            question="my question",
            context="my context",
            budget=Budget(action="test", max_tokens=2000, timeout_seconds=30.0),
        )

        payload = captured["json"]
        assert payload["model"] == "deepseek-v4-pro"
        assert payload["temperature"] == pytest.approx(0.5)
        assert payload["max_tokens"] == 2000
        assert payload["stream"] is False
        # thinking 默认不发送（只在显式配置时才包含）
        assert "thinking" not in payload

        messages = payload["messages"]
        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert "my question" in messages[1]["content"]
        assert "my context" in messages[1]["content"]


# ---------------------------------------------------------------------------
# request error 测试
# ---------------------------------------------------------------------------


class TestRequestErrors:
    """请求阶段错误测试。"""

    def test_timeout_raises_request_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _RaisingClient(
                httpx.TimeoutException("timed out"), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMRequestError, match="超时"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_network_error_raises_request_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _RaisingClient(
                httpx.ConnectError("connection refused"), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMRequestError, match="请求异常"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    @pytest.mark.parametrize("status_code", [400, 401, 402, 422, 429, 500, 503])
    def test_http_error_raises_request_error(
        self, monkeypatch: pytest.MonkeyPatch, status_code: int
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(status_code, {"error": "bad"}), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMRequestError, match=str(status_code)):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)


# ---------------------------------------------------------------------------
# response error 测试
# ---------------------------------------------------------------------------


class TestResponseErrors:
    """响应解析错误测试。"""

    def test_non_json_response_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_text_response(200, "not json"), **kw),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="JSON"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_missing_choices_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(200, {}), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="choices"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_empty_choices_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(200, {"choices": []}), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="choices"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_missing_message_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(200, {"choices": [{}]}), **kw
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="message"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_missing_content_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(
                    200, {"choices": [{"message": {"role": "assistant"}}]}
                ),
                **kw,
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="content"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)


def test_not_configured_client_raises_llm_client_error() -> None:
    client = NotConfiguredLLMClient()

    with pytest.raises(LLMClientError, match="LLM 未配置"):
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_none_content_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(
                    200,
                    {
                        "choices": [
                            {"message": {"role": "assistant", "content": None}}
                        ]
                    },
                ),
                **kw,
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="content"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_blank_content_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(
                _json_response(
                    200,
                    {
                        "choices": [
                            {"message": {"role": "assistant", "content": "   "}}
                        ]
                    },
                ),
                **kw,
            ),
        )
        client = DeepSeekClient(api_key="sk-test")
        with pytest.raises(LLMResponseError, match="content"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)


# ---------------------------------------------------------------------------
# 错误信息安全测试
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# thinking / max_completion_tokens 测试
# ---------------------------------------------------------------------------


class TestThinkingAndMaxCompletionTokens:
    """thinking 和 max_completion_tokens 参数测试。"""

    def test_max_completion_tokens_in_payload_when_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(
            api_key="sk-test", max_completion_tokens_key=True
        )
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        payload = captured["json"]
        # 键换了，数字还是动作声明的那一个（#527）
        assert payload["max_completion_tokens"] == BUDGET.max_tokens
        assert "max_tokens" not in payload

    def test_max_completion_tokens_not_in_payload_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert "max_completion_tokens" not in captured["json"]

    def test_thinking_disabled_in_payload_when_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test", thinking="disabled")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert captured["json"]["thinking"] == {"type": "disabled"}

    def test_thinking_not_in_payload_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert "thinking" not in captured["json"]

# ---------------------------------------------------------------------------
# top_p / stream / debug payload 测试
# ---------------------------------------------------------------------------


class TestTopPAndStream:
    """top_p 和 stream 参数测试。"""

    def test_top_p_in_payload_when_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test", top_p=0.95)
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert captured["json"]["top_p"] == pytest.approx(0.95)

    def test_top_p_not_in_payload_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert "top_p" not in captured["json"]

    def test_stream_false_in_payload_when_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test", stream=False)
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert captured["json"]["stream"] is False

    def test_stream_defaults_to_false_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert captured["json"]["stream"] is False

class TestDebugPayload:
    """ZHIFAN_LLM_DEBUG_PAYLOAD 调试输出测试。"""

    def test_debug_payload_does_not_leak_api_key(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_DEBUG_PAYLOAD", "1")
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(api_key="sk-super-secret-key")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        captured = capsys.readouterr().out
        assert "sk-super-secret-key" not in captured
        assert "Bearer" not in captured

    def test_debug_payload_does_not_leak_messages(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_DEBUG_PAYLOAD", "1")
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="secret question", context="secret context", budget=BUDGET)

        captured = capsys.readouterr().out
        assert "secret question" not in captured
        assert "secret context" not in captured

    def test_debug_payload_shows_model(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_DEBUG_PAYLOAD", "1")
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(api_key="sk-test", model="mimo-v2.5")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        captured = capsys.readouterr().out
        assert "mimo-v2.5" in captured

    def test_debug_payload_shows_max_completion_tokens(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_DEBUG_PAYLOAD", "1")
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(
            api_key="sk-test", max_completion_tokens_key=True, thinking="disabled"
        )
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        captured = capsys.readouterr().out
        assert str(BUDGET.max_tokens) in captured
        assert "disabled" in captured
        # max_tokens 不应出现（被 max_completion_tokens 替代）
        assert "has_max_tokens: False" in captured

    def test_debug_payload_not_printed_when_disabled(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.delenv("ZHIFAN_LLM_DEBUG_PAYLOAD", raising=False)
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        captured = capsys.readouterr().out
        assert "llm_payload_debug" not in captured


# ---------------------------------------------------------------------------
# response_format 测试
# ---------------------------------------------------------------------------


class TestResponseFormat:
    """response_format 参数测试。"""

    def _clear_rf_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ZHIFAN_LLM_RESPONSE_FORMAT", raising=False)

    def test_response_format_in_payload_when_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(
            api_key="sk-test", response_format="json_object"
        )
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert captured["json"]["response_format"] == {"type": "json_object"}

    def test_response_format_not_in_payload_when_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _CaptureClient:
            def __init__(self, **kwargs: Any) -> None:
                pass

            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured["json"] = kwargs.get("json", {})
                return _ok_response()

        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", _CaptureClient
        )
        client = DeepSeekClient(api_key="sk-test")
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert "response_format" not in captured["json"]

    def test_debug_payload_shows_response_format(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_DEBUG_PAYLOAD", "1")
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kw: _FakeClient(_ok_response(), **kw),
        )
        client = DeepSeekClient(
            api_key="sk-test", response_format="json_object"
        )
        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        captured = capsys.readouterr().out
        assert "has_response_format: True" in captured
        assert "response_format.type: json_object" in captured


def _sse_response(fragments: list[str], *, content_type: str = "text/event-stream") -> httpx.Response:
    body = "".join(
        f"data: {json.dumps({'choices': [{'delta': {'content': f}}]}, ensure_ascii=False)}\n\n"
        for f in fragments
    ) + "data: [DONE]\n\n"
    return httpx.Response(
        status_code=200,
        content=body.encode("utf-8"),
        headers={"content-type": content_type},
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )


class _StreamingFake:
    """``httpx.Client`` double that serves ``client.stream(...)``.

    Real ``httpx`` returns a context manager whose value is the response, so the
    double keeps that shape rather than handing back a response object directly:
    a mock the real dependency never produces would let a wrong call pass.
    """

    def __init__(self, response: httpx.Response, **kwargs: Any) -> None:
        self._response = response
        self.kwargs = kwargs
        self.streamed: list[dict[str, Any]] = []
        self.posted: list[dict[str, Any]] = []

    def __enter__(self) -> "_StreamingFake":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def stream(self, method: str, url: str, **kwargs: Any) -> "_StreamingFake":
        self.streamed.append({"method": method, "url": url, **kwargs})
        return self

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        self.posted.append({"url": url, **kwargs})
        return self._response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)


class TestStreamingReply:
    """#1230: one request, read as an event stream when the endpoint sends one."""

    def test_an_event_stream_is_accumulated_into_the_reply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _StreamingFake(_sse_response(["二分", "查找", "每次比较中点。"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0001", stream=True)

        text = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert text == "二分查找每次比较中点。"
        assert len(fake.streamed) == 1, "one request, never a probe plus a retry"
        assert fake.posted == []
        assert fake.streamed[0]["json"]["stream"] is True

    def test_an_endpoint_that_ignores_the_flag_is_read_from_the_same_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = httpx.Response(
            status_code=200,
            json={"choices": [{"message": {"content": "普通 JSON 答复"}}]},
            headers={"content-type": "application/json"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        fake = _StreamingFake(response)
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0002", stream=True)

        text = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert text == "普通 JSON 答复"
        assert len(fake.streamed) == 1
        assert fake.posted == [], "no second request to discover the reply's shape"

    def test_a_stream_reporting_a_failure_is_an_http_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = httpx.Response(
            status_code=500,
            content=b'{"error": "boom"}',
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", lambda **kw: _StreamingFake(response)
        )
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0003", stream=True)

        with pytest.raises(LLMRequestError) as excinfo:
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert excinfo.value.http_status == 500
        assert isinstance(excinfo.value, LLMRequestError)

    def test_a_streamed_request_asks_for_usage(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Switching to SSE must not cost the accounting row its token usage."""
        fake = _StreamingFake(_sse_response(["二分查找"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_USE00001", stream=True)

        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert fake.streamed[0]["json"]["stream_options"] == {"include_usage": True}

    def test_a_plain_request_sends_no_stream_options(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        class _Capture(_StreamingFake):
            def post(self, url: str, **kwargs: Any) -> httpx.Response:
                captured.update(kwargs["json"])
                return _ok_response("普通答复")

        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: _Capture(_ok_response()))
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_USE00002", stream=False)

        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert "stream_options" not in captured, "a non-streaming call has no stream"

    def test_the_final_chunk_usage_reaches_the_accounting_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A totals-only final chunk is where an SSE reply reports its usage."""
        body = (
            'data: {"choices": [{"delta": {"content": "二分查找"}}]}\n\n'
            'data: {"choices": [], "usage": {"prompt_tokens": 11, '
            '"completion_tokens": 22, "total_tokens": 33}}\n\n'
            "data: [DONE]\n\n"
        )
        response = httpx.Response(
            status_code=200,
            content=body.encode("utf-8"),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", lambda **kw: _StreamingFake(response)
        )
        settled: list[dict[str, Any]] = []
        client = DeepSeekClient(
            api_key="SI_SECRET_APIKEY_USE00003",
            stream=True,
            on_settled=lambda **kwargs: settled.append(kwargs),
        )

        reply = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert reply == "二分查找"
        assert client.last_response_metadata["tokenUsage"] == {
            "prompt_tokens": 11,
            "completion_tokens": 22,
            "total_tokens": 33,
        }
        assert settled[0]["usage"]["completion_tokens"] == 22

    def test_a_refused_stream_is_one_failed_request_not_a_second_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refusal is the answer: no second POST, no silent non-streaming resend."""
        refusal = httpx.Response(
            status_code=400,
            content=b'{"error": "stream unsupported"}',
            headers={"content-type": "application/json"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        fake = _StreamingFake(refusal)
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0004", stream=True)

        with pytest.raises(LLMRequestError) as excinfo:
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert excinfo.value.http_status == 400
        assert len(fake.streamed) == 1
        assert fake.posted == [], "one action is one completion, never a hidden retry"

    def test_fragments_are_joined_across_chunk_boundaries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fragment may split a JSON token; only the joined text is meaningful."""
        text = '{"title": "二分", "summaryMarkdown": "## 边界\\n\\n取中点比较。"}'
        chunks = [text[:7], text[7:23], text[23:24], text[24:40], text[40:]]
        fake = _StreamingFake(_sse_response(chunks))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_GB7T2K3M", stream=True)

        reply = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert reply == text
        assert json.loads(reply)["title"] == "二分"

    def test_every_fragment_reaches_the_caller_sink_in_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The sink is the caller's: text only, in arrival order, once per fragment."""
        seen: list[str] = []
        fake = _StreamingFake(_sse_response(["二分", "查找", "每次比较中点。"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(
            api_key="SI_SECRET_APIKEY_TC9WQ0LD",
            stream=True,
            on_fragment=seen.append,
        )

        client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert seen == ["二分", "查找", "每次比较中点。"]

    def test_a_sink_that_raises_cannot_change_the_reply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Preview bookkeeping is the caller's problem; the reply is not its hostage."""
        def sink(_fragment: str) -> None:
            raise RuntimeError("caller bookkeeping failed")

        fake = _StreamingFake(_sse_response(["二分", "查找"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(
            api_key="SI_SECRET_APIKEY_M2X8H5RF", stream=True, on_fragment=sink
        )

        reply = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert reply == "二分查找"

    def test_a_stream_cut_off_before_it_finishes_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Half a reply is not a reply, even when the half is well-formed text."""
        body = (
            'data: {"choices": [{"delta": {"content": "{\\"title\\": \\"二分"}}]}\n\n'
        )
        response = httpx.Response(
            status_code=200,
            content=body.encode("utf-8"),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        fake = _StreamingFake(response)
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_H6V1PN4S", stream=True)

        with pytest.raises(LLMResponseError) as excinfo:
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert excinfo.value.rule == "stream_interrupted"
        assert len(fake.streamed) == 1

    def test_a_stream_that_ends_on_a_finish_reason_is_finished(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``[DONE]`` is not guaranteed; a declared finish reason also ends a reply."""
        body = (
            'data: {"choices": [{"delta": {"content": "二分查找"}, '
            '"finish_reason": "stop"}]}\n\n'
        )
        response = httpx.Response(
            status_code=200,
            content=body.encode("utf-8"),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", lambda **kw: _StreamingFake(response)
        )
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_YW3J9E7A", stream=True)

        reply = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert reply == "二分查找"

    def test_a_timeout_while_streaming_is_the_budget_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The action's registered timeout bounds the stream, not a second one."""
        timeouts: list[float] = []

        class _Slow(_StreamingFake):
            def stream(self, method: str, url: str, **kwargs: Any) -> "_Slow":
                raise httpx.ReadTimeout("too slow", request=None)

        def factory(**kwargs: Any) -> _StreamingFake:
            timeouts.append(kwargs["timeout"].read)
            return _Slow(_sse_response(["二分"]))

        monkeypatch.setattr("app.services.llm_client.httpx.Client", factory)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_KD8R2B6X", stream=True)

        with pytest.raises(LLMTimeoutError):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert timeouts == [BUDGET.timeout_seconds]

    @pytest.mark.parametrize("stream", [False, True])
    @pytest.mark.parametrize("content", ["", '{"items":[', '{"items":[]}'])
    def test_length_never_returns_a_partial_answer(self, stream: bool, content: str) -> None:
        calls = []

        def respond(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            choice = {"finish_reason": "length", "delta" if stream else "message": {"content": content}}
            body = {"choices": [choice], "usage": {"completion_tokens": 4000}}
            if stream:
                return httpx.Response(
                    200, text=f"data: {json.dumps(body)}\n\ndata: [DONE]\n\n",
                    headers={"content-type": "text/event-stream"},
                )
            return httpx.Response(200, json=body)

        client = DeepSeekClient(
            api_key="test", stream=stream,
            http_client_factory=lambda **kw: httpx.Client(transport=httpx.MockTransport(respond), **kw),
        )
        with pytest.raises(LLMResponseError, match="finish_reason=length"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)
        assert len(calls) == 1
        assert client.last_response_metadata["finishReason"] == "length"

    def test_an_empty_stream_reports_the_provider_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        body = (
            'data: {"choices": [{"delta": {}, "finish_reason": "length"}]}\n\n'
            "data: [DONE]\n\n"
        )
        response = httpx.Response(
            status_code=200,
            content=body.encode("utf-8"),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
        )
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client", lambda **kw: _StreamingFake(response)
        )
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0005", stream=True)

        with pytest.raises(LLMResponseError, match="finish_reason=length"):
            client.answer_with_context(question="Q", context="C", budget=BUDGET)

    def test_each_call_resets_the_accumulator_before_it_sends(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One client, two calls: the second reply must not read on the first's.

        The explainer retries inside one session with the same client, and the two
        replies answer different questions. The reset is the client's job, not the
        caller's, so the sink is emptied before anything is sent.
        """
        events: list[str] = []

        class _Sink:
            def reset(self) -> None:
                events.append("reset")

            def __call__(self, fragment: str) -> None:
                events.append(fragment)

        fake = _StreamingFake(_sse_response(["二分查找"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        sink = _Sink()
        client = DeepSeekClient(
            api_key="SI_SECRET_APIKEY_RST00001",
            stream=True,
            on_fragment=sink,
            on_reply_start=sink.reset,
        )

        client.answer_with_context(question="Q1", context="C", budget=BUDGET)
        client.answer_with_context(question="Q2", context="C", budget=BUDGET)

        assert events == ["reset", "二分查找", "reset", "二分查找"], (
            "every call resets before its own fragments arrive"
        )

    def test_a_broken_reset_cannot_stop_the_reply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def reset() -> None:
            raise RuntimeError("caller bookkeeping failed")

        fake = _StreamingFake(_sse_response(["二分查找"]))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(
            api_key="SI_SECRET_APIKEY_RST00002", stream=True, on_reply_start=reset
        )

        reply = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert reply == "二分查找"

    def test_a_declared_non_streaming_client_still_sends_one_plain_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _StreamingFake(_ok_response("普通答复"))
        monkeypatch.setattr("app.services.llm_client.httpx.Client", lambda **kw: fake)
        client = DeepSeekClient(api_key="SI_SECRET_APIKEY_STRM0006", stream=False)

        text = client.answer_with_context(question="Q", context="C", budget=BUDGET)

        assert text == "普通答复"
        assert fake.streamed == []
        assert len(fake.posted) == 1
        assert fake.posted[0]["json"]["stream"] is False
