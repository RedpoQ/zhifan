"""Resolve a model client from the currently selected, persisted provider."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.services.agent import settings_service as agent_settings
from app.services.agent import wiring
from app.services.agent.provider_service import CREDENTIAL_KEYLESS
from app.services.agent.run_credential_delivery import KEYLESS_AUTH_PLACEHOLDER
from app.services.llm_client import DeepSeekClient, LLMClient

logger = logging.getLogger(__name__)

CODE = "MODEL_NOT_CONFIGURED"
SETTINGS_PATH = "/settings?tab=settings-learning"
UNAVAILABLE_MESSAGE = (
    "还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。"
)


@dataclass(frozen=True, slots=True)
class ModelAccess:
    """The resolved client and its provenance, or the reason it is unavailable."""

    ready: bool
    client: LLMClient | None = None
    provenance: str | None = None
    reason: str | None = None
    message: str = ""
    model_id: str | None = None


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
) -> ModelAccess:
    """Read the provider rows and resolve auth for the selected configuration.

    ``conversation_id`` is the conversation the caller is in, handed to the client
    so its requests follow it (``None`` = no conversation context, so
    :mod:`app.services.provider_headers` uses the process-wide id).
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
        return ModelAccess(
            ready=True,
            client=DeepSeekClient(
                api_key=api_key,
                base_url=selected.base_url,
                model=selected.current_model_id,
                stream=False,
                conversation_id=conversation_id,
            ),
            provenance=selected.id,
            model_id=selected.current_model_id,
        )
    except Exception as exc:  # noqa: BLE001 - an availability read must not 500
        logger.debug("model access could not read provider configuration: %s", type(exc).__name__)
        return _unavailable(agent_settings.REASON_NO_PROFILE)


def _unavailable(reason: str) -> ModelAccess:
    return ModelAccess(ready=False, reason=reason, message=UNAVAILABLE_MESSAGE)


def require_client(conversation_id: str | None = None) -> tuple[LLMClient, str]:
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

    access = resolve(conversation_id=conversation_id)
    if not access.ready or access.client is None:
        raise ModelUnavailable(
            access.reason or agent_settings.REASON_NO_PROFILE, access.message
        )
    return access.client, access.provenance or "unknown"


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
    "client_if_available",
    "require_client",
    "resolve",
]
