"""Provider failure classification: one owner for "why did the call fail".

Both the settings probe (``provider_service``) and the DSH runtime need the same
answer to that question, and they must not answer it differently: a probe that
calls the same answer ``AUTH_INVALID`` while a run calls it
``MODEL_NOT_ENTITLED`` tells a user to re-enter a key that is actually fine
(ARCHITECTURE_CONTRACT §5). The exception kinds and their domain codes are
Provider semantics, so they live here rather than in the runtime that happens to
report them first.

The HTTP-status *text* extraction lives here too, because the status is part of
the classification input; DSH's own ``turn/end`` decoding stays on the protocol
side (``dsh_events``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit

from app.services.agent.runtime_adapter import (
    PROVIDER_ERROR_TO_DOMAIN,
    ProviderErrorKind,
)

# Matches the leading HTTP status some adapters put in front of the body, e.g.
# llm-pi-ai's `"401: {\"message\": \"…\"}"`. Deliberately anchored: a bare
# three-digit match anywhere would also hit stack-trace line numbers.
_LEADING_HTTP_STATUS = re.compile(r"^\s*([1-5]\d{2})\s*[:\-\u2013]")
# Labelled form, e.g. "HTTP 502" or "statusCode: 429". The label is required: a
# bare number anywhere in a message is usually a line number, not a status.
_LABELLED_HTTP_STATUS = re.compile(
    r"\b(?:HTTP|status(?:Code)?)\b\W{0,4}([1-5]\d{2})\b", re.IGNORECASE
)

# How a probe's request authenticated. One spelling, because it is also a wire
# field: ``sent`` = an Authorization header was attached, ``missing`` = the user
# never saved a key (or saved none for this endpoint), ``mismatch`` = a key is
# stored but bound to another ``baseUrl``, so it was deliberately not sent.
# A provider answering 401 after ``missing``/``mismatch`` never saw a key at all;
# telling the user "the key was refused" would send them to fix the wrong thing.
AUTH_DELIVERY_SENT = "sent"
AUTH_DELIVERY_MISSING = "missing"
AUTH_DELIVERY_MISMATCH = "mismatch"
AUTH_DELIVERIES = frozenset(
    {AUTH_DELIVERY_SENT, AUTH_DELIVERY_MISSING, AUTH_DELIVERY_MISMATCH}
)

#: Domain code for "the model id is not in the provider's own list". The key was
#: not refused and the endpoint answered; the user's action is to pick a model.
MODEL_NOT_LISTED_CODE = PROVIDER_ERROR_TO_DOMAIN[ProviderErrorKind.MODEL_NOT_ENTITLED]

CALL_TIMEOUT_CODE = "PROVIDER_TIMEOUT"
CALL_REQUEST_FAILED_CODE = "PROVIDER_REQUEST_FAILED"

CALL_TIMEOUT_MESSAGE = (
    "模型请求超过了这次动作的时间预算（超时），没有生成结果；可以直接重试。"
)
CALL_UNAVAILABLE_MESSAGE = (
    "连不上模型 Provider（网络不可达，或对方暂时不可用）：检查网络与服务地址后"
    "可以直接重试，这次没有生成结果。"
)
CALL_REQUEST_FAILED_MESSAGE = "AI Provider 请求失败。"


def call_failure(
    exc: BaseException,
    *,
    timed_out: bool,
    model_id: str | None = None,
) -> tuple[str, str, int]:
    """``(code, message, status)`` for a failure of the direct model call.

    A direct call (grounded AI tasks, the explainer) used to answer every client
    failure with one 502 carrying one sentence, so a refused key read as an
    outage and the user was sent to check the network (#712). The codes and the
    copy live here, beside the classification every other surface reads, so a
    new caller cannot invent a fifth wording for the same cause.

    ``timed_out`` is passed by the caller, which is the only layer that knows the
    client's own exception hierarchy; everything else is decided by
    :func:`classify_provider_error`, so a 401 cannot read as an outage here while
    the run path calls it ``AUTH_INVALID`` (ARCHITECTURE_CONTRACT §5).
    """

    if timed_out:
        return (CALL_TIMEOUT_CODE, CALL_TIMEOUT_MESSAGE, 502)
    status = getattr(exc, "http_status", None)
    if not isinstance(status, int) or isinstance(status, bool):
        status = None
    if status is None:
        status = extract_http_status(str(exc) or None)
    failure = classify_provider_error(
        http_status=status, message=str(exc) or None, model_id=model_id
    )
    if failure.kind is ProviderErrorKind.AUTH_INVALID:
        refused = failure.http_status or status or 401
        return (
            "AUTH_INVALID",
            f"模型不可用：Provider 拒绝了这个密钥（HTTP {refused}）；请在设置的"
            "「AI 与模型」里核对或重新填写 API Key，然后再试一次。",
            401,
        )
    if failure.kind is ProviderErrorKind.MODEL_NOT_ENTITLED:
        model = f"「{model_id}」" if model_id else "当前模型"
        return (
            "MODEL_NOT_ENTITLED",
            f"模型不可用：这个密钥没有模型{model}的权限；请换一个模型，或确认套餐后再试。",
            403,
        )
    if failure.kind is ProviderErrorKind.REQUEST_FAILED:
        return (CALL_REQUEST_FAILED_CODE, CALL_REQUEST_FAILED_MESSAGE, 502)
    return ("PROVIDER_UNAVAILABLE", CALL_UNAVAILABLE_MESSAGE, 502)

# Message shapes that identify a local configuration problem rather than an
# outage. Kept as patterns, not equality checks, because the wording belongs to
# the adapter and changes between releases.
_MISSING_CREDENTIAL_HINTS = (
    "no api key",
    "missing credential",
    "missing_credential",
    "api key is not set",
    "no credential",
)
_AUTH_HINTS = ("unauthorized", "invalid api key", "invalid_api_key", "authentication")
_MODEL_HINTS = (
    "no configured model",
    "unsupported model",
    "unknown model",
    "no adapter registered",
    "model not found",
    "model is not configured",
)
_UNAVAILABLE_403_HINTS = (
    "quota",
    "insufficient_quota",
    "rate limit",
    "rate_limit",
    "too many requests",
    "balance",
    "billing",
    "credit",
    "capacity",
)


@dataclass(frozen=True, slots=True)
class ProviderFailure:
    """A classified provider failure, ready to become a terminal run outcome."""

    kind: ProviderErrorKind
    domain_code: str
    provider_code: str | None
    http_status: int | None
    message: str | None

    def outcome_kwargs(self) -> dict[str, object]:
        return {
            "error_code": self.domain_code,
            "error_message": self.message,
            "provider_code": self.provider_code,
            "http_status": self.http_status,
        }


def extract_http_status(*values: object) -> int | None:
    """First HTTP status found in a structured field or a message prefix."""

    for value in values:
        if isinstance(value, dict):
            for key in ("status", "statusCode", "httpStatus", "status_code"):
                candidate = value.get(key)
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    if 100 <= candidate <= 599:
                        return candidate
            found = extract_http_status(*value.values())
            if found is not None:
                return found
        elif isinstance(value, list):
            found = extract_http_status(*value)
            if found is not None:
                return found
        elif isinstance(value, str):
            # Only a bounded prefix is inspected: an error message can be huge,
            # and the status this adapter reports sits at the start of it.
            head = value[:200]
            match = _LEADING_HTTP_STATUS.match(head) or _LABELLED_HTTP_STATUS.search(head)
            if match:
                return int(match.group(1))
    return None


def classify_provider_error(
    *,
    provider_code: str | None = None,
    message: str | None = None,
    http_status: int | None = None,
    model_id: str | None = None,
) -> ProviderFailure:
    """Map an adapter's error report onto the provider failure kinds.

    Order matters: an explicit status code beats an adapter code, which beats
    message hints. ``MISSING_CREDENTIAL`` is checked before the generic auth hint
    so "no API key" is not reported as a rejected key.

    ``model_id`` is what the caller asked for. A 403/404 that names that model is
    not "the credential was refused" - the key was accepted and this model is not
    available to it - so it gets its own kind. Without the model id in the
    message the distinction cannot be made and the status decides.
    """

    lowered = (message or "").lower()
    code_upper = (provider_code or "").upper()
    status = http_status
    model = (model_id or "").strip().lower()
    names_model = bool(model) and model in lowered

    if code_upper == "MISSING_CREDENTIAL" or any(
        hint in lowered for hint in _MISSING_CREDENTIAL_HINTS
    ):
        kind = ProviderErrorKind.MISSING_CREDENTIAL
    elif status in (403, 404) and names_model:
        kind = ProviderErrorKind.MODEL_NOT_ENTITLED
    elif status == 403 and any(hint in lowered for hint in _UNAVAILABLE_403_HINTS):
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE
    elif status in (401, 403) or code_upper in {"AUTH", "AUTH_INVALID", "UNAUTHORIZED"}:
        kind = ProviderErrorKind.AUTH_INVALID
        # An auth failure without a status is still an auth failure: 401 is the
        # only status the gateway documents for it.
        status = status or 401
    elif code_upper in {"MODEL_NOT_CONFIGURED", "MODEL_UNKNOWN"} or any(
        hint in lowered for hint in _MODEL_HINTS
    ):
        kind = ProviderErrorKind.MODEL_NOT_CONFIGURED
    elif any(hint in lowered for hint in _AUTH_HINTS):
        kind = ProviderErrorKind.AUTH_INVALID
        status = status or 401
    elif status is not None and 400 <= status < 500:
        kind = ProviderErrorKind.REQUEST_FAILED
    else:
        kind = ProviderErrorKind.PROVIDER_UNAVAILABLE

    return ProviderFailure(
        kind=kind,
        domain_code=PROVIDER_ERROR_TO_DOMAIN[kind],
        provider_code=provider_code,
        http_status=status,
        message=message,
    )


def parse_endpoint_parts(base_url: str) -> SplitResult | None:
    """Parse a configured base URL for local checks and sanitized display."""

    candidate = (base_url or "").strip()
    if not candidate:
        return None
    if "://" not in candidate:
        candidate = "http://" + candidate
    try:
        parts = urlsplit(candidate)
        _ = parts.port
    except ValueError:
        return None
    return parts


def endpoint_label(base_url: str) -> str:
    """``host[:port]/path`` of a configured endpoint without userinfo/query/fragment."""

    parts = parse_endpoint_parts(base_url)
    if parts is None or not parts.hostname:
        return "<invalid base_url>"
    port = f":{parts.port}" if parts.port else ""
    host = parts.hostname
    display = f"[{host}]" if ":" in host else host
    return f"{display}{port}{parts.path.rstrip('/')}"


def format_provider_context(
    *,
    provider: str | None,
    provider_id: str,
    model_id: str | None,
    base_url: str,
) -> str:
    """Sanitized provider, model, and endpoint summary appended after classification."""

    name = (provider or "").strip()
    who = f"{name}/{provider_id}" if name and name != provider_id else provider_id
    model = (model_id or "").strip() or "(unset)"
    return f"provider={who}, model={model}, endpoint={endpoint_label(base_url)}"


def with_provider_context(
    message: str | None,
    *,
    provider: str | None,
    provider_id: str,
    model_id: str | None,
    base_url: str,
) -> str:
    """Attach provider/model/endpoint context without altering failure classification."""

    context = format_provider_context(
        provider=provider,
        provider_id=provider_id,
        model_id=model_id,
        base_url=base_url,
    )
    body = (message or "").strip()
    if not body:
        return context
    if context in body:
        return body
    return f"{body} [{context}]"


def models_probe_failure_message(
    *,
    status: int | None,
    upstream: str,
    provider_name: str,
    provider_id: str,
    model_id: str,
    base_url: str,
    exc_name: str | None = None,
) -> str:
    """Build a sanitized diagnostic sentence for a failed ``GET /models`` probe."""

    if status is None:
        base = f"the provider could not be reached: {exc_name or 'NetworkError'}"
    elif upstream:
        base = f"the provider answered HTTP {status}: {upstream}"
    else:
        base = f"the provider answered HTTP {status}"
    return with_provider_context(
        base,
        provider=provider_name,
        provider_id=provider_id,
        model_id=model_id,
        base_url=base_url,
    )


def upstream_error_text(response: Any) -> str:
    """Bounded error message extracted from an OpenAI-compatible error body."""

    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, Mapping) else None
    message = error.get("message") if isinstance(error, Mapping) else None
    return message[:500] if isinstance(message, str) else ""


def chat_failure_message(
    kind: ProviderErrorKind,
    status: int | None,
    *,
    model_id: str = "",
    auth_delivery: str = AUTH_DELIVERY_SENT,
) -> str:
    """User-facing summary for a chat probe failure classified by cause.

    Three failures that used to read the same must stay apart, because each one
    needs a different action from the user:

    * 401 **with** a key sent - the key was refused;
    * 401 **without** a key sent - the address moved (or no key is saved), so the
      provider refused an anonymous request. Re-entering the key is the fix, not
      "checking" a key that was never sent (#75/#153);
    * 403/404 naming the model - the model id is not available; name it, so the
      user does not go looking for a key problem.
    """

    model = f"「{model_id}」" if model_id else "当前模型"
    if kind is ProviderErrorKind.AUTH_INVALID:
        if auth_delivery != AUTH_DELIVERY_SENT:
            why = (
                "地址已变更，旧密钥没有随地址发送"
                if auth_delivery == AUTH_DELIVERY_MISMATCH
                else "没有保存可用的密钥"
            )
            return (
                f"模型列表可读，但对话被拒（HTTP {status or 401}）："
                f"本次请求未携带密钥（{why}），请重新填写 Key"
            )
        return f"模型列表可读，但对话被拒（HTTP {status or 401}）：密钥被拒绝"
    if kind in (
        ProviderErrorKind.MODEL_NOT_ENTITLED,
        ProviderErrorKind.MODEL_NOT_CONFIGURED,
    ):
        suffix = f"（HTTP {status}）" if status is not None else ""
        return f"模型列表可读，但模型{model}不在该服务商的可用范围{suffix}"
    if status is None:
        return "模型列表可读，但对话失败"
    return f"模型列表可读，但对话失败（HTTP {status}）"


def model_not_in_list_message(model_id: str, available: int) -> str:
    """The model id is not in the list the provider just returned.

    Decided locally, so the honest answer costs no request and no tokens.
    """

    listing = f"该服务商返回的 {available} 个模型" if available else "该服务商的模型列表"
    return (
        f"模型 ID「{model_id}」不在{listing}里：没有发出对话请求（不产生模型用量），"
        "请从列表中选择一个模型"
    )


def extract_model_ids(response: Any) -> tuple[str, ...]:
    """Model ids from an OpenAI-compatible ``/models`` response body."""

    try:
        body = response.json()
    except ValueError:
        return ()
    data = body.get("data") if isinstance(body, Mapping) else None
    if not isinstance(data, list):
        return ()
    ids: list[str] = []
    for entry in data:
        identifier = entry.get("id") if isinstance(entry, Mapping) else None
        if isinstance(identifier, str) and identifier:
            ids.append(identifier)
    return tuple(ids)


__all__ = [
    "AUTH_DELIVERIES",
    "AUTH_DELIVERY_MISMATCH",
    "AUTH_DELIVERY_MISSING",
    "AUTH_DELIVERY_SENT",
    "CALL_REQUEST_FAILED_CODE",
    "CALL_REQUEST_FAILED_MESSAGE",
    "CALL_TIMEOUT_CODE",
    "CALL_TIMEOUT_MESSAGE",
    "CALL_UNAVAILABLE_MESSAGE",
    "MODEL_NOT_LISTED_CODE",
    "ProviderFailure",
    "chat_failure_message",
    "call_failure",
    "classify_provider_error",
    "endpoint_label",
    "extract_http_status",
    "extract_model_ids",
    "format_provider_context",
    "model_not_in_list_message",
    "models_probe_failure_message",
    "parse_endpoint_parts",
    "upstream_error_text",
    "with_provider_context",
]
