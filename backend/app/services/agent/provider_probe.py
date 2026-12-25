"""What "test connection" observed, and what it actually sent.

Split out of ``provider_service`` for the G11 file budget, not for a new
responsibility: the configuration owner still decides *what* to probe (which
credential resolves for which endpoint, and whether the configuration is
ready). This module only turns those decisions into two HTTP requests and a
report.

Two facts the report has to carry, because the old one could not be acted on
(#75/#153):

* **which URLs were called** (``modelsEndpoint`` / ``chatEndpoint``) - a probe
  against a different address than the run uses answers a different question;
* **whether the saved credential was attached** (``authDelivery``:
  ``sent`` / ``missing`` / ``mismatch``) - a 401 after ``missing``/``mismatch``
  never saw a key, so it is not "the key was refused". A keyless provider sends
  the fixed non-secret marker every path shares and still reports ``missing``:
  a marker is not a key (``provider_headers.keyless_auth_headers``, #695).

Nothing here ever puts a credential value into the report: the secret is used
only to build a request header, and every upstream sentence is redacted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin

import httpx

from app.services import model_call_record
from app.services.agent.dsh_redaction import redact_text
from app.services.agent.provider_failures import (
    AUTH_DELIVERY_MISMATCH,
    AUTH_DELIVERY_MISSING,
    AUTH_DELIVERY_SENT,
    MODEL_NOT_LISTED_CODE,
    chat_failure_message,
    classify_provider_error,
    endpoint_label,
    extract_model_ids,
    model_not_in_list_message,
    models_probe_failure_message,
    upstream_error_text,
)
from app.services.model_budget import CHAT_PROBE
from app.services.provider_headers import request_headers

if TYPE_CHECKING:  # runtime-free: the service imports this module, not the reverse
    from app.services.agent.provider_service import (
        CredentialResolution,
        ProviderAuthReadiness,
        ProviderConfig,
    )

PROBE_TIMEOUT_SECONDS = 8.0
#: The chat probe's completion budget and timeout are the ``CHAT_PROBE`` row of
#: :mod:`app.services.model_budget`; this module only declares the ``/models``
#: read above, which is not a model call.


@dataclass(frozen=True, slots=True)
class ConnectionProbe:
    """What "test connection" observed; no credential is ever included."""

    reachable: bool
    http_status: int | None
    latency_ms: int | None
    model_ids: tuple[str, ...]
    message: str
    auth: ProviderAuthReadiness | None = None
    chat_verified: bool = False
    chat_http_status: int | None = None
    chat_latency_ms: int | None = None
    chat_message: str = ""
    chat_error_code: str | None = None
    provider_id: str = ""
    provider_name: str = ""
    model_id: str = ""
    endpoint: str = ""
    #: The two requests the probe actually made, ``host[:port]/path`` only.
    models_endpoint: str = ""
    chat_endpoint: str | None = None
    #: Whether an ``Authorization`` header was attached: ``sent`` / ``missing``
    #: / ``mismatch``. Never the value.
    auth_delivery: str = AUTH_DELIVERY_MISSING

    def to_wire(self) -> dict[str, object]:
        wire: dict[str, object] = {
            "reachable": self.reachable,
            "httpStatus": self.http_status,
            "latencyMs": self.latency_ms,
            "modelIds": list(self.model_ids),
            "message": self.message,
            "chatVerified": self.chat_verified,
            "chatHttpStatus": self.chat_http_status,
            "chatLatencyMs": self.chat_latency_ms,
            "chatMessage": self.chat_message,
            "chatErrorCode": self.chat_error_code,
            "providerId": self.provider_id,
            "providerName": self.provider_name,
            "modelId": self.model_id,
            "endpoint": self.endpoint,
            "modelsEndpoint": self.models_endpoint,
            "chatEndpoint": self.chat_endpoint,
            "authDelivery": self.auth_delivery,
        }
        if self.auth is not None:
            wire.update(self.auth.to_wire())
        return wire


@dataclass(frozen=True, slots=True)
class ChatVerification:
    """The outcome of the one chat request a probe makes (never a credential)."""

    verified: bool
    http_status: int | None
    #: One user-facing sentence; the probe's ``message`` when the chat did not work.
    message: str
    #: Classified domain code, ``None`` on success or when the probe was skipped.
    error_code: str | None
    #: The chat request URL, when one was attempted (``""`` when none was).
    endpoint: str = ""
    latency_ms: int | None = None


def probe_connection(
    *,
    config: ProviderConfig,
    resolution: CredentialResolution,
    readiness: ProviderAuthReadiness,
    delivery: str,
    http_client: Callable[..., Any],
    clock: Callable[[], datetime],
    verify_chat: bool = True,
) -> ConnectionProbe:
    """Probe ``/models`` and optionally run one ``max_tokens=1`` chat check.

    The caller has already decided which credential resolves for this endpoint
    (``resolution``), whether an ``Authorization`` header will be attached
    (``delivery``) and whether the configuration can authenticate
    (``readiness``). All three come from the configuration owner, so the probe
    cannot form a second opinion about them.
    """

    secret = resolution.secret if resolution.ok else None
    endpoint = endpoint_label(config.base_url)
    # The probe asks the same endpoint the run uses, so it must send the same
    headers = request_headers(
        config.base_url,
        api_key=secret,
        headers={"Accept": "application/json"},
        keyless=readiness.keyless,
    )
    url = urljoin(config.base_url.rstrip("/") + "/", "models")
    models_endpoint = endpoint_label(url)
    started = clock()
    try:
        with http_client(timeout=PROBE_TIMEOUT_SECONDS) as client:
            response = client.get(url, headers=headers)
            latency = int((clock() - started).total_seconds() * 1000)
            status = response.status_code
            if status >= 400:
                upstream = redact_text(
                    upstream_error_text(response), (secret,) if secret else ()
                )
                return ConnectionProbe(
                    reachable=False,
                    http_status=status,
                    latency_ms=latency,
                    model_ids=(),
                    message=models_probe_failure_message(
                        status=status,
                        upstream=upstream,
                        provider_name=config.name,
                        provider_id=config.id,
                        model_id=config.current_model_id,
                        base_url=config.base_url,
                    ),
                    auth=readiness,
                    provider_id=config.id,
                    provider_name=config.name,
                    model_id=config.current_model_id,
                    endpoint=endpoint,
                    models_endpoint=models_endpoint,
                    auth_delivery=delivery,
                )
            model_ids = extract_model_ids(response)
            if not verify_chat:
                return ConnectionProbe(
                    reachable=True,
                    http_status=status,
                    latency_ms=latency,
                    model_ids=model_ids,
                    message=f"HTTP {status}，模型列表可访问（未验证对话）",
                    auth=readiness,
                    chat_verified=False,
                    chat_http_status=None,
                    chat_message="模型列表可访问，未验证对话（不会产生模型用量）",
                    chat_error_code=None,
                    provider_id=config.id,
                    provider_name=config.name,
                    model_id=config.current_model_id,
                    endpoint=endpoint,
                    models_endpoint=models_endpoint,
                    auth_delivery=delivery,
                )
            if (
                config.current_model_id
                and model_ids
                and config.current_model_id not in model_ids
            ):
                # The provider just told us which models exist. Asking for one
                # that is not there can only produce a 404, so the honest answer
                # costs no request and no tokens.
                not_listed = model_not_in_list_message(
                    config.current_model_id, len(model_ids)
                )
                return ConnectionProbe(
                    reachable=True,
                    http_status=status,
                    latency_ms=latency,
                    model_ids=model_ids,
                    message=not_listed,
                    auth=readiness,
                    chat_verified=False,
                    chat_http_status=None,
                    chat_message=not_listed,
                    chat_error_code=MODEL_NOT_LISTED_CODE,
                    provider_id=config.id,
                    provider_name=config.name,
                    model_id=config.current_model_id,
                    endpoint=endpoint,
                    models_endpoint=models_endpoint,
                    auth_delivery=delivery,
                )
            chat = _chat_probe(
                client, config, headers, readiness=readiness, clock=clock,
                delivery=delivery,
            )
            return ConnectionProbe(
                reachable=True,
                http_status=status,
                latency_ms=latency,
                model_ids=model_ids,
                message=f"HTTP {status}，对话可用" if chat.verified else chat.message,
                auth=readiness,
                chat_verified=chat.verified,
                chat_http_status=chat.http_status,
                chat_latency_ms=chat.latency_ms,
                chat_message=chat.message,
                chat_error_code=chat.error_code,
                provider_id=config.id,
                provider_name=config.name,
                model_id=config.current_model_id,
                endpoint=endpoint,
                models_endpoint=models_endpoint,
                chat_endpoint=chat.endpoint or None,
                auth_delivery=delivery,
            )
    except httpx.HTTPError as exc:
        return ConnectionProbe(
            reachable=False,
            http_status=None,
            latency_ms=None,
            model_ids=(),
            message=models_probe_failure_message(
                status=None,
                upstream="",
                provider_name=config.name,
                provider_id=config.id,
                model_id=config.current_model_id,
                base_url=config.base_url,
                exc_name=type(exc).__name__,
            ),
            auth=readiness,
            provider_id=config.id,
            provider_name=config.name,
            model_id=config.current_model_id,
            endpoint=endpoint,
            models_endpoint=models_endpoint,
            auth_delivery=delivery,
        )


def _record_probe_result(
    *,
    config: ProviderConfig,
    started_at: datetime,
    ended_at: datetime,
    status: str,
    usage: Mapping[str, object] | None = None,
) -> None:
    """Account for one chat probe the provider actually received."""

    from app.services import model_access

    model_access.record_probe_call(
        config=config,
        started_at=started_at,
        ended_at=ended_at,
        status=status,
        usage=usage,
    )


def _probe_usage(response: Any) -> Mapping[str, object] | None:
    """The measured token counts a probe reply's own usage object carried."""

    try:
        payload = response.json()
    except (ValueError, TypeError, AttributeError):
        return None
    if not isinstance(payload, Mapping):
        return None
    usage = payload.get("usage")
    if not isinstance(usage, Mapping):
        return None
    measured = {
        str(key): value
        for key, value in usage.items()
        if key
        in {"prompt_tokens", "completion_tokens", "total_tokens"}
        and type(value) is int
        and value >= 0
    }
    return measured or None


def _record_chat_failure(
    *,
    config: ProviderConfig,
    started_at: datetime,
    ended_at: datetime,
    reason: str,
    position: str,
    http_status: int | None,
) -> None:
    """One structured record for a refused chat probe (#524 F2).

    The probe never parses a reply body (it asks for one token and throws it
    away), so it has no ``finish_reason`` or usage to report; the shared owner
    prints ``-`` there and keeps the shape identical to every other call.

    ``model_id`` prints only if it is one of the ids this provider's
    configuration declares: a model id is a configuration value, so the set
    that decides it comes from the configuration and not from a shape test that
    a credential would also pass (#524 F2).
    """
    model_call_record.record_failure(
        entry=CHAT_PROBE.action,
        model_id=config.current_model_id,
        known_model_ids=frozenset(model.id for model in config.models),
        started_at=started_at,
        ended_at=ended_at,
        elapsed_ms=max(0, int((ended_at - started_at).total_seconds() * 1000)),
        reason=reason,
        position=position,
        http_status=http_status,
    )


def _chat_probe(
    client: Any,
    config: ProviderConfig,
    headers: Mapping[str, str],
    *,
    readiness: ProviderAuthReadiness,
    clock: Callable[[], datetime],
    delivery: str = AUTH_DELIVERY_SENT,
) -> ChatVerification:
    """One ``max_tokens=1`` completion; the only proof a run can talk.

    Two states are not worth a request, and both are the same judgement the run
    path already makes before it starts a runtime:

    * no current model - there is nothing to ask for;
    * :attr:`ProviderAuthReadiness.ready` is false - ``run`` refuses this
      configuration (``run_credential_delivery.resolve_snapshot_credential``)
      rather than send an unauthenticated request, so a 401 here would read as
      "the key was refused" when in fact none was sent (#173).

    ``delivery`` is passed through to the failure sentence, so a 401 that never
    carried a key does not get read as a rejected key.
    """

    if not config.current_model_id:
        return ChatVerification(
            verified=False,
            http_status=None,
            message="模型列表可读，未验证对话：没有当前模型",
            error_code=None,
        )
    if not readiness.ready:
        return ChatVerification(
            verified=False,
            http_status=None,
            message=(
                "模型列表可读，未验证对话：已保存的密钥属于另一个服务地址，请重新填写 Key"
                if delivery == AUTH_DELIVERY_MISMATCH
                else "模型列表可读，未验证对话：缺少可用凭据"
            ),
            error_code=None,
        )
    url = urljoin(config.base_url.rstrip("/") + "/", "chat/completions")
    endpoint = endpoint_label(url)
    body = {
        "model": config.current_model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": CHAT_PROBE.max_tokens,
    }
    started_at = clock()
    try:
        response = client.post(
            url,
            headers=headers,
            json=body,
            timeout=CHAT_PROBE.timeout_seconds,
        )
    except httpx.HTTPError as exc:
        failed_at = clock()
        _record_chat_failure(
            config=config,
            started_at=started_at,
            ended_at=failed_at,
            reason=type(exc).__name__,
            position=model_call_record.POSITION_REQUEST,
            http_status=None,
        )
        _record_probe_result(
            config=config,
            started_at=started_at,
            ended_at=failed_at,
            status="error",
        )
        failure = classify_provider_error(
            message=None, http_status=None, model_id=config.current_model_id
        )
        return ChatVerification(
            verified=False,
            http_status=None,
            message=(
                "模型列表可读，但对话请求没有拿到响应" f"（{type(exc).__name__}）"
            ),
            error_code=failure.domain_code,
            endpoint=endpoint,
            latency_ms=max(0, int((failed_at - started_at).total_seconds() * 1000)),
        )
    ended_at = clock()
    chat_latency_ms = max(0, int((ended_at - started_at).total_seconds() * 1000))
    status = response.status_code
    if status < 400:
        _record_probe_result(
            config=config,
            started_at=started_at,
            ended_at=ended_at,
            status="ok",
            usage=_probe_usage(response),
        )
        return ChatVerification(
            verified=True,
            http_status=status,
            message=f"HTTP {status}，对话可用",
            error_code=None,
            endpoint=endpoint,
            latency_ms=chat_latency_ms,
        )
    failure = classify_provider_error(
        message=upstream_error_text(response),
        http_status=status,
        model_id=config.current_model_id,
    )
    # A refused probe is a failed direct model call too: it leaves the same
    # record the learner-facing paths do (#524 F2), so "test connection" and a
    # 502 at question time can be read side by side.
    _record_chat_failure(
        config=config,
        started_at=started_at,
        ended_at=ended_at,
        reason=failure.domain_code,
        position=model_call_record.POSITION_HTTP,
        http_status=status,
    )
    _record_probe_result(
        config=config,
        started_at=started_at,
        ended_at=ended_at,
        status="error",
    )
    return ChatVerification(
        verified=False,
        http_status=status,
        message=chat_failure_message(
            failure.kind,
            status,
            model_id=config.current_model_id,
            auth_delivery=delivery,
        ),
        error_code=failure.domain_code,
        endpoint=endpoint,
    )


__all__ = [
    "CHAT_PROBE_TIMEOUT_SECONDS",
    "PROBE_TIMEOUT_SECONDS",
    "ChatVerification",
    "ConnectionProbe",
    "probe_connection",
]
