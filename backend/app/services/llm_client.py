"""LLM 客户端协议与 DeepSeek 实现。

保留 LLMClient Protocol / LLMClientError / NotConfiguredLLMClient。
新增 DeepSeekClient 及细分错误类型。

A client built with ``stream=True`` asks for an event stream and follows it
fragment by fragment (``on_fragment``), which is what lets a long generation show
its first sentences before it ends. A client built without it sends the plain
JSON request it always sent, and that is the default: the shape is the caller's
declaration, not a global switch.

Which shape a reply arrives in is still the endpoint's decision. An endpoint that
ignores ``stream: true`` answers with one JSON body, and the client reads *that*
from the same single request - it never sends a second request to find out, and a
refused or failed call is an error, not a retry. That keeps "one action, one
completion" true no matter which shape came back.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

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


class LLMTruncatedError(LLMResponseError):
    def __init__(self, content: str = "") -> None:
        self.response_chars = len(content)
        self.parse_position: int | None = None
        if content:
            try:
                json.loads(content)
            except json.JSONDecodeError as exc:
                self.parse_position = exc.pos
            except (ValueError, RecursionError):
                pass
        super().__init__(
            "模型回复达到输出上限，内容被截断（finish_reason=length）。",
            position=model_call_record.POSITION_CONTENT,
        )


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
    """DeepSeek API 客户端，实现 LLMClient Protocol。

    The three optional seams are each one caller's declaration, never a global
    switch:

    * ``stream`` asks for an event stream. ``None`` means "the plain JSON shape",
      so a client built without it behaves exactly as it did before #1230;
    * ``on_fragment`` receives the reply's text as it arrives, fragment by
      fragment, and carries *text and nothing else*. What a caller accumulates
      from those fragments is the caller's business, which is what lets the next
      streamed action (#1231) reuse this seam instead of adding a second one;
    * ``http_client_factory`` builds one attempt's transport. Production leaves it
      unset and this client owns the timeout; a caller that must supply its own
      transport (an isolated baseline, a probe with a stub) hands the factory over
      instead of patching ``httpx``, so the streaming rules stay exercised.

    ``on_reply_start`` is called before each attempt sends anything. One client can
    serve several calls - the explainer retries inside one session - and each call
    receives a *different* reply, so the place that accumulates fragments must be
    emptied here rather than by every caller remembering to. A sink left holding
    the refused reply's sentences would show them beside the retry's.
    """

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
        on_fragment: Callable[[str], None] | None = None,
        on_reply_start: Callable[[], None] | None = None,
        http_client_factory: Callable[..., Any] | None = None,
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
        self._on_fragment: Callable[[str], None] | None = on_fragment
        self._on_reply_start = on_reply_start
        self._http_client_factory = http_client_factory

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
        _emit_reply_start(self._on_reply_start)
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
                reason=(
                    "LLMResponseError" if isinstance(exc, LLMTruncatedError)
                    else type(exc).__name__
                ),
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
        payload = self._payload(
            question=question, context=context, budget=budget, system=system
        )
        if _is_debug_payload_enabled():
            print("llm_payload_debug:")
            print(_sanitize_payload_for_debug(payload))
        headers = request_headers(
            self._base_url,
            api_key=self._api_key,
            session_id=self._conversation_id,
            headers={"Content-Type": "application/json"},
        )
        if payload["stream"]:
            return self._attempt_streaming(url, headers, payload, budget)
        return self._attempt_blocking(url, headers, payload, budget)

    def _http_client(self, timeout_seconds: float) -> Any:
        """The transport one attempt uses; the timeout is the action's budget."""
        timeout = httpx.Timeout(timeout_seconds)
        if self._http_client_factory is not None:
            return self._http_client_factory(timeout=timeout)
        return httpx.Client(timeout=timeout)

    def _payload(
        self,
        *,
        question: str,
        context: str,
        budget: Budget,
        system: str | None,
    ) -> dict:
        """The request body for one attempt, including the action's budget."""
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
        payload["stream"] = bool(self._stream)
        if self._stream:
            payload["stream_options"] = {"include_usage": True}
        if self._max_completion_tokens_key:
            payload["max_completion_tokens"] = budget.max_tokens
        else:
            payload["max_tokens"] = budget.max_tokens
        if self._thinking is not None:
            payload["thinking"] = {"type": self._thinking}
        if self._top_p is not None:
            payload["top_p"] = self._top_p
        if self._response_format is not None:
            payload["response_format"] = {"type": self._response_format}
        return payload

    def _attempt_blocking(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        budget: Budget,
    ) -> str:
        """One request read as a single JSON reply (the declared ``stream: false``)."""
        self.last_response_metadata = None
        try:
            response = self._http_client(budget.timeout_seconds).post(
                url, headers=dict(headers), json=dict(payload)
            )
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("请求超时。") from exc
        except httpx.RequestError as exc:
            raise LLMRequestError("Provider 请求异常。") from exc
        _raise_for_status(response.status_code)
        body = response.text or response.content.decode("utf-8", "replace")
        return self._read_reply(_decode_json(body))

    def _attempt_streaming(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        budget: Budget,
    ) -> str:
        """One request, read either as an event stream or as one JSON body.

        Which one arrives is the endpoint's decision; a provider that ignores
        ``stream: true`` answers with the ordinary body, and reading it here is
        what keeps that provider working without a second request.
        """
        self.last_response_metadata = None
        status = 0
        try:
            with self._http_client(budget.timeout_seconds) as client, client.stream(
                "POST", url, headers=dict(headers), json=dict(payload)
            ) as response:
                status = response.status_code
                if status >= 400:
                    response.read()
                else:
                    content_type = response.headers.get("content-type", "")
                    if "text/event-stream" not in content_type:
                        body = response.read().decode("utf-8", "replace")
                        return self._read_reply(_decode_json(body))
                    return self._read_event_stream(response)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError("请求超时。") from exc
        except httpx.RequestError as exc:
            raise LLMRequestError("Provider 请求异常。") from exc
        _raise_for_status(status)
        raise LLMRequestError(
            "Provider 没有返回可读响应。",
            position=model_call_record.POSITION_RESPONSE,
        )

    def _read_event_stream(self, response: httpx.Response) -> str:
        """Accumulate the deltas of one event stream into the reply text.

        Fragments are concatenated in the order they arrive, without assuming a
        fragment is a whole word, a whole line or valid JSON on its own: a
        provider may split a multi-byte character across two reads, and
        ``iter_lines`` is where that is already resolved.

        A stream that ends without saying it finished is an error, not a short
        reply. Partial text handed back as if it were the answer would be read
        downstream as broken JSON at best, and as a plausible-looking but
        half-said explanation at worst. Both ``[DONE]`` and a ``finish_reason``
        count as "finished": a provider may close after the last choice without
        the sentinel.
        """
        parts: list[str] = []
        finish_reason: str | None = None
        usage: dict[str, int] | None = None
        model_id: str | None = None
        finished = False
        for line in response.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                finished = True
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if not isinstance(chunk, Mapping):
                continue
            if isinstance(chunk.get("model"), str):
                model_id = chunk["model"]
            usage = _token_usage(chunk.get("usage")) or usage
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            first = choices[0]
            if not isinstance(first, Mapping):
                continue
            if isinstance(first.get("finish_reason"), str):
                finish_reason = first["finish_reason"]
                finished = True
            fragment = _delta_text(first)
            if fragment:
                parts.append(fragment)
                _emit_fragment(self._on_fragment, fragment)
        self.last_response_metadata = {
            "modelVersion": None,
            "responseModelId": model_id,
            "finishReason": finish_reason,
            "tokenUsage": usage,
        }
        content = "".join(parts)
        if not finished:
            raise LLMResponseError(
                "响应在完成前中断。",
                position=model_call_record.POSITION_RESPONSE,
                rule="stream_interrupted",
            )
        return _reply_content(content, finish_reason)

    def _read_reply(self, data: Any) -> str:
        """The reply text of one complete JSON body."""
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
        return _reply_content(message.get("content"), self.last_response_metadata["finishReason"])


def _reply_content(content: object, finish_reason: str | None) -> str:
    if finish_reason == "length":
        raise LLMTruncatedError(content if isinstance(content, str) else "")
    if not isinstance(content, str) or not content.strip():
        raise LLMResponseError(
            f"响应中 content 无效（finish_reason={finish_reason}）。"
            if finish_reason is not None else "响应中 content 无效。",
            position=model_call_record.POSITION_CONTENT,
        )
    return content.strip()


def _emit_reply_start(sink: Callable[[], None] | None) -> None:
    """Tell the accumulator a new reply begins; a failure here cannot stop it.

    The reset is bookkeeping about what a *poller* sees, so a caller's broken sink
    must not turn into a failed model call - and must not leave the previous
    reply's text standing, which is why the attempt still runs.
    """
    if sink is None:
        return
    with contextlib.suppress(Exception):
        sink()


def _emit_fragment(sink: Callable[[str], None] | None, fragment: str) -> None:
    """Hand one fragment over; a broken consumer must not break the reply.

    The sink belongs to the caller, and the reply is the contract: a consumer that
    raises would otherwise turn a good generation into a failed one, so its
    failure is swallowed here. Nothing is buffered in its place - the caller that
    wants the text gets it from the return value as well.
    """
    if sink is None:
        return
    with contextlib.suppress(Exception):
        sink(fragment)


def _decode_json(body: str) -> Any:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, ValueError) as exc:
        raise LLMResponseError(
            f"响应不是合法 JSON：{exc}",
            position=model_call_record.POSITION_RESPONSE,
        ) from exc


def _raise_for_status(status_code: int) -> None:
    if status_code >= 400:
        raise LLMRequestError(
            f"HTTP {status_code}：Provider 请求失败。",
            position=model_call_record.POSITION_HTTP,
            http_status=status_code,
        )


def _delta_text(first: Mapping[str, Any]) -> str:
    """The text one streamed choice carries, in either delta or message shape."""
    delta = first.get("delta")
    if isinstance(delta, Mapping):
        content = delta.get("content")
        if isinstance(content, str) and content:
            return content
        return ""
    message = first.get("message")
    if isinstance(message, Mapping):
        content = message.get("content")
        if isinstance(content, str) and content:
            return content
    return ""
