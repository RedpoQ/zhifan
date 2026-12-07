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
