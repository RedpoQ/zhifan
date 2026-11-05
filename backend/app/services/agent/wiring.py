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

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Callable, Mapping

from app.services.agent.action_dispatcher import ActionDispatcher
from app.services.agent.agent_store import AgentStore
from app.services.agent.authorization import AuthorizationService
from app.services.agent.conversation_service import ConversationService
from app.services.agent.fake_runtime import ConfigurableRuntimeProvider
from app.services.agent.run_service import AgentError, RunLimits, RunService
from app.services.agent.tool_catalog import ToolCatalog, ToolContext, build_default_catalog
from app.services.agent.usage_service import (
    PriceEntry,
    ProviderProfileRegistry,
    UsageService,
)

_LOCK = RLock()
_SERVICES: "AgentServices | None" = None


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
    runtimes: ConfigurableRuntimeProvider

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
    prices: Mapping[str, PriceEntry] | None = None,
    revision_reader: Callable[[ToolContext, str], int | None] | None = None,
    catalog: ToolCatalog | None = None,
) -> AgentServices:
    resolved_clock = clock or (lambda: datetime.now(UTC))
    # Built before the run service: the run service accounts every settled run
    # through it (one provider_call row per run, from that run's own events).
    usage = UsageService(store, prices=prices, clock=resolved_clock)
    runs = RunService(
        store,
        clock=resolved_clock,
        id_factory=id_factory,
        limits=limits,
        usage_recorder=usage,
    )
    authorizations = AuthorizationService(store, clock=resolved_clock)
    resolved_catalog = catalog or build_default_catalog()
    context = ToolContext(db_path=db_path)
    dispatcher = ActionDispatcher(
        store=store,
        runs=runs,
        authorizations=authorizations,
        catalog=resolved_catalog,
        context=context,
        clock=resolved_clock,
        revision_reader=revision_reader,
    )
    return AgentServices(
        store=store,
        runs=runs,
        authorizations=authorizations,
        catalog=resolved_catalog,
        context=context,
        dispatcher=dispatcher,
        conversations=ConversationService(store, clock=resolved_clock),
        usage=usage,
        profiles=profiles or ProviderProfileRegistry(),
        runtimes=runtimes or ConfigurableRuntimeProvider(),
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
