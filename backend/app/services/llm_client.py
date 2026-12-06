"""LLM 客户端协议与 DeepSeek 实现。

保留 LLMClient Protocol / LLMClientError / NotConfiguredLLMClient。
新增 DeepSeekClient 及细分错误类型。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import httpx

from app.services.provider_headers import request_headers


# ---------------------------------------------------------------------------
# 错误层级
# ---------------------------------------------------------------------------


class LLMClientError(Exception):
    """LLM 客户端调用失败时抛出。"""


class LLMConfigurationError(LLMClientError):
    """配置错误（如缺少 API Key）。"""


class LLMRequestError(LLMClientError):
    """请求阶段错误（timeout / network / HTTP 4xx/5xx）。"""


class LLMTimeoutError(LLMRequestError):
    """Provider request timed out."""


class LLMResponseError(LLMClientError):
    """响应解析错误（非 JSON / 字段缺失）。"""


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class LLMClient(Protocol):
    """最小 LLM 客户端协议。"""

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        """基于上下文回答问题，返回回答文本。

        Raises:
            LLMClientError: 调用失败时抛出。
        """
        ...


# ---------------------------------------------------------------------------
# NotConfiguredLLMClient
# ---------------------------------------------------------------------------


class NotConfiguredLLMClient:
    """未配置的 LLM 客户端，调用时抛出 LLMClientError。"""

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        raise LLMClientError(
            "LLM 未配置。请在设置中填写 DeepSeek API Key 后重试。"
        )


@dataclass(frozen=True, slots=True)
class LLMClientAvailability:
    """环境变量解析后的 LLM 可用性结果。"""

    client: LLMClient
    enabled: bool
    configured: bool
    status: str


# ---------------------------------------------------------------------------
# DeepSeekClient
# ---------------------------------------------------------------------------

_DEFAULT_BASE_URL = "https://api.deepseek.com"
_DEFAULT_MODEL = "deepseek-v4-flash"
_DEFAULT_TIMEOUT_SECONDS = 30
_DEFAULT_MAX_TOKENS = 1200
_DEFAULT_TEMPERATURE = 0.2
_DISABLED_LLM_VALUES = {"0", "false", "off", "no"}
_VALID_THINKING_VALUES = {"disabled", "enabled", "auto"}
_VALID_RESPONSE_FORMATS = {"json_object"}

_SYSTEM_MESSAGE = (
    "你是一个基于资料片段回答问题的学习助手。"
    "只能根据用户提供的资料片段回答问题。"
    "如果资料中没有足够依据，请明确说明「资料中没有足够依据」。"
    "不要编造内容，不要使用资料之外的知识。"
)

_USER_TEMPLATE = (
    "以下是相关资料片段：\n\n"
    "{context}\n\n"
    "请根据以上资料回答下面的问题。\n\n"
    "问题：{question}\n\n"
    "要求：回答简洁准确，直接引用资料中的关键内容。"
)


def _parse_positive_int_env(var_name: str, raw_value: str) -> int:
    """解析必须大于 0 的整数环境变量。"""
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise LLMConfigurationError(f"环境变量 {var_name} 非法。") from exc

    if value <= 0:
        raise LLMConfigurationError(f"环境变量 {var_name} 必须大于 0。")

    return value


def _parse_non_negative_float_env(var_name: str, raw_value: str) -> float:
    """解析必须大于等于 0 的浮点环境变量。"""
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise LLMConfigurationError(f"环境变量 {var_name} 非法。") from exc

    if value < 0:
        raise LLMConfigurationError(f"环境变量 {var_name} 必须大于等于 0。")

    return value


def env_with_fallback(*var_names: str, default: str = "") -> str:
    """读取第一个非空的环境变量，全部缺失时返回 default。

    优先级：按传入顺序依次尝试，先命中即返回。
    """
    for name in var_names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def is_llm_enabled_from_env() -> bool:
    """根据环境变量判断是否允许启用 LLM。"""
    raw_value = os.environ.get("ZHIFAN_LLM_ENABLED")
    if raw_value is None:
        return True

    normalized = raw_value.strip().lower()
    if not normalized:
        return True

    return normalized not in _DISABLED_LLM_VALUES


def create_llm_client_from_env() -> LLMClientAvailability:
    """从环境变量创建题目生成链路使用的 LLM 客户端。"""
    if not is_llm_enabled_from_env():
        return LLMClientAvailability(
            client=NotConfiguredLLMClient(),
            enabled=False,
            configured=False,
            status="disabled",
        )

    api_key = env_with_fallback("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY")
    if not api_key:
        return LLMClientAvailability(
            client=NotConfiguredLLMClient(),
            enabled=True,
            configured=False,
            status="missing_api_key",
        )

    return LLMClientAvailability(
        client=DeepSeekClient.from_env(),
        enabled=True,
        configured=True,
        status="configured",
    )


def _is_debug_payload_enabled() -> bool:
    """判断是否启用 payload 调试输出。"""
    return os.environ.get("ZHIFAN_LLM_DEBUG_PAYLOAD", "").strip() == "1"


def _sanitize_payload_for_debug(payload: dict) -> str:
    """生成 sanitized payload 摘要，不泄露 key/messages/完整正文。"""
    lines: list[str] = []
    lines.append(f"  model: {payload.get('model', '<missing>')}")
    lines.append(f"  temperature: {payload.get('temperature', '<missing>')}")
    lines.append(f"  top_p: {payload.get('top_p', '<missing>')}")
    lines.append(f"  stream: {payload.get('stream', '<missing>')}")

    has_max = "max_tokens" in payload
    lines.append(f"  has_max_tokens: {has_max}")
    lines.append(f"  max_tokens: {payload.get('max_tokens', '<missing>')}")

    has_mct = "max_completion_tokens" in payload
    lines.append(f"  has_max_completion_tokens: {has_mct}")
    lines.append(f"  max_completion_tokens: {payload.get('max_completion_tokens', '<missing>')}")

    has_thinking = "thinking" in payload
    lines.append(f"  has_thinking: {has_thinking}")
    thinking = payload.get("thinking")
    if isinstance(thinking, dict):
        lines.append(f"  thinking.type: {thinking.get('type', '<missing>')}")
    else:
        lines.append(f"  thinking.type: <missing>")

    has_rf = "response_format" in payload
    lines.append(f"  has_response_format: {has_rf}")
    rf = payload.get("response_format")
    if isinstance(rf, dict):
        lines.append(f"  response_format.type: {rf.get('type', '<missing>')}")
    else:
        lines.append(f"  response_format.type: <missing>")

    return "\n".join(lines)


class DeepSeekClient:
    """DeepSeek API 客户端，实现 LLMClient Protocol。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = _DEFAULT_BASE_URL,
        model: str = _DEFAULT_MODEL,
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
        max_tokens: int = _DEFAULT_MAX_TOKENS,
        temperature: float = _DEFAULT_TEMPERATURE,
        max_completion_tokens: int | None = None,
        thinking: str | None = None,
        top_p: float | None = None,
        stream: bool | None = None,
        response_format: str | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigurationError("DeepSeek API Key 不能为空。")

        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._max_completion_tokens = max_completion_tokens
        self._thinking = thinking
        self._top_p = top_p
        self._stream = stream
        self._response_format = response_format
        #: What the provider said about its last reply (model ids, finish reason,
        #: usage); ``None`` before an attempt runs or after one fails to reply.
        self.last_response_metadata: dict | None = None

    # ------------------------------------------------------------------
    # from_env
    # ------------------------------------------------------------------

    @classmethod
    def from_env(cls) -> DeepSeekClient:
        """从环境变量读取配置创建客户端。

        优先读取 DEEPSEEK_*，缺失时回退到 ZHIFAN_LLM_*。

        Raises:
            LLMConfigurationError: API Key 缺失或为空。
        """
        api_key = env_with_fallback("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY")
        if not api_key:
            raise LLMConfigurationError(
                "环境变量 DEEPSEEK_API_KEY 或 ZHIFAN_LLM_API_KEY 缺失或为空。"
            )

        timeout_raw = env_with_fallback(
            "DEEPSEEK_TIMEOUT_SECONDS", "ZHIFAN_LLM_TIMEOUT_SECONDS",
            default=str(_DEFAULT_TIMEOUT_SECONDS),
        )
        max_tokens_raw = env_with_fallback(
            "DEEPSEEK_MAX_TOKENS", "ZHIFAN_LLM_MAX_TOKENS",
            default=str(_DEFAULT_MAX_TOKENS),
        )
        temperature_raw = env_with_fallback(
            "DEEPSEEK_TEMPERATURE", "ZHIFAN_LLM_TEMPERATURE",
            default=str(_DEFAULT_TEMPERATURE),
        )

        # max_completion_tokens: 只在显式配置时发送
        max_completion_tokens_raw = os.environ.get(
            "ZHIFAN_LLM_MAX_COMPLETION_TOKENS", ""
        ).strip()
        max_completion_tokens: int | None = None
        if max_completion_tokens_raw:
            max_completion_tokens = _parse_positive_int_env(
                "ZHIFAN_LLM_MAX_COMPLETION_TOKENS", max_completion_tokens_raw
            )

        # thinking: 只在显式配置时发送，值必须是 disabled/enabled/auto
        thinking_raw = os.environ.get("ZHIFAN_LLM_THINKING", "").strip().lower()
        thinking: str | None = None
        if thinking_raw:
            if thinking_raw not in _VALID_THINKING_VALUES:
                raise LLMConfigurationError(
                    f"环境变量 ZHIFAN_LLM_THINKING 非法。"
                    f"允许值：{', '.join(sorted(_VALID_THINKING_VALUES))}"
                )
            thinking = thinking_raw

        # top_p: 只在显式配置时发送
        top_p_raw = os.environ.get("ZHIFAN_LLM_TOP_P", "").strip()
        top_p: float | None = None
        if top_p_raw:
            top_p = _parse_non_negative_float_env("ZHIFAN_LLM_TOP_P", top_p_raw)

        # stream: 只在显式配置时发送
        stream_raw = os.environ.get("ZHIFAN_LLM_STREAM", "").strip().lower()
        stream: bool | None = None
        if stream_raw:
            if stream_raw in ("true", "1"):
                stream = True
            elif stream_raw in ("false", "0"):
                stream = False
            else:
                raise LLMConfigurationError(
                    "环境变量 ZHIFAN_LLM_STREAM 非法。允许值：true / false / 1 / 0"
                )

        # response_format: 只在显式配置时发送
        response_format_raw = os.environ.get(
            "ZHIFAN_LLM_RESPONSE_FORMAT", ""
        ).strip().lower()
        response_format: str | None = None
        if response_format_raw:
            if response_format_raw not in _VALID_RESPONSE_FORMATS:
                raise LLMConfigurationError(
                    f"环境变量 ZHIFAN_LLM_RESPONSE_FORMAT 非法。"
                    f"允许值：{', '.join(sorted(_VALID_RESPONSE_FORMATS))}"
                )
            response_format = response_format_raw

        return cls(
            api_key=api_key,
            base_url=env_with_fallback(
                "DEEPSEEK_BASE_URL", "ZHIFAN_LLM_BASE_URL",
                default=_DEFAULT_BASE_URL,
            ),
            model=env_with_fallback(
                "DEEPSEEK_MODEL", "ZHIFAN_LLM_MODEL",
                default=_DEFAULT_MODEL,
            ),
            timeout_seconds=_parse_positive_int_env(
                "DEEPSEEK_TIMEOUT_SECONDS", timeout_raw
            ),
            max_tokens=_parse_positive_int_env(
                "DEEPSEEK_MAX_TOKENS", max_tokens_raw
            ),
            temperature=_parse_non_negative_float_env(
                "DEEPSEEK_TEMPERATURE", temperature_raw
            ),
            max_completion_tokens=max_completion_tokens,
            thinking=thinking,
            top_p=top_p,
            stream=stream,
            response_format=response_format,
        )

    # ------------------------------------------------------------------
    # answer_with_context
    # ------------------------------------------------------------------

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        max_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> str:
        """基于上下文调用 DeepSeek API 回答问题。

        Raises:
            LLMRequestError: timeout / network / HTTP 4xx/5xx。
            LLMResponseError: 非 JSON / 字段缺失。
        """
        url = f"{self._base_url}/chat/completions"

        # ``last_response_metadata`` describes the attempt that is running now; a
        # caller must not read the previous attempt's facts after a failure.
        self.last_response_metadata = None

        # 哪些端点需要哪个固定请求头归 provider_headers（#512：opencode.ai 缺
        # ``x-opencode-session`` 会被上游 400 拒绝）。这里没有对话上下文，用进程
        # 内稳定的 session id，不能每次请求换新的。
        headers = request_headers(
            self._base_url,
            api_key=self._api_key,
            headers={"Content-Type": "application/json"},
        )

        payload: dict = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM_MESSAGE},
                {
                    "role": "user",
                    "content": _USER_TEMPLATE.format(
                        context=context, question=question
                    ),
                },
            ],
            "temperature": self._temperature,
        }

        # stream: 显式配置时覆盖默认（MiMo 需要 false）
        if self._stream is not None:
            payload["stream"] = self._stream
        else:
            payload["stream"] = False

        # Per-call budget: a caller whose answer is long *and* structured (the
        # explainer spends 1518 of 2400 completion tokens on reasoning before it
        # emits any JSON) must be able to ask for more room (#438 soak, 6 of 11
        # explainer calls truncated at ``finish_reason=length``).
        effective_max_tokens = (
            max_tokens if max_tokens is not None else self._max_tokens
        )

        # max_completion_tokens 优先：设置时不发送 max_tokens，避免 MiMo 冲突
        if self._max_completion_tokens is not None:
            payload["max_completion_tokens"] = self._max_completion_tokens
        else:
            payload["max_tokens"] = effective_max_tokens

        # thinking: 仅在显式配置时发送（MiMo / OpenAI-compatible）
        if self._thinking is not None:
            payload["thinking"] = {"type": self._thinking}

        # top_p: 仅在显式配置时发送（MiMo / OpenAI-compatible）
        if self._top_p is not None:
            payload["top_p"] = self._top_p

        # response_format: 仅在显式配置时发送（MiMo / OpenAI-compatible）
        if self._response_format is not None:
            payload["response_format"] = {"type": self._response_format}

        # debug payload 摘要（不泄露 key / messages）
        if _is_debug_payload_enabled():
            print("llm_payload_debug:")
            print(_sanitize_payload_for_debug(payload))

        try:
            response = httpx.Client(
                timeout=httpx.Timeout(
                    timeout_seconds
                    if timeout_seconds is not None
                    else self._timeout_seconds
                )
            ).post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("请求超时。") from exc
        except httpx.RequestError as exc:
            raise LLMRequestError("Provider 请求异常。") from exc

        if response.status_code >= 400:
            raise LLMRequestError(
                f"HTTP {response.status_code}：Provider 请求失败。"
            )

        # 解析响应
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMResponseError(f"响应不是合法 JSON：{exc}") from exc

        if not isinstance(data, dict):
            raise LLMResponseError("响应顶层必须为 object。")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError("响应中 choices 无效。")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMResponseError("响应中 message 无效。")
        # Record what the provider said about its own reply before judging the
        # content: a reply that spent the whole budget on reasoning arrives as
        # empty content with ``finish_reason=length``, and the caller needs that
        # fact to tell a cut-off reply from a broken one (#522).
        self.last_response_metadata = {
            "modelVersion": data.get("model_version") if isinstance(data.get("model_version"), str) else None,
            "responseModelId": data.get("model") if isinstance(data.get("model"), str) else None,
            # The adapter owns what the provider actually said about its own
            # reply. "length" is how a caller learns the reply was cut off by
            # the completion budget instead of rejected (#522).
            "finishReason": choices[0].get("finish_reason")
            if isinstance(choices[0].get("finish_reason"), str) else None,
            "tokenUsage": {key: value for key, value in data.get("usage", {}).items()
                           if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                           and type(value) is int and value >= 0} if isinstance(data.get("usage"), dict) else None,
        }
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            finish_reason = self.last_response_metadata["finishReason"]
            raise LLMResponseError(
                f"响应中 content 无效（finish_reason={finish_reason}）。"
                if finish_reason is not None
                else "响应中 content 无效。"
            )

        return str(content).strip()
