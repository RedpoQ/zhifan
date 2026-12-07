"""Projection of the unified Agent provider configuration onto the old shape.

``/api/desktop/config*`` is kept as a **compatibility** read surface (one release
window, ADR §2.1/§8.5): the desktop shell and older clients still ask it what
"the model configuration" is. It is no longer a second store — the ``llm``
section it answers with is a projection of the same facts the Agent reads:

* which provider a run would use (``agent_settings.active_provider_id``, with the
  other candidates coming from the provider table through the registry), and
* whether that provider can authenticate, including keyless mode.

There is deliberately no fallback to ``config.json``'s ``llm`` section: falling
back would resurrect the second fact source and let the old card say "configured"
about a provider the Agent will never read. An install that has not migrated yet
therefore reads as unconfigured here, which is the honest answer.

``last_test_success`` / ``last_test_message`` have no equivalent column (a probe
is stateless in the provider model), so they are always ``None`` rather than
being carried over from the retired file.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.services.agent.provider_service import ProviderConfigService
from app.services.agent.settings_service import AgentSettingsService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class UnifiedLlmView:
    """What the legacy read surface may say about the unified configuration.

    Readiness and the presence of a readable saved credential are separate facts.
    """

    provider_id: str | None = None
    base_url: str = ""
    model: str = ""
    credential_configured: bool = False
    configured: bool = False


EMPTY_VIEW = UnifiedLlmView()


@dataclass(frozen=True, slots=True)
class ProbeTarget:
    """The endpoint a compatibility probe should talk to (no display fields).

    ``api_key`` is a value, so it is hidden from ``repr`` and must never be logged
    or returned; it exists only so an outbound request can authenticate.
    """

    provider_id: str
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)


def project_llm(
    *,
    profiles,
    providers: ProviderConfigService,
    settings: AgentSettingsService,
) -> UnifiedLlmView:
    """Project one provider's facts, or the empty view when none is selected."""

    selection = settings.selection([getattr(profile, "profile_id") for profile in profiles])
    if selection.selected_provider_id is None:
        return EMPTY_VIEW
    try:
        config = providers.get(selection.selected_provider_id)
    except Exception as exc:  # noqa: BLE001 - a compat read must not fail
        logger.debug("unified llm projection could not read the provider: %s", exc)
        return EMPTY_VIEW
    readiness = providers.auth_readiness_for(config)
    return UnifiedLlmView(
        provider_id=config.id,
        base_url=config.base_url,
        model=config.current_model_id,
        credential_configured=readiness.credential_readable,
        configured=readiness.ready,
    )


def probe_target(services=None) -> ProbeTarget | None:
    """The unified default target for the compatibility probes, or ``None``.

    ``/desktop/models/fetch`` and a body-less ``test-connection`` used to read the
    retired ``llm`` section as their default; after a migration that section can
    point at a different endpoint (and hold a different key) than the provider the
    Agent actually uses, so a probe would have exercised the wrong chain. There is
    no fallback: with no provider selected the answer is "no provider configured".
    """

    if services is None:
        from app.services.agent import wiring

        services = wiring.peek_services()
    if services is None:
        return None
    view = current_llm(services)
    if view.provider_id is None:
        return None
    try:
        config = services.providers.get(view.provider_id)
        auth = services.providers.authentication_for(config)
        secret = auth.secret if auth.ok else None
    except Exception as exc:  # noqa: BLE001 - a compat probe must not 500
        logger.debug("compat probe target could not be resolved: %s", exc)
        return None
    return ProbeTarget(
        provider_id=config.id,
        base_url=config.base_url,
        model=config.current_model_id,
        api_key=secret or "",
    )


def current_llm(services=None) -> UnifiedLlmView:
    """Project the process's composition; no composition reads as unconfigured."""

    if services is None:
        from app.services.agent import wiring

        services = wiring.peek_services()
    if services is None:
        return EMPTY_VIEW
    return project_llm(
        profiles=services.profiles.list(),
        providers=services.providers,
        settings=services.settings,
    )


__all__ = [
    "EMPTY_VIEW",
    "ProbeTarget",
    "UnifiedLlmView",
    "current_llm",
    "probe_target",
    "project_llm",
]
