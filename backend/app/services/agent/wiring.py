"""Composition root for the agent services.

Why a wiring module: ``app/api/agent.py`` must stay thin (validate → call →
map errors) and must not import ``app.storage`` (gate G10). Building the object
graph—store, run service, event writer, authorizations, catalog, dispatcher,
conversations, usage—belongs here.

Default behaviour is deliberately "not wired": nothing durable exists for agent
tables until W1 lands ``agent_repository.py``. Until then
:func:`get_services` raises :class:`AgentUnavailable` (``SOURCE_UNAVAILABLE``)
so every endpoint fails visibly instead of accepting runs that would be lost
with the process. Tests and the eventual product composition call
:func:`configure` with a real store.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.agent_store import AgentStore
from app.services.agent.authorization import AuthorizationService
from app.services.agent.conversation_service import (
    ConversationRunRecorder,
    ConversationService,
)
from app.services.agent.provider_connectivity import ProviderConnectivityProbe
from app.services.agent.provider_service import ProviderConfigService
from app.services.agent.run_service import AgentError, RunLimits, RunService
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.settings_service import AgentSettingsService
from app.services.agent.tools import ToolCatalog, ToolContext, build_default_catalog
from app.services.agent.usage_service import (
    PriceSource,
    ProviderProfileRegistry,
    UsageService,
)
from app.services.teaching_activity_service import TeachingActivityLedger

_logger = logging.getLogger(__name__)

_LOCK = RLock()
_SERVICES: AgentServices | None = None


class AgentUnavailable(AgentError):
    """The composition root has no durable store (agent tables land with W1)."""

    code = "SOURCE_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class AgentServices:
    store: AgentStore
    runs: RunService
    authorizations: AuthorizationService
    catalog: ToolCatalog
    context: ToolContext
    dispatcher: ActionDispatcher
    conversations: ConversationService
    usage: UsageService
    profiles: ProviderProfileRegistry
    #: The owner of the persisted provider configuration the registry mirrors.
    providers: ProviderConfigService
    #: The one global selection (active provider) + the legacy-import mark.
    settings: AgentSettingsService
    #: The cached answer to "does the selected provider actually answer".
    connectivity: ProviderConnectivityProbe
    runtimes: ConfigurableRuntimeProvider
    teaching_activities: TeachingActivityLedger

    @property
    def persistence(self) -> str:
        return str(getattr(self.store, "persistence", "unspecified"))


def build_services(
    *,
    store: AgentStore,
    db_path: Path | str,
    clock: Callable[[], datetime] | None = None,
    id_factory: Callable[[], str] | None = None,
    limits: RunLimits | None = None,
    profiles: ProviderProfileRegistry | None = None,
    runtimes: ConfigurableRuntimeProvider | None = None,
    prices: PriceSource | None = None,
    revision_reader: Callable[[ToolContext, str], int | None] | None = None,
    catalog: ToolCatalog | None = None,
    confirmation_window_seconds: float | None = None,
    teaching_activities: TeachingActivityLedger | None = None,
) -> AgentServices:
    resolved_clock = clock or (lambda: datetime.now(UTC))
    # The registry the run service hands to a runtime is a projection of the
    # persisted provider table, so a restart keeps "which provider/model" and a
    # delete cannot leave a stale runnable profile behind.
    resolved_registry = profiles or ProviderProfileRegistry()
    providers = ProviderConfigService(
        db_path=db_path, registry=resolved_registry, clock=resolved_clock
    )
    if profiles is None:
        # Production assembly: the persisted configuration is the source of truth.
        # A test that injects its own registry keeps it untouched.
        try:
            providers.sync_registry()
        except Exception as exc:  # noqa: BLE001 - startup must not be blocked
            # An un-migrated or unreadable database leaves the registry empty,
            # which is the same "no provider configured" state the capability
            # endpoint already reports.
            _logger.warning(
                "persisted agent providers could not be loaded: %s", exc
            )
    # Built before the run service: every run freezes its tool selection against
    # this read-only catalog, and the dispatcher checks that same decision.
    resolved_catalog = catalog or build_default_catalog()
    resolved_teaching = (
        TeachingActivityLedger(db_path)
        if teaching_activities is None
        else teaching_activities
    )
    # Built before the run service: the run service accounts every settled run
    # through it (one provider_call row per run, from that run's own events).
    # Prices come from the provider service, so a price saved in settings applies
    # to the next run without a restart.
    usage = UsageService(store, prices=prices or providers, clock=resolved_clock)
    # The conversation owner supplies the transcript builder: it turns a settled
    # run's events into the assistant message record, which the store commits in
    # the same transaction as the terminal state.
    conversations = ConversationService(store, clock=resolved_clock)
    runs = RunService(
        store,
        clock=resolved_clock,
        id_factory=id_factory,
        limits=limits,
        usage_recorder=usage,
        message_recorder=ConversationRunRecorder(),
        tool_catalog=resolved_catalog,
        teaching_activities=resolved_teaching,
    )
    authorizations = AuthorizationService(store, clock=resolved_clock)
    context = ToolContext(db_path=db_path)
    dispatcher = ActionDispatcher(
        store=store,
        runs=runs,
        authorizations=authorizations,
        catalog=resolved_catalog,
        context=context,
        clock=resolved_clock,
        revision_reader=revision_reader,
        confirmation_window_seconds=confirmation_window_seconds,
    )
    settings = AgentSettingsService(db_path=db_path, clock=resolved_clock)
    return AgentServices(
        store=store,
        runs=runs,
        authorizations=authorizations,
        catalog=resolved_catalog,
        context=context,
        dispatcher=dispatcher,
        conversations=conversations,
        usage=usage,
        profiles=resolved_registry,
        providers=providers,
        settings=settings,
        # Built from the same two owners the capability endpoint reads, so the
        # probe cannot form a second opinion about which provider is selected.
        connectivity=ProviderConnectivityProbe(
            providers=providers, settings=settings, clock=resolved_clock
        ),
        runtimes=runtimes or ConfigurableRuntimeProvider(),
        teaching_activities=resolved_teaching,
    )


def configure(services: AgentServices) -> AgentServices:
    """Install the process-wide composition (called by the app or a test)."""

    global _SERVICES
    with _LOCK:
        _SERVICES = services
    return services


def reset() -> None:
    global _SERVICES
    with _LOCK:
        _SERVICES = None


def peek_services() -> AgentServices | None:
    with _LOCK:
        return _SERVICES


def get_services() -> AgentServices:
    services = peek_services()
    if services is None:
        raise AgentUnavailable(
            "agent persistence is not wired yet: the run/conversation tables "
            "land with W1, and no DSH runtime is authorized yet"
        )
    return services


__all__ = [
    "AgentServices",
    "AgentUnavailable",
    "build_services",
    "configure",
    "get_services",
    "peek_services",
    "reset",
]
