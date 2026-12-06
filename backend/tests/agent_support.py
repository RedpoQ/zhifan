"""Shared helpers for the agent tests (deterministic clock, ids, composition)."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Mapping

from app.services.agent.agent_store import AgentStore
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_service import RunLimits
from app.services.agent.tools import ToolCatalog
from app.services.agent.usage_service import (
    PriceEntry,
    ProviderProfile,
    ProviderProfileRegistry,
)
from app.services.agent.wiring import AgentServices, build_services

START = datetime(2026, 11, 5, 12, 0, 0, tzinfo=UTC)


class MutableClock:
    """A clock the test moves; nothing here depends on wall time."""

    def __init__(self, start: datetime = START) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        self._now = self._now + timedelta(seconds=seconds)
        return self._now


class CounterIds:
    def __init__(self, prefix: str) -> None:
        self._prefix = prefix
        self._counter = itertools.count(1)

    def __call__(self) -> str:
        return f"{self._prefix}_{next(self._counter)}"


def default_profile(**overrides: object) -> ProviderProfile:
    values: dict[str, object] = {
        "profile_id": "profile-test",
        "provider": "deepseek-official",
        "model_id": "deepseek-v4-flash",
        "base_url": "https://api.deepseek.com",
        "protocol": "dsh-adapter",
        "credential_ref": "secret://deepseek/current",
        "capabilities": frozenset({"tools"}),
        "max_output_tokens": 4096,
        "timeout_seconds": 600,
    }
    values.update(overrides)
    return ProviderProfile(**values)  # type: ignore[arg-type]


def make_services(
    *,
    store: AgentStore | None = None,
    db_path: Path | str = Path("agent-test.sqlite3"),
    clock: MutableClock | None = None,
    runtime: FakeRuntime | None = None,
    profile: ProviderProfile | None = None,
    limits: RunLimits | None = None,
    prices: Mapping[str, PriceEntry] | None = None,
    catalog: ToolCatalog | None = None,
    revision_reader: Callable | None = None,
    confirmation_window_seconds: float | None = None,
) -> tuple[AgentServices, AgentStore, MutableClock]:
    resolved_store = store if store is not None else MemoryAgentStore()
    resolved_clock = clock if clock is not None else MutableClock()
    runtimes = ConfigurableRuntimeProvider()
    if runtime is not None:
        runtimes.register(runtime)
    profiles = ProviderProfileRegistry()
    if profile is not None:
        profiles.register(profile)
    services = build_services(
        store=resolved_store,
        db_path=db_path,
        clock=resolved_clock,
        limits=limits,
        profiles=profiles,
        runtimes=runtimes,
        prices=prices,
        catalog=catalog,
        revision_reader=revision_reader,
        id_factory=CounterIds("id"),
        confirmation_window_seconds=confirmation_window_seconds,
    )
    return services, resolved_store, resolved_clock


def all_states(store: AgentStore) -> Iterable[str]:
    from app.services.agent.runtime_adapter import RUN_STATE_ORDER

    return tuple(str(state) for state in RUN_STATE_ORDER)
