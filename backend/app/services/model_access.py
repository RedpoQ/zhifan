"""The one owner of "is a model available, and if not, why".

Why this module exists: three paths that send something to a model endpoint --
grounded AI tasks (:mod:`app.services.ai_learning_service`), question generation
(:mod:`app.services.question_service`) and document Q&A
(:mod:`app.api.documents`) -- each decided on their own whether a model was
configured, and each answered with its own code and its own sentence
(``AI_DISABLED`` / ``API_KEY_MISSING`` / ``PROVIDER_NOT_CONFIGURED`` /
``LLM_NOT_CONFIGURED``). A user could therefore be told four different things,
none of them the action that fixes it.

Rules this module keeps:

* **one judgement.** :func:`resolve` is the only place that answers the question.
  It never guesses: the **persisted** provider rows are the source (read from the
  database, never from the in-memory registry snapshot -- a process whose
  registry is stale must not silently switch credential source), and the legacy
  environment client is only consulted when *no* provider row exists at all
  (a pre-migration install, or a development/CI process that sets
  ``DEEPSEEK_API_KEY``). A provider that exists but cannot send is reported as
  such -- falling back to an environment key would send a credential the user
  did not select.
* **keyless is a configuration, not a gap.** A provider with no credential
  reference (a local gateway) is usable: these features send the same fixed
  non-secret placeholder the Agent run path sends
  (:data:`app.services.agent.run_credential_delivery.KEYLESS_AUTH_PLACEHOLDER`),
  so "no key stored" never turns into "go and type a key you do not have".
* **one reason vocabulary.** Reasons come from
  :mod:`app.services.agent.settings_service` (:data:`REASONS`), never from here.
  This module adds exactly one value, :data:`REASON_AI_DISABLED`, because a user
  who switched remote models off needs "turn it back on", not "configure one".
* **one sentence + one entry point.** :data:`UNAVAILABLE_MESSAGE` and
  :data:`SETTINGS_PATH` are what every caller shows. ``settingsPath`` travels in
  the body so a non-web client (IPC/scripts) can route without hard-coding the
  web route; the web client renders the same tab through
  ``frontend/src/lib/model-guidance.ts``.
* **no client, no call.** :func:`require_client` raises :class:`ModelUnavailable`
  before any request is prepared, so a caller cannot silently degrade into a
  local approximation of an answer. The API layer maps the error to the frozen
  code/status in one handler (``app/main.py``).
* **reads only.** Resolving availability reads the provider table and the
  credential file; it writes nothing and creates nothing (invariant 4).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.services.agent import settings_service as agent_settings
from app.services.agent import wiring
from app.services.agent.run_credential_delivery import KEYLESS_AUTH_PLACEHOLDER
from app.services.llm_client import (
    DeepSeekClient,
    LLMClient,
    LLMConfigurationError,
    create_llm_client_from_env,
    is_llm_enabled_from_env,
)

logger = logging.getLogger(__name__)

#: The frozen wire code every "no model" answer uses (503, see ``api/agent.py``).
CODE = "MODEL_NOT_CONFIGURED"

#: The settings entry a caller links to. One owner: callers send this string,
#: they do not spell a route.
SETTINGS_PATH = "/settings?tab=settings-learning"

#: One sentence for every provider-side reason. It names both halves of the
#: action (add **and** select) because ``no_profile`` / ``no_active_provider`` /
#: ``no_credential`` are three states of the same unfinished setup.
UNAVAILABLE_MESSAGE = (
    "还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。"
)

#: Remote models were switched off for this process; that is a different action.
REASON_AI_DISABLED = "ai_disabled"
DISABLED_MESSAGE = (
    "远程模型已被关闭（ZHIFAN_LLM_ENABLED=0）：开启后重试；无需模型的功能不受影响。"
)


@dataclass(frozen=True, slots=True)
class ModelAccess:
    """The resolved answer: a client to use, or the reason there is none."""

    ready: bool
    client: LLMClient | None = None
    #: ``provider id`` when the persisted configuration answered, ``"env"`` for
    #: the legacy environment client. Recorded in generation provenance, so it
    #: must be a fact, not a guess.
    provenance: str | None = None
    reason: str | None = None
    message: str = ""


class ModelUnavailable(Exception):
    """No model can be called. ``reason`` says what the user has to do.

    A domain error, not an HTTP one: the API layer maps it (one handler in
    ``app/main.py``) so every endpoint answers with the same body shape.
    """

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


def resolve() -> ModelAccess:
    """Is a model usable right now? Answered without writing anything."""

    if not is_llm_enabled_from_env():
        return ModelAccess(
            ready=False, reason=REASON_AI_DISABLED, message=DISABLED_MESSAGE
        )

    access = _provider_access()
    if access.reason is None:
        client = _client_for(access)
        if client is not None:
            return ModelAccess(ready=True, client=client, provenance=access.selected_id)
        # The endpoint is selected and its credential is readable, yet a client
        # cannot be built (a malformed stored key). Report it as a credential
        # problem instead of pretending nothing is configured.
        access = _ProviderAccess(
            selected_id=access.selected_id,
            reason=agent_settings.REASON_NO_CREDENTIAL,
        )

    reason = access.reason
    if reason == agent_settings.REASON_NO_PROFILE:
        # Nothing is configured at all: this is a pre-migration install or a
        # development process. The legacy environment client is the only
        # remaining source, and it is the same one the old paths used.
        legacy = _legacy_env_client()
        if legacy is not None:
            return ModelAccess(ready=True, client=legacy, provenance="env")

    return ModelAccess(ready=False, reason=reason, message=UNAVAILABLE_MESSAGE)


def require_client() -> tuple[LLMClient, str]:
    """The client and its provenance, or :class:`ModelUnavailable`.

    Callers use this instead of constructing a client, so "no model" can never
    be mistaken for "the model returned nothing".
    """

    access = resolve()
    if not access.ready or access.client is None:
        raise ModelUnavailable(
            access.reason or agent_settings.REASON_NO_PROFILE, access.message
        )
    return access.client, access.provenance or "unknown"


def client_if_available() -> LLMClient | None:
    """The client for callers that can report "unavailable" themselves."""

    access = resolve()
    return access.client if access.ready else None


# -- helpers ----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _ProviderAccess:
    """The persisted answer: which provider, which endpoint, which credential.

    ``api_key`` is a value, so it is hidden from ``repr`` and never logged; it
    exists only so an outbound request can authenticate.
    """

    selected_id: str | None
    base_url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    #: ``False`` for a keyless provider: the placeholder is sent, and the user is
    #: not asked for a credential they do not need.
    credential_required: bool = True
    reason: str | None = None


def _provider_access() -> _ProviderAccess:
    """Resolve the selected provider from the database, or say why not.

    ``providers.list()`` and ``settings.selection`` are the two public read
    entries; the credential judgement is ``providers.authentication_ready`` (the
    same one the capability endpoint uses). Nothing here consults the registry
    snapshot ``services.profiles.list()``: that snapshot is a cache, and the
    answer to "is a provider configured" must come from the persisted rows.
    """

    services = wiring.peek_services()
    if services is None:
        return _ProviderAccess(selected_id=None, reason=agent_settings.REASON_NO_PROFILE)
    try:
        configs = services.providers.list()
        selection = services.settings.selection([config.id for config in configs])
        selected = next(
            (config for config in configs if config.id == selection.selected_provider_id),
            None,
        )
        credential_ready = (
            selected is not None
            and services.providers.authentication_ready(selected.id)
        )
        reason = agent_settings.resolve_reason(
            # A model endpoint needs no agent runtime: "no_runtime" would send
            # the user to install something that cannot fix a missing key.
            runtime_ready=True,
            profile_ready=bool(configs),
            selected_provider_id=selection.selected_provider_id,
            credential_ready=credential_ready,
        )
        if selected is None:
            return _ProviderAccess(
                selected_id=selection.selected_provider_id,
                reason=reason or agent_settings.REASON_NO_ACTIVE_PROVIDER,
            )
        if reason is not None:
            return _ProviderAccess(selected_id=selected.id, reason=reason)
        if not selected.credential_ref:
            # Legal keyless provider (migration 0015): the run path sends the
            # same placeholder instead of an empty Authorization header.
            return _ProviderAccess(
                selected_id=selected.id,
                base_url=selected.base_url,
                model=selected.current_model_id,
                api_key=KEYLESS_AUTH_PLACEHOLDER,
                credential_required=False,
            )
        api_key = (services.providers.credential_value(selected) or "").strip()
        if not api_key:
            return _ProviderAccess(
                selected_id=selected.id,
                reason=agent_settings.REASON_NO_CREDENTIAL,
            )
        return _ProviderAccess(
            selected_id=selected.id,
            base_url=selected.base_url,
            model=selected.current_model_id,
            api_key=api_key,
        )
    except Exception as exc:  # noqa: BLE001 - an availability read must not 500
        logger.debug("model access: provider facts unreadable: %s", exc)
        return _ProviderAccess(selected_id=None, reason=agent_settings.REASON_NO_PROFILE)


def _client_for(access: _ProviderAccess) -> LLMClient | None:
    try:
        # No completion budget and no timeout here: both belong to the action that
        # makes the call (:mod:`app.services.model_budget`). A client-level default
        # is what gave four actions 2400/30 s on this path and 1200/30 s on the
        # environment path before #527.
        return DeepSeekClient(
            api_key=access.api_key,
            base_url=access.base_url,
            model=access.model,
            stream=False,
        )
    except LLMConfigurationError as exc:
        logger.debug("model access: provider client not constructible: %s", exc)
        return None


def _legacy_env_client() -> LLMClient | None:
    try:
        availability = create_llm_client_from_env()
    except LLMConfigurationError as exc:
        logger.debug("model access: legacy environment configuration invalid: %s", exc)
        return None
    return availability.client if availability.status == "configured" else None


__all__ = [
    "CODE",
    "DISABLED_MESSAGE",
    "ModelAccess",
    "ModelUnavailable",
    "REASON_AI_DISABLED",
    "SETTINGS_PATH",
    "UNAVAILABLE_MESSAGE",
    "client_if_available",
    "require_client",
    "resolve",
]
