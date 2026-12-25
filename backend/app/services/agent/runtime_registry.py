"""The process-wide runtime registry the composition root hands to a run.

Why a module of its own: the registry is a production component (``wiring``
builds one for every composition), and it is the one owner of the facts a
request thread reads - *which runtimes can run right now*, *whether the
startup assembly that decides that is still running*, and *what the last
assembly found*. It used to live beside
``FakeRuntime``, which is a test double; keeping the production lifecycle next to
a double made it look like the double owned the state.

The registry is deliberately the only mutable shared object here. A request
thread reads (``kinds``, ``assembly_state``), the startup assembly thread writes
(``claim_assembly``, ``register``, ``finish_assembly``), and there is no second
global to keep in sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from threading import RLock

from app.services.agent.policy_snapshot import DSH_RUNTIME_KIND, NATIVE_RUNTIME_KIND
from app.services.agent.runtime_adapter import RuntimeAssemblyState


class RuntimeSource(StrEnum):
    """Which source category the last assembly resolved a launch from.

    A category only: the resolved path, argv and environment stay in the
    assembly log, so a capability read never hands a private path to a client.
    """

    EXPLICIT = "explicit"
    ACTIVATED = "activated"
    PACKAGED = "packaged"
    BUNDLED = "bundled"
    IN_PROCESS = "in_process"


class RuntimeCompatibility(StrEnum):
    """What the last assembly decided about the runtime it found.

    ``compatible`` registered the runtime, ``incompatible`` refused it on a
    version/configuration probe, and ``unavailable`` could not assemble one at
    all (no executable, or the runtime tree could not be written).
    """

    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class RuntimeInfo:
    """The diagnostic summary of the last assembly attempt.

    ``version`` is ``None`` whenever no probe read a parseable release - an
    unknown version is never guessed. ``failed_step`` names the stage that
    rejected the attempt (``launch`` / ``prepare`` or one probe step) and is
    ``None`` when assembly succeeded.
    """

    kind: str | None = None
    version: str | None = None
    source: RuntimeSource | None = None
    compatibility: RuntimeCompatibility | None = None
    failed_step: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "version": self.version,
            "source": self.source.value if self.source is not None else None,
            "compatibility": (
                self.compatibility.value if self.compatibility is not None else None
            ),
            "failedStep": self.failed_step,
        }


PROBE_FAILURE_STEPS = frozenset({"version", "default-config", "effective-config"})


def dsh_runtime_info(
    version: str | None = None,
    source: RuntimeSource | None = None,
    *,
    failed_step: str | None = None,
) -> RuntimeInfo:
    """The DSH assembly outcome: the failed stage decides the compatibility.

    A probe stage rejecting the runtime is ``incompatible``; no executable or an
    unwritable runtime tree (``launch`` / ``prepare``) is ``unavailable``; no
    failed stage at all is ``compatible``. The rules live only here.
    """

    if failed_step is None:
        compatibility = RuntimeCompatibility.COMPATIBLE
    elif failed_step in PROBE_FAILURE_STEPS:
        compatibility = RuntimeCompatibility.INCOMPATIBLE
    else:
        compatibility = RuntimeCompatibility.UNAVAILABLE
    return RuntimeInfo(
        kind=DSH_RUNTIME_KIND,
        version=version,
        source=source,
        compatibility=compatibility,
        failed_step=failed_step,
    )


def native_runtime_info() -> RuntimeInfo:
    """The opt-in in-process adapter: no probe ran and nothing is versioned."""

    return RuntimeInfo(
        kind=NATIVE_RUNTIME_KIND,
        source=RuntimeSource.IN_PROCESS,
        compatibility=RuntimeCompatibility.COMPATIBLE,
    )


class ConfigurableRuntimeProvider:
    """Registers the runtime used by the composition root.

    The default registry is empty, so ``POST /api/agent/runs`` reports
    ``MODEL_NOT_CONFIGURED`` instead of pretending a run started. A composition
    that installs its own adapter (tests, an embedded runtime) keeps that adapter
    and never sees an assembly: ``assembly_state`` stays ``IDLE``.

    ``claim_assembly`` allows one background assembly at a time. A successful
    assembly keeps the slot. A failed attempt releases it for a retry.
    """

    def __init__(self) -> None:
        self._adapters: dict[str, object] = {}
        self._lock = RLock()
        self._assembly = RuntimeAssemblyState.IDLE
        # 最近一次装配失败的可读原因（成功时清空）。只在 ``no_runtime`` 时给 UI 用：
        # 一句"Agent 不可用"没有可操作性，用户看不出该修什么。
        self._assembly_detail: str | None = None
        self._runtime_info: RuntimeInfo | None = None

    def register(self, adapter: object) -> None:
        with self._lock:
            self._adapters[str(getattr(adapter, "kind"))] = adapter

    def get(self, kind: str | None = None):
        with self._lock:
            if kind is not None:
                return self._adapters.get(kind)
            if len(self._adapters) == 1:
                return next(iter(self._adapters.values()))
            return None

    def kinds(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._adapters))

    def capability_snapshot(self) -> tuple[bool, RuntimeAssemblyState]:
        with self._lock:
            return bool(self._adapters), self._assembly

    @property
    def assembly_detail(self) -> str | None:
        """Why the last assembly ended ``failed``; ``None`` when it never failed."""

        with self._lock:
            return self._assembly_detail

    def note_assembly_detail(self, detail: str | None) -> None:
        """Record (or clear) the reason the current assembly is failing."""

        with self._lock:
            self._assembly_detail = detail

    @property
    def runtime_info(self) -> RuntimeInfo | None:
        """The last finished assembly attempt's summary; ``None`` until one ends."""

        with self._lock:
            return self._runtime_info

    def note_runtime_info(self, info: RuntimeInfo | None) -> None:
        """Record the summary of the attempt that just ended."""

        with self._lock:
            self._runtime_info = info

    @property
    def assembly_state(self) -> RuntimeAssemblyState:
        with self._lock:
            return self._assembly

    def claim_assembly(self) -> bool:
        """Claim a first or retried assembly when no adapter is installed."""

        with self._lock:
            if self._adapters or self._assembly not in (
                RuntimeAssemblyState.IDLE, RuntimeAssemblyState.FAILED
            ):
                return False
            self._assembly = RuntimeAssemblyState.LOADING
            self._assembly_detail = None
            self._runtime_info = None
            return True

    def finish_assembly(self, *, assembled: bool, detail: str | None = None) -> None:
        """Publish the outcome of an assembly claimed by this process.

        ``detail`` is kept only for a failure: a successful assembly must not carry
        a stale reason from an earlier attempt. ``runtime_info`` stays whatever the
        finishing attempt noted, because both outcomes have a summary worth keeping.
        """

        with self._lock:
            self._assembly = (
                RuntimeAssemblyState.READY if assembled else RuntimeAssemblyState.FAILED
            )
            if assembled:
                self._assembly_detail = None
            elif detail is not None:
                self._assembly_detail = detail


__all__ = [
    "PROBE_FAILURE_STEPS",
    "ConfigurableRuntimeProvider",
    "RuntimeCompatibility",
    "RuntimeInfo",
    "RuntimeSource",
    "dsh_runtime_info",
    "native_runtime_info",
]
