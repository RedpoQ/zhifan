"""Resolve a model client from the currently selected, persisted provider.

Whether a configuration may be asked for an event stream is decided in exactly
two ways, and never by a substring of a display name or of the URL:

* :data:`STREAMING_HOSTS` names the endpoints whose chat API documents a streamed
  reply. The hostname is compared exactly after normalisation, so a custom
  OpenAI-compatible proxy - however it is named, and whatever path it serves -
  never inherits the claim (#1230 review);
* :data:`STREAMING_OPT_IN_ENV` lets an operator declare that a configuration does
  stream when it is not on that list. A prose claim about an unknown endpoint is a
  guess; an explicit declaration is a fact someone can be held to.

Everything else keeps the plain JSON request it always sent, which is still read
correctly if the endpoint answers with one JSON body.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

import contextlib

from app.services.agent import settings_service as agent_settings
from app.services.agent import wiring
from app.services.agent.direct_usage import (
    DOCUMENT_ASK_CALL_SOURCE,
    PROBE_CALL_SOURCE,
    source_for_action,
)
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.provider_service import CREDENTIAL_KEYLESS, ProviderConfig
from app.services.agent.run_credential_delivery import KEYLESS_AUTH_PLACEHOLDER
from app.services import live_reply
from app.services.llm_client import DeepSeekClient, LLMClient

logger = logging.getLogger(__name__)

CODE = "MODEL_NOT_CONFIGURED"
SETTINGS_PATH = "/settings?tab=settings-learning"
UNAVAILABLE_MESSAGE = (
    "还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。"
)

STREAMING_HOSTS = frozenset(
    {
        "api.deepseek.com",
        "api.moonshot.cn",
        "api.openai.com",
        "api.siliconflow.cn",
        "api.siliconflow.com",
    }
)

STREAMING_OPT_IN_ENV = "ZHIFAN_LLM_STREAM_ENDPOINTS"


@dataclass(frozen=True, slots=True)
class ModelAccess:
    """The resolved client and its provenance, or the reason it is unavailable.

    ``snapshot`` is the frozen provider/model configuration the access resolved,
    present when it is ready. A caller that spends a model call records it from
    here, so the accounting row carries the provider, model and endpoint the call
    actually used.
    """

    ready: bool
    client: LLMClient | None = None
    provenance: str | None = None
    reason: str | None = None
    message: str = ""
    model_id: str | None = None
    snapshot: RuntimeConfigSnapshot | None = None


class ModelUnavailable(Exception):
    """No model can be called. ``reason`` says what the user has to do."""

    code = CODE

    def __init__(
        self,
        reason: str,
        message: str = UNAVAILABLE_MESSAGE,
        *,
        settings_path: str = SETTINGS_PATH,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.settings_path = settings_path

    def body(self) -> dict[str, str]:
        return {
            "code": self.code,
            "reason": self.reason,
            "message": self.message,
            "settingsPath": self.settings_path,
        }


def resolve(
    services: wiring.AgentServices | None = None,
    *,
    conversation_id: str | None = None,
    streaming: bool = False,
    on_fragment: Callable[[str], None] | None = None,
) -> ModelAccess:
    """Read the provider rows and resolve auth for the selected configuration.

    ``conversation_id`` is the conversation the caller is in, handed to the client
    so its requests follow it (``None`` = no conversation context, so
    :mod:`app.services.provider_headers` uses the process-wide id).

    ``streaming`` is the caller's protocol request, and it defaults to *no*: only
    a caller that reads a reply fragment by fragment may ask for it, because the
    transport shape of every other action is a plain JSON body and switching them
    all at once would change what every consumer must parse. A configuration that
    cannot stream is answered with the ordinary client even when a caller asks -
    :func:`_supports_streaming` owns that judgement, so no call site repeats it.

    ``on_fragment`` is where a streamed reply's text goes. It is the caller's own
    sink and carries text only, so this module never learns what the caller
    accumulates (the explainer's first readable block today, a practice pack's
    later). A caller that lays no sink keeps ``streaming=False`` by construction:
    asking for a stream with nowhere to put it would just be the plain protocol
    with an extra header.
    """
    services = services if services is not None else wiring.peek_services()
    if services is None:
        return _unavailable(agent_settings.REASON_NO_PROFILE)
    try:
        configs = services.providers.list()
        selection = services.settings.selection([config.id for config in configs])
        selected = next(
            (config for config in configs if config.id == selection.selected_provider_id),
            None,
        )
        if selected is None:
            return _unavailable(
                agent_settings.resolve_reason(
                    runtime_ready=True,
                    profile_ready=bool(configs),
                    selected_provider_id=selection.selected_provider_id,
                    credential_ready=False,
                ) or agent_settings.REASON_NO_ACTIVE_PROVIDER
            )
        auth = services.providers.authentication_for(selected)
        api_key = auth.secret if auth.ok else None
        if auth.status == CREDENTIAL_KEYLESS:
            api_key = KEYLESS_AUTH_PLACEHOLDER
        if not api_key:
            return _unavailable(agent_settings.REASON_NO_CREDENTIAL)
        snapshot = RuntimeConfigSnapshot(
            provider_profile_id=selected.id,
            provider=selected.name,
            model_id=selected.current_model_id,
            base_url=selected.base_url,
            credential_ref=selected.credential_ref or "",
            protocol=getattr(selected, "protocol", "openai-compatible"),
            keyless_allowed=auth.status == CREDENTIAL_KEYLESS,
        )
        return ModelAccess(
            ready=True,
            client=DeepSeekClient(
                api_key=api_key,
                base_url=selected.base_url,
                model=selected.current_model_id,
                stream=bool(streaming)
                and on_fragment is not None
                and _supports_streaming(selected),
                on_fragment=on_fragment,
                on_reply_start=getattr(on_fragment, "reset", None),
                conversation_id=conversation_id,
                on_settled=_settled_recorder(snapshot),
            ),
            provenance=selected.id,
            model_id=selected.current_model_id,
            snapshot=snapshot,
        )
    except Exception as exc:  # noqa: BLE001 - an availability read must not 500
        logger.debug("model access could not read provider configuration: %s", type(exc).__name__)
        return _unavailable(agent_settings.REASON_NO_PROFILE)


def _unavailable(reason: str) -> ModelAccess:
    return ModelAccess(ready=False, reason=reason, message=UNAVAILABLE_MESSAGE)


def require_client(
    conversation_id: str | None = None,
    *,
    streaming: bool = False,
    on_fragment: Callable[[str], None] | None = None,
) -> tuple[LLMClient, str]:
    """The client and its provenance, or :class:`ModelUnavailable`.

    ``conversation_id`` is the conversation this caller's requests belong to
    (#520): a caller inside one passes its id, so the gateway bills and
    rate-limits that conversation instead of the process -- the same value the DSH
    run path pins for the same conversation. Which endpoints need the header, and
    which value wins, stays in :mod:`app.services.provider_headers`
    (:func:`~app.services.provider_headers.session_id_for`); this function only
    hands the conversation over, and ``None`` (a caller with no conversation
    context) is the behaviour every caller had before #520.
    """

    access = require_access(
        conversation_id=conversation_id, streaming=streaming, on_fragment=on_fragment
    )
    if access.client is None:
        raise ModelUnavailable(
            access.reason or agent_settings.REASON_NO_PROFILE, access.message
        )
    return access.client, access.provenance or "unknown"


def client_for_attempt(
    *, conversation_id: str | None = None
) -> tuple[LLMClient, str]:
    """The client one generation attempt reads its reply with.

    This is the single place that answers "may this action's reply arrive as
    text". It is asked by the explainer generation path (#1230) and will be asked
    by the practice pack (#1231), so it lives beside the availability judgement
    rather than inside either action:

    * an attempt whose owning module bound no live sink (a synchronous route, a
      request nobody polls) keeps the plain JSON protocol, because there is
      nothing to show early;
    * the sink belongs to the caller (:mod:`app.services.live_reply`), and this
      module only forwards its callable, so no action's content rules leak into
      the transport;
    * whether the *provider* may stream is :func:`_supports_streaming`'s call,
      and a provider outside that set is read with the plain protocol even when a
      sink is bound.
    """
    live = live_reply.running()
    return require_client(
        conversation_id=conversation_id,
        streaming=live is not None,
        on_fragment=live,
    )


def _streaming_host(base_url: str) -> str:
    """The bare hostname of ``base_url``, lowercased; empty when unreadable."""
    try:
        host = urlparse((base_url or "").strip()).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _opted_in_hosts() -> frozenset[str]:
    """Hostnames an operator declared streamable, comma separated.

    Reading it here rather than at each call site keeps the decision in one place,
    and a malformed value simply adds no host - a typo must not silently widen what
    is allowed to stream.
    """
    raw = os.environ.get(STREAMING_OPT_IN_ENV, "")
    return frozenset(
        host.strip().lower().rstrip(".") for host in raw.split(",") if host.strip()
    )


def _supports_streaming(selected: ProviderConfig) -> bool:
    """Whether this stored configuration may be asked for an event stream.

    The answer is about the *endpoint*, never about how the provider row is
    labelled: a self-hosted proxy can be named "openai" without implementing
    ``stream``, and a gateway can serve ``/v1`` under a host that is not on the
    list. So the hostname must match :data:`STREAMING_HOSTS` exactly, or the
    operator must have declared it in :data:`STREAMING_OPT_IN_ENV`.

    This is a shape judgement, not a retry policy: a provider that matches and
    then answers with one JSON body is still read correctly, and a refusal is an
    error rather than a second request.
    """
    host = _streaming_host(selected.base_url)
    if not host:
        return False
    return host in STREAMING_HOSTS or host in _opted_in_hosts()


def require_access(
    conversation_id: str | None = None,
    *,
    streaming: bool = False,
    on_fragment: Callable[[str], None] | None = None,
) -> ModelAccess:
    """The resolved access, or :class:`ModelUnavailable`.

    Callers that also record the call they are about to make need the snapshot,
    not just the client; this returns the object both live on.
    """

    access = resolve(
        conversation_id=conversation_id, streaming=streaming, on_fragment=on_fragment
    )
    if not access.ready or access.client is None:
        raise ModelUnavailable(
            access.reason or agent_settings.REASON_NO_PROFILE, access.message
        )
    return access


def _settled_recorder(snapshot: RuntimeConfigSnapshot):
    """One direct attempt recorder bound to the configuration it actually used."""

    def record(
        *,
        action: str,
        usage: Mapping[str, object] | None,
        started_at: datetime,
        ended_at: datetime,
        status: str,
    ) -> None:
        source = source_for_action(action)
        if source is None or source == DOCUMENT_ASK_CALL_SOURCE:
            return
        record_snapshot_call(
            snapshot=snapshot,
            source=source,
            usage=usage,
            started_at=started_at,
            ended_at=ended_at,
            status=status,
        )

    return record


def response_usage(client: object) -> Mapping[str, object] | None:
    """The measured token counts the client's last reply carried, if any."""

    metadata = getattr(client, "last_response_metadata", None)
    if not isinstance(metadata, Mapping):
        return None
    usage = metadata.get("tokenUsage")
    return usage if isinstance(usage, Mapping) and usage else None


def record_snapshot_call(
    *,
    snapshot: RuntimeConfigSnapshot,
    source: str,
    started_at: datetime,
    status: str,
    ended_at: datetime | None = None,
    usage: Mapping[str, object] | None = None,
) -> None:
    """Write one settled direct call through the one accounting owner.

    The row shape, cost estimate and honesty rules stay in
    :mod:`app.services.agent.usage_service`; this function only resolves the
    services and hands over the snapshot that call actually used.
    """

    services = wiring.peek_services()
    if services is None:
        logger.debug("model call not recorded: agent services are not assembled")
        return
    with contextlib.suppress(Exception):
        services.usage.record_call(
            run_id=None,
            config=snapshot,
            usage=usage,
            started_at=started_at,
            ended_at=ended_at,
            status=status,
            source=source,
        )


def record_probe_call(
    *,
    config: ProviderConfig,
    started_at: datetime,
    ended_at: datetime,
    status: str,
    usage: Mapping[str, object] | None = None,
) -> None:
    """Record the one chat request a connection probe actually sent."""

    record_snapshot_call(
        snapshot=RuntimeConfigSnapshot(
            provider_profile_id=config.id,
            provider=config.name,
            model_id=config.current_model_id,
            base_url=config.base_url,
            credential_ref=config.credential_ref or "",
            protocol=getattr(config, "protocol", "openai-compatible"),
        ),
        source=PROBE_CALL_SOURCE,
        usage=usage,
        started_at=started_at,
        ended_at=ended_at,
        status=status,
    )


def record_call(
    *,
    access: ModelAccess,
    started_at: datetime,
    status: str,
    source: str,
    ended_at: datetime | None = None,
    usage: Mapping[str, object] | None = None,
) -> None:
    """Hand one settled model call to the accounting owner.

    ``app.services.agent.usage_service`` owns the row shape, the cost estimate and
    the honesty rules; this only resolves the services and passes the snapshot
    that call actually used. A caller whose access has no snapshot records
    nothing rather than inventing a provider or a model.
    """

    if access.snapshot is None:
        return
    record_snapshot_call(
        snapshot=access.snapshot,
        source=source,
        usage=usage,
        started_at=started_at,
        ended_at=ended_at,
        status=status,
    )


def client_if_available() -> LLMClient | None:
    """The client for callers that can report unavailable themselves."""

    access = resolve()
    return access.client if access.ready else None


__all__ = [
    "CODE",
    "SETTINGS_PATH",
    "UNAVAILABLE_MESSAGE",
    "ModelAccess",
    "ModelUnavailable",
    "STREAMING_HOSTS",
    "STREAMING_OPT_IN_ENV",
    "client_for_attempt",
    "client_if_available",
    "record_call",
    "record_probe_call",
    "record_snapshot_call",
    "require_access",
    "require_client",
    "resolve",
    "response_usage",
]
