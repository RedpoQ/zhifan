"""LLM 客户端协议与 DeepSeek 实现。

保留 LLMClient Protocol / LLMClientError / NotConfiguredLLMClient。
新增 DeepSeekClient 及细分错误类型。
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

import httpx

from app.services import model_call_record
from app.services.model_budget import Budget
from app.services.provider_headers import request_headers

# ---------------------------------------------------------------------------
# 错误层级
# ---------------------------------------------------------------------------


class LLMClientError(Exception):
    """LLM 客户端调用失败时抛出。"""


class LLMConfigurationError(LLMClientError):
    """配置错误（如缺少 API Key）。"""


class LLMRequestError(LLMClientError):
    """请求阶段错误（timeout / network / HTTP 4xx/5xx）。

    ``position`` names the stage that failed (``request`` or ``http``) and
    ``http_status`` carries the status a refusal answered with, so the failure
    record can say where the call died instead of only that it died (#524 F2).
    """

    def __init__(
        self,
        message: str,
        *,
        position: str = model_call_record.POSITION_REQUEST,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.position = position
        self.http_status = http_status


class LLMTimeoutError(LLMRequestError):
    """Provider request timed out."""


class LLMResponseError(LLMClientError):
    """响应解析错误（非 JSON / 字段缺失）。

    ``position`` is the field the reply failed at, using the reply's own path
    (``choices[0].message.content``), so a 502 says where parsing stopped
    instead of only that it did (#524 F2).
    """

    def __init__(
        self,
        message: str,
        *,
        position: str = model_call_record.POSITION_RESPONSE,
        rule: str | None = None,
    ) -> None:
        super().__init__(message)
        self.position = position
        self.rule = rule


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
        budget: Budget,
        system: str | None = None,
    ) -> str:
        """基于上下文回答问题，返回回答文本。

        ``budget`` is the action's row from :mod:`app.services.model_budget`. It is
        required, not defaulted: a call that carries no declaration silently takes
        whatever timeout and completion budget the client was built with, which is
        how four actions ended up with two different budgets depending on wiring
        (#527).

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
        budget: Budget,
        system: str | None = None,
    ) -> str:
        _ = system
        raise LLMClientError(
            "LLM 未配置。请在设置中填写 DeepSeek API Key 后重试。"
        )


# ---------------------------------------------------------------------------
# DeepSeekClient
# ---------------------------------------------------------------------------

_DEFAULT_BASE_URL = "https://api.deepseek.com"
_DEFAULT_MODEL = "deepseek-v4-flash"
_DEFAULT_TEMPERATURE = 0.2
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


def cached_tokens_from_usage(usage: Mapping[str, object]) -> int | None:
    """The cached prompt tokens this reply reported, or ``None`` if unmeasured.

    This is the only reader of the provider alias names; accounting paths call
    it instead of carrying a second copy of the alias list.
    """

    details = usage.get("prompt_tokens_details")
    nested = details.get("cached_tokens") if isinstance(details, Mapping) else None
    for candidate in (
        usage.get("cached_tokens"),
        usage.get("cachedTokens"),
        usage.get("prompt_cache_hit_tokens"),
        usage.get("cache_read_input_tokens"),
        nested,
    ):
        if type(candidate) is int and not isinstance(candidate, bool) and candidate >= 0:
            return candidate
    return None


def _token_usage(raw: object) -> dict[str, int] | None:
    """The measured token counts the provider reported, normalized."""

    if not isinstance(raw, dict):
        return None
    measured = {
        key: value
        for key, value in raw.items()
        if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
        and type(value) is int
        and value >= 0
    }
    cached = cached_tokens_from_usage(raw)
    if cached is not None:
        measured["cached_tokens"] = cached
    return measured


class DeepSeekClient:
    """DeepSeek API 客户端，实现 LLMClient Protocol。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = _DEFAULT_BASE_URL,
        model: str = _DEFAULT_MODEL,
        temperature: float = _DEFAULT_TEMPERATURE,
        max_completion_tokens_key: bool = False,
        thinking: str | None = None,
        top_p: float | None = None,
        stream: bool | None = None,
        response_format: str | None = None,
        conversation_id: str | None = None,
        on_settled: Callable[..., None] | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMConfigurationError("DeepSeek API Key 不能为空。")

        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._temperature = temperature
        #: Send the action's budget under ``max_completion_tokens`` instead of
        #: ``max_tokens``. A shape choice, not a second budget: providers that
        #: reject ``max_tokens`` (MiMo) need the other key, and the number is
        #: still the one the action declared (#527).
        self._max_completion_tokens_key = max_completion_tokens_key
        self._thinking = thinking
        self._top_p = top_p
        self._stream = stream
        self._response_format = response_format
        #: The conversation this client's requests belong to (#520), or ``None``
        #: when the caller is not in one. Which endpoint needs a session header and
        #: which value wins is ``provider_headers``' judgement, never re-decided
        #: here -- this client only hands the conversation over.
        self._conversation_id = conversation_id
        #: What the provider said about its last reply (model ids, finish reason,
        #: usage); ``None`` before an attempt runs or after one fails to reply.
        self.last_response_metadata: dict | None = None
        self._on_settled: Callable[..., None] | None = on_settled

    # ------------------------------------------------------------------
    # answer_with_context
    # ------------------------------------------------------------------

    def answer_with_context(
        self,
        *,
        question: str,
        context: str,
        budget: Budget,
        system: str | None = None,
    ) -> str:
        """基于上下文调用 DeepSeek API 回答问题。

        ``budget`` is the action's row from :mod:`app.services.model_budget`: the
        only place this call's completion budget and timeout come from (#527).

        One failed attempt leaves one structured record
        (:func:`app.services.model_call_record.record_failure`) carrying the
        action, model, elapsed time, ``finish_reason``, usage and the position the
        call died at; the same error is then re-raised unchanged.

        Raises:
            LLMRequestError: timeout / network / HTTP 4xx/5xx。
            LLMResponseError: 非 JSON / 字段缺失。
        """
        started_at = datetime.now(UTC)
        started = time.monotonic()
        try:
            result = self._attempt(
                question=question, context=context, budget=budget, system=system
            )
        except LLMClientError as exc:
            metadata = self.last_response_metadata or {}
            model_call_record.record_failure(
                entry=budget.action,
                model_id=self._model,
                # The configured model is the only ID this client may log (#524 F2).
                known_model_ids=frozenset({self._model}),
                started_at=started_at,
                ended_at=datetime.now(UTC),
                elapsed_ms=int((time.monotonic() - started) * 1000),
                reason=type(exc).__name__,
                position=getattr(exc, "position", model_call_record.UNKNOWN),
                rule=getattr(exc, "rule", None),
                finish_reason=metadata.get("finishReason"),
                usage=metadata.get("tokenUsage"),
                http_status=getattr(exc, "http_status", None),
            )
            self._notify_settled(budget, started_at, "error")
            raise
        except Exception:
            self._notify_settled(budget, started_at, "error")
            raise
        self._notify_settled(budget, started_at, "ok")
        return result

    def record_reply_rejection(
        self, *, budget: Budget, started_at: datetime, error: LLMResponseError
    ) -> None:
        """Record one reply the caller's content validator refused after the call."""

        metadata = self.last_response_metadata or {}
        ended_at = datetime.now(UTC)
        model_call_record.record_failure(
            entry=budget.action,
            model_id=self._model,
            known_model_ids=frozenset({self._model}),
            started_at=started_at,
            ended_at=ended_at,
            elapsed_ms=max(0, int((ended_at - started_at).total_seconds() * 1000)),
            reason=type(error).__name__,
            position=getattr(error, "position", model_call_record.UNKNOWN),
            rule=getattr(error, "rule", None),
            finish_reason=metadata.get("finishReason"),
            usage=metadata.get("tokenUsage"),
        )

    def _notify_settled(
        self, budget: Budget, started_at: datetime, status: str
    ) -> None:
        """Report one settled attempt; accounting never breaks the model call."""

        if self._on_settled is None:
            return
        metadata = self.last_response_metadata
        usage = metadata.get("tokenUsage") if isinstance(metadata, dict) else None
        with contextlib.suppress(Exception):
            self._on_settled(
                action=budget.action,
                usage=usage if isinstance(usage, Mapping) else None,
                started_at=started_at,
                ended_at=datetime.now(UTC),
                status=status,
            )

    def _attempt(
        self,
        *,
        question: str,
        context: str,
        budget: Budget,
        system: str | None = None,
    ) -> str:
        """One prepared request, sent and parsed; raises the client's own errors."""
        url = f"{self._base_url}/chat/completions"

        # ``last_response_metadata`` describes the attempt that is running now; a
        # caller must not read the previous attempt's facts after a failure.
        self.last_response_metadata = None

        # 哪些端点需要哪个固定请求头、以及头上取哪个值，都归 provider_headers（#512：
        # opencode.ai 缺 ``x-opencode-session`` 会被上游 400 拒绝）。这里只把调用方
        # 所在的对话交过去（#520）：有对话就按对话计费，没有就用进程内稳定的默认 id，
        # 与 DSH run 路径同一条规则。
        headers = request_headers(
            self._base_url,
            api_key=self._api_key,
            session_id=self._conversation_id,
            headers={"Content-Type": "application/json"},
        )

        payload: dict = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system or _SYSTEM_MESSAGE},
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

        # The action's declared completion budget, under the key this provider
        # accepts. ``max_completion_tokens`` wins because MiMo rejects
        # ``max_tokens``; the number is the same either way (#527).
        if self._max_completion_tokens_key:
            payload["max_completion_tokens"] = budget.max_tokens
        else:
            payload["max_tokens"] = budget.max_tokens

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
                timeout=httpx.Timeout(budget.timeout_seconds)
            ).post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("请求超时。") from exc
        except httpx.RequestError as exc:
            raise LLMRequestError("Provider 请求异常。") from exc

        if response.status_code >= 400:
            raise LLMRequestError(
                f"HTTP {response.status_code}：Provider 请求失败。",
                position=model_call_record.POSITION_HTTP,
                http_status=response.status_code,
            )

        # 解析响应
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMResponseError(
                f"响应不是合法 JSON：{exc}",
                position=model_call_record.POSITION_RESPONSE,
            ) from exc

        if not isinstance(data, dict):
            raise LLMResponseError(
                "响应顶层必须为 object。", position=model_call_record.POSITION_RESPONSE
            )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError(
                "响应中 choices 无效。", position=model_call_record.POSITION_CHOICES
            )
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMResponseError(
                "响应中 message 无效。", position=model_call_record.POSITION_MESSAGE
            )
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
            "tokenUsage": _token_usage(data.get("usage")),
        }
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            finish_reason = self.last_response_metadata["finishReason"]
            raise LLMResponseError(
                (
                    f"响应中 content 无效（finish_reason={finish_reason}）。"
                    if finish_reason is not None
                    else "响应中 content 无效。"
                ),
                position=model_call_record.POSITION_CONTENT,
            )

        return str(content).strip()
