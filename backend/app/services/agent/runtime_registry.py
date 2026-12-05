"""The process-wide runtime registry the composition root hands to a run.

Why a module of its own: the registry is a production component (``wiring``
builds one for every composition), and it is the one owner of two facts a
request thread reads - *which runtimes can run right now* and *whether the
startup assembly that decides that is still running*. It used to live beside
``FakeRuntime``, which is a test double; keeping the production lifecycle next to
a double made it look like the double owned the state.

The registry is deliberately the only mutable shared object here. A request
thread reads (``kinds``, ``assembly_state``), the startup assembly thread writes
(``claim_assembly``, ``register``, ``finish_assembly``), and there is no second
global to keep in sync.
"""

from __future__ import annotations

from threading import RLock

from app.services.agent.runtime_adapter import RuntimeAssemblyState


class ConfigurableRuntimeProvider:
    """Registers the runtime used by the composition root.

    The default registry is empty, so ``POST /api/agent/runs`` reports
    ``MODEL_NOT_CONFIGURED`` instead of pretending a run started. A composition
    that installs its own adapter (tests, an embedded runtime) keeps that adapter
    and never sees an assembly: ``assembly_state`` stays ``IDLE``.

    ``claim_assembly`` is the single-entry gate for the startup assembly: whoever
    wins starts the one background assembly, and every later caller is told to do
    nothing, so a repeated startup hook cannot register a second adapter.
    """

    def __init__(self) -> None:
        self._adapters: dict[str, object] = {}
        self._lock = RLock()
        self._assembly = RuntimeAssemblyState.IDLE
        # 最近一次装配失败的可读原因（成功时清空）。只在 ``no_runtime`` 时给 UI 用：
        # 一句"Agent 不可用"没有可操作性，用户看不出该修什么。
        self._assembly_detail: str | None = None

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
    def assembly_state(self) -> RuntimeAssemblyState:
        with self._lock:
            return self._assembly

    def claim_assembly(self) -> bool:
        """Take the one assembly slot; ``False`` when it was already taken."""

        with self._lock:
            if self._assembly is not RuntimeAssemblyState.IDLE:
                return False
            self._assembly = RuntimeAssemblyState.LOADING
            return True

    def finish_assembly(self, *, assembled: bool, detail: str | None = None) -> None:
        """Publish the outcome of an assembly claimed by this process.

        ``detail`` is kept only for a failure: a successful assembly must not carry
        a stale reason from an earlier attempt.
        """

        with self._lock:
            self._assembly = (
                RuntimeAssemblyState.READY if assembled else RuntimeAssemblyState.FAILED
            )
            if assembled:
                self._assembly_detail = None
            elif detail is not None:
                self._assembly_detail = detail


__all__ = ["ConfigurableRuntimeProvider"]
