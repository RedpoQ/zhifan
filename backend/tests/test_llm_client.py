"""DeepSeekClient 测试。

使用 monkeypatch 替换 httpx.Client，不得真实联网。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.services.llm_client import (
    DeepSeekClient,
    LLMClientError,
    create_llm_client_from_env,
    env_with_fallback,
    is_llm_enabled_from_env,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponseError,
    NotConfiguredLLMClient,
)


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


# ---------------------------------------------------------------------------
# from_env 测试
# ---------------------------------------------------------------------------


class TestFromEnv:
    """from_env 环境变量读取测试。"""

    def test_missing_api_key_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        with pytest.raises(LLMConfigurationError, match="DEEPSEEK_API_KEY"):
            DeepSeekClient.from_env()

    def test_empty_api_key_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "   ")
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        with pytest.raises(LLMConfigurationError, match="DEEPSEEK_API_KEY"):
            DeepSeekClient.from_env()

    def test_blank_api_key_in_constructor_raises(self) -> None:
        with pytest.raises(LLMConfigurationError, match="API Key"):
            DeepSeekClient(api_key="   ")

    def test_defaults_when_only_key_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
        monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
        monkeypatch.delenv("DEEPSEEK_TIMEOUT_SECONDS", raising=False)
        monkeypatch.delenv("DEEPSEEK_MAX_TOKENS", raising=False)
        monkeypatch.delenv("DEEPSEEK_TEMPERATURE", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_BASE_URL", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_MODEL", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_TIMEOUT_SECONDS", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_MAX_TOKENS", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_TEMPERATURE", raising=False)

        client = DeepSeekClient.from_env()
        assert client._api_key == "sk-test"
        assert client._base_url == "https://api.deepseek.com"
        assert client._model == "deepseek-v4-flash"
        assert client._timeout_seconds == 30
        assert client._max_tokens == 1200
        assert client._temperature == pytest.approx(0.2)

    def test_custom_env_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-custom")
        monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://custom.api.com/v1")
        monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
        monkeypatch.setenv("DEEPSEEK_TIMEOUT_SECONDS", "60")
        monkeypatch.setenv("DEEPSEEK_MAX_TOKENS", "2000")
        monkeypatch.setenv("DEEPSEEK_TEMPERATURE", "0.5")

        client = DeepSeekClient.from_env()
        assert client._api_key == "sk-custom"
        assert client._base_url == "https://custom.api.com/v1"
        assert client._model == "deepseek-v4-pro"
        assert client._timeout_seconds == 60
        assert client._max_tokens == 2000
        assert client._temperature == pytest.approx(0.5)

    @pytest.mark.parametrize(
        ("var_name", "raw_value"),
        [
            ("DEEPSEEK_TIMEOUT_SECONDS", "abc"),
            ("DEEPSEEK_MAX_TOKENS", "abc"),
            ("DEEPSEEK_TEMPERATURE", "abc"),
        ],
    )
    def test_invalid_numeric_env_vars_raise_configuration_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        var_name: str,
        raw_value: str,
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.setenv(var_name, raw_value)

        with pytest.raises(LLMConfigurationError, match=var_name):
            DeepSeekClient.from_env()

    @pytest.mark.parametrize(
        ("var_name", "raw_value"),
        [
            ("DEEPSEEK_TIMEOUT_SECONDS", "0"),
            ("DEEPSEEK_MAX_TOKENS", "0"),
            ("DEEPSEEK_TEMPERATURE", "-1"),
        ],
    )
    def test_out_of_range_env_vars_raise_configuration_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        var_name: str,
        raw_value: str,
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.setenv(var_name, raw_value)

        with pytest.raises(LLMConfigurationError, match=var_name):
            DeepSeekClient.from_env()


class TestEnvWithFallback:
    """env_with_fallback 辅助函数测试。"""

    def test_returns_first_non_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VAR_A", "alpha")
        monkeypatch.setenv("VAR_B", "beta")
        assert env_with_fallback("VAR_A", "VAR_B") == "alpha"

    def test_skips_empty_and_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("VAR_A", raising=False)
        monkeypatch.setenv("VAR_B", "beta")
        assert env_with_fallback("VAR_A", "VAR_B") == "beta"

    def test_returns_default_when_all_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("VAR_A", raising=False)
        monkeypatch.delenv("VAR_B", raising=False)
        assert env_with_fallback("VAR_A", "VAR_B", default="fallback") == "fallback"

    def test_skips_whitespace_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VAR_A", "   ")
        monkeypatch.setenv("VAR_B", "beta")
        assert env_with_fallback("VAR_A", "VAR_B") == "beta"


class TestZhifanLlmFallback:
    """ZHIFAN_LLM_* 环境变量回退测试。"""

    def test_from_env_uses_zhifan_api_key_when_deepseek_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_API_KEY", "sk-zhifan")
        monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_BASE_URL", raising=False)
        monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_MODEL", raising=False)

        client = DeepSeekClient.from_env()
        assert client._api_key == "sk-zhifan"

    def test_from_env_uses_zhifan_base_url_when_deepseek_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_BASE_URL", "https://mimo.example.com/v1")

        client = DeepSeekClient.from_env()
        assert client._base_url == "https://mimo.example.com/v1"

    def test_from_env_uses_zhifan_model_when_deepseek_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_MODEL", "mimo-7b")

        client = DeepSeekClient.from_env()
        assert client._model == "mimo-7b"

    def test_from_env_deepseek_takes_priority_over_zhifan(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
        monkeypatch.setenv("ZHIFAN_LLM_API_KEY", "sk-zhifan")
        monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://deepseek.api.com")
        monkeypatch.setenv("ZHIFAN_LLM_BASE_URL", "https://zhifan.api.com")
        monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-model")
        monkeypatch.setenv("ZHIFAN_LLM_MODEL", "zhifan-model")

        client = DeepSeekClient.from_env()
        assert client._api_key == "sk-deepseek"
        assert client._base_url == "https://deepseek.api.com"
        assert client._model == "deepseek-model"

    def test_from_env_raises_when_both_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        with pytest.raises(LLMConfigurationError, match="ZHIFAN_LLM_API_KEY"):
            DeepSeekClient.from_env()

    def test_create_client_from_env_uses_zhifan_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_API_KEY", "sk-zhifan")

        availability = create_llm_client_from_env()
        assert availability.status == "configured"
        assert isinstance(availability.client, DeepSeekClient)

    def test_create_client_from_env_missing_both_returns_not_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)

        availability = create_llm_client_from_env()
        assert availability.status == "missing_api_key"
        assert isinstance(availability.client, NotConfiguredLLMClient)

    def _clear_all_numeric_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """清除所有数字型环境变量，避免跨测试污染。"""
        for name in (
            "DEEPSEEK_TIMEOUT_SECONDS",
            "DEEPSEEK_MAX_TOKENS",
            "DEEPSEEK_TEMPERATURE",
            "ZHIFAN_LLM_TIMEOUT_SECONDS",
            "ZHIFAN_LLM_MAX_TOKENS",
            "ZHIFAN_LLM_TEMPERATURE",
            "ZHIFAN_LLM_MAX_COMPLETION_TOKENS",
            "ZHIFAN_LLM_THINKING",
            "ZHIFAN_LLM_TOP_P",
            "ZHIFAN_LLM_STREAM",
            "ZHIFAN_LLM_DEBUG_PAYLOAD",
            "ZHIFAN_LLM_RESPONSE_FORMAT",
        ):
            monkeypatch.delenv(name, raising=False)

    def test_from_env_uses_zhifan_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_TIMEOUT_SECONDS", "90")

        client = DeepSeekClient.from_env()
        assert client._timeout_seconds == 90

    def test_from_env_uses_zhifan_max_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_MAX_TOKENS", "4000")

        client = DeepSeekClient.from_env()
        assert client._max_tokens == 4000

    def test_from_env_uses_zhifan_temperature(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_TEMPERATURE", "0.7")

        client = DeepSeekClient.from_env()
        assert client._temperature == pytest.approx(0.7)

    def test_from_env_deepseek_timeout_priority(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("DEEPSEEK_TIMEOUT_SECONDS", "45")
        monkeypatch.setenv("ZHIFAN_LLM_TIMEOUT_SECONDS", "90")

        client = DeepSeekClient.from_env()
        assert client._timeout_seconds == 45

    def test_from_env_deepseek_max_tokens_priority(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("DEEPSEEK_MAX_TOKENS", "2000")
        monkeypatch.setenv("ZHIFAN_LLM_MAX_TOKENS", "4000")

        client = DeepSeekClient.from_env()
        assert client._max_tokens == 2000

    def test_from_env_deepseek_temperature_priority(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)
        monkeypatch.setenv("DEEPSEEK_TEMPERATURE", "0.3")
        monkeypatch.setenv("ZHIFAN_LLM_TEMPERATURE", "0.7")

        client = DeepSeekClient.from_env()
        assert client._temperature == pytest.approx(0.3)

    def test_from_env_numeric_defaults_when_neither_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_all_numeric_env(monkeypatch)

        client = DeepSeekClient.from_env()
        assert client._timeout_seconds == 30
        assert client._max_tokens == 1200
        assert client._temperature == pytest.approx(0.2)


class TestLLMEnabledControl:
    """LLM 启用与配置选择测试。"""

    @pytest.mark.parametrize("raw_value", ["false", "0", "off", "no"])
    def test_disabled_values_return_false(
        self,
        monkeypatch: pytest.MonkeyPatch,
        raw_value: str,
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_ENABLED", raw_value)

        assert is_llm_enabled_from_env() is False

    def test_default_enabled_when_env_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ZHIFAN_LLM_ENABLED", raising=False)

        assert is_llm_enabled_from_env() is True

    def test_create_llm_client_from_env_returns_not_configured_when_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "false")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

        availability = create_llm_client_from_env()

        assert availability.status == "disabled"
        assert availability.enabled is False
        assert availability.configured is False
        assert isinstance(availability.client, NotConfiguredLLMClient)

    def test_create_llm_client_from_env_returns_not_configured_when_key_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ZHIFAN_LLM_ENABLED", raising=False)
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)

        availability = create_llm_client_from_env()

        assert availability.status == "missing_api_key"
        assert availability.enabled is True
        assert availability.configured is False
        assert isinstance(availability.client, NotConfiguredLLMClient)

    def test_create_llm_client_from_env_returns_deepseek_when_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "true")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
        monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
        monkeypatch.delenv("DEEPSEEK_TIMEOUT_SECONDS", raising=False)
        monkeypatch.delenv("DEEPSEEK_MAX_TOKENS", raising=False)
        monkeypatch.delenv("DEEPSEEK_TEMPERATURE", raising=False)

        availability = create_llm_client_from_env()

        assert availability.status == "configured"
        assert availability.enabled is True
        assert availability.configured is True
        assert isinstance(availability.client, DeepSeekClient)


# ---------------------------------------------------------------------------
# answer_with_context 成功测试
# ---------------------------------------------------------------------------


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
            question="什么是机器学习？", context="some context"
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
        client.answer_with_context(question="Q", context="C")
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
        client.answer_with_context(question="Q", context="C")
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
            max_tokens=2000,
        )
        client.answer_with_context(question="my question", context="my context")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")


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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")


def test_not_configured_client_raises_llm_client_error() -> None:
    client = NotConfiguredLLMClient()

    with pytest.raises(LLMClientError, match="LLM 未配置"):
        client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")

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
            client.answer_with_context(question="Q", context="C")


# ---------------------------------------------------------------------------
# 错误信息安全测试
# ---------------------------------------------------------------------------


class TestErrorMessagesSecurity:
    """验证错误信息不泄露 API Key。"""

    def test_config_error_does_not_leak_api_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        with pytest.raises(LLMConfigurationError) as exc_info:
            DeepSeekClient.from_env()
        assert "sk-" not in str(exc_info.value)

    def test_config_error_does_not_contain_key_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """配置错误信息只提变量名，不包含具体 key 值。"""
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
        with pytest.raises(LLMConfigurationError) as exc_info:
            DeepSeekClient.from_env()
        error_text = str(exc_info.value)
        # 只检查变量名出现，不检查具体 key
        assert "DEEPSEEK_API_KEY" in error_text
        assert "ZHIFAN_LLM_API_KEY" in error_text


# ---------------------------------------------------------------------------
# thinking / max_completion_tokens 测试
# ---------------------------------------------------------------------------


class TestThinkingAndMaxCompletionTokens:
    """thinking 和 max_completion_tokens 参数测试。"""

    def _clear_thinking_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ZHIFAN_LLM_MAX_COMPLETION_TOKENS", raising=False)
        monkeypatch.delenv("ZHIFAN_LLM_THINKING", raising=False)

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
            api_key="sk-test", max_completion_tokens=4096
        )
        client.answer_with_context(question="Q", context="C")

        payload = captured["json"]
        assert payload["max_completion_tokens"] == 4096
        # max_completion_tokens 设置时不发送 max_tokens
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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

        assert "thinking" not in captured["json"]

    def test_from_env_reads_max_completion_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_MAX_COMPLETION_TOKENS", "4096")

        client = DeepSeekClient.from_env()
        assert client._max_completion_tokens == 4096

    def test_from_env_reads_thinking_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_THINKING", "disabled")

        client = DeepSeekClient.from_env()
        assert client._thinking == "disabled"

    def test_from_env_max_completion_tokens_none_when_not_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)

        client = DeepSeekClient.from_env()
        assert client._max_completion_tokens is None

    def test_from_env_thinking_none_when_not_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)

        client = DeepSeekClient.from_env()
        assert client._thinking is None

    def test_from_env_invalid_thinking_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_THINKING", "invalid_value")

        with pytest.raises(LLMConfigurationError, match="ZHIFAN_LLM_THINKING"):
            DeepSeekClient.from_env()

    def test_from_env_invalid_max_completion_tokens_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_thinking_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_MAX_COMPLETION_TOKENS", "abc")

        with pytest.raises(
            LLMConfigurationError, match="ZHIFAN_LLM_MAX_COMPLETION_TOKENS"
        ):
            DeepSeekClient.from_env()

    def test_max_completion_tokens_excludes_max_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """max_completion_tokens 设置时，max_tokens 不进入 payload。"""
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
            max_tokens=1200,
            max_completion_tokens=4096,
        )
        client.answer_with_context(question="Q", context="C")

        payload = captured["json"]
        assert payload["max_completion_tokens"] == 4096
        assert "max_tokens" not in payload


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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

        assert captured["json"]["stream"] is False

    def test_from_env_reads_top_p(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_TOP_P", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_TOP_P", "0.95")

        client = DeepSeekClient.from_env()
        assert client._top_p == pytest.approx(0.95)

    def test_from_env_top_p_none_when_not_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_TOP_P", raising=False)

        client = DeepSeekClient.from_env()
        assert client._top_p is None

    def test_from_env_reads_stream_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_STREAM", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_STREAM", "false")

        client = DeepSeekClient.from_env()
        assert client._stream is False

    def test_from_env_reads_stream_true(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_STREAM", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_STREAM", "true")

        client = DeepSeekClient.from_env()
        assert client._stream is True

    def test_from_env_stream_none_when_not_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_STREAM", raising=False)

        client = DeepSeekClient.from_env()
        assert client._stream is None

    def test_from_env_invalid_stream_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        monkeypatch.delenv("ZHIFAN_LLM_STREAM", raising=False)
        monkeypatch.setenv("ZHIFAN_LLM_STREAM", "yes")

        with pytest.raises(LLMConfigurationError, match="ZHIFAN_LLM_STREAM"):
            DeepSeekClient.from_env()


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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="secret question", context="secret context")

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
        client.answer_with_context(question="Q", context="C")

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
            api_key="sk-test", max_completion_tokens=4096, thinking="disabled"
        )
        client.answer_with_context(question="Q", context="C")

        captured = capsys.readouterr().out
        assert "4096" in captured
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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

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
        client.answer_with_context(question="Q", context="C")

        assert "response_format" not in captured["json"]

    def test_from_env_reads_response_format_json_object(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_rf_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_RESPONSE_FORMAT", "json_object")

        client = DeepSeekClient.from_env()
        assert client._response_format == "json_object"

    def test_from_env_response_format_none_when_not_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_rf_env(monkeypatch)

        client = DeepSeekClient.from_env()
        assert client._response_format is None

    def test_from_env_invalid_response_format_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
        self._clear_rf_env(monkeypatch)
        monkeypatch.setenv("ZHIFAN_LLM_RESPONSE_FORMAT", "xml")

        with pytest.raises(
            LLMConfigurationError, match="ZHIFAN_LLM_RESPONSE_FORMAT"
        ):
            DeepSeekClient.from_env()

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
        client.answer_with_context(question="Q", context="C")

        captured = capsys.readouterr().out
        assert "has_response_format: True" in captured
        assert "response_format.type: json_object" in captured
