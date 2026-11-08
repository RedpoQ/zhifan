"""Deterministic test runtime.

Two modes, both fully scripted — no model, no network, no subprocess:

``script``   events are emitted synchronously inside ``start`` and the outcome
             is reported before ``start`` returns. This makes state-machine
             tests assert on a settled run without polling.
``hang``     ``start`` blocks on a threading.Event until ``cancel`` is called,
             which is how the cancellation path is exercised without sleeping.

``FakeRuntime`` never proves that a real runtime is integrated. Tests that use
it must not be reported as evidence for DSH acceptance (implementation plan
§7.4-7); the integration check is a separate, explicitly triggered run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Event, RLock, Thread
from typing import Callable, Mapping, Sequence

from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunHandle,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartRequest,
)


@dataclass(frozen=True, slots=True)
class ScriptedEvent:
    type: EventType
    payload: Mapping[str, object] = field(default_factory=dict)


def text(value: str) -> ScriptedEvent:
    return ScriptedEvent(EventType.TEXT_DELTA, {"text": value})


def tool_proposed(name: str, **payload: object) -> ScriptedEvent:
    return ScriptedEvent(EventType.TOOL_PROPOSED, {"tool": name, **payload})


def tool_result(name: str, ok: bool = True, **payload: object) -> ScriptedEvent:
    return ScriptedEvent(EventType.TOOL_RESULT, {"tool": name, "ok": ok, **payload})


class _Callbacks(RuntimeCallbacks):
    def __init__(self, on_event, on_finished) -> None:
        self._on_event = on_event
        self._on_finished = on_finished

    def on_event(self, draft: RuntimeEventDraft) -> None:
        self._on_event(draft)

    def on_finished(self, outcome: RuntimeOutcome) -> None:
        self._on_finished(outcome)


class FakeRuntime:
    """In-process runtime used only by tests and the deterministic composition."""

    kind = "fake"

    def __init__(
        self,
        *,
        mode: str = "script",
        script: Sequence[ScriptedEvent] = (),
        outcome: RuntimeOutcome | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if mode not in {"script", "hang"}:
            raise ValueError("mode must be 'script' or 'hang'")
        self._mode = mode
        self._script = tuple(script)
        self._outcome = outcome or RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="done"
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = RLock()
        self._handle: RunHandle | None = None
        self._alive = False
        self._cancelled = False
        self._release = Event()
        self._thread: Thread | None = None
        self.start_requests: list[RuntimeStartRequest] = []
        self.cancel_reasons: list[str] = []
        self.closed: list[str] = []

    # -- adapter API -----------------------------------------------------
    def start(
        self, request: RuntimeStartRequest, callbacks: RuntimeCallbacks
    ) -> RunHandle:
        with self._lock:
            if self._handle is not None:
                raise RuntimeError("FakeRuntime serving one run supports a single start")
            handle = RunHandle(run_id=request.run_id, kind=self.kind, native_id="fake-1")
            self._handle = handle
            self._alive = True
            self.start_requests.append(request)
        if self._mode == "script":
            self._run_script(callbacks)
        else:
            self._thread = Thread(
                target=self._run_until_cancelled, args=(callbacks,), daemon=True
            )
            self._thread.start()
        return handle

    def cancel(self, handle: RunHandle, *, reason: str) -> None:
        with self._lock:
            self._cancelled = True
            self.cancel_reasons.append(reason)
        # Releasing the event is what "terminate the runtime" means here.
        self._release.set()

    def close(self, handle: RunHandle, *, timeout_seconds: float) -> None:
        self._release.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout_seconds)
        with self._lock:
            self._alive = False
            self.closed.append(handle.run_id)

    def is_alive(self, handle: RunHandle) -> bool:
        with self._lock:
            return self._alive and not self._cancelled

    # -- internals -------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def _emit(self, callbacks: RuntimeCallbacks, event: ScriptedEvent) -> None:
        callbacks.on_event(RuntimeEventDraft(type=event.type, payload=dict(event.payload)))

    def _run_script(self, callbacks: RuntimeCallbacks) -> None:
        for event in self._script:
            self._emit(callbacks, event)
        if self._cancelled:
            outcome = RuntimeOutcome(finish_reason=FinishReason.CANCELLED)
        else:
            outcome = self._outcome
        with self._lock:
            self._alive = False
        callbacks.on_finished(outcome)

    def _run_until_cancelled(self, callbacks: RuntimeCallbacks) -> None:
        for event in self._script:
            if self._cancelled:
                break
            self._emit(callbacks, event)
        self._release.wait(timeout=30)
        with self._lock:
            cancelled = self._cancelled
            self._alive = False
        callbacks.on_finished(
            RuntimeOutcome(finish_reason=FinishReason.CANCELLED)
            if cancelled
            else self._outcome
        )


class ConfigurableRuntimeProvider:
    """Registers the runtime used by the composition root.

    DSH is not authorized yet, so the default registry is empty and
    ``POST /api/agent/runs`` reports ``MODEL_NOT_CONFIGURED`` instead of
    pretending a run started.
    """

    def __init__(self) -> None:
        self._adapters: dict[str, object] = {}

    def register(self, adapter: object) -> None:
        self._adapters[str(getattr(adapter, "kind"))] = adapter

    def get(self, kind: str | None = None):
        if kind is not None:
            return self._adapters.get(kind)
        if len(self._adapters) == 1:
            return next(iter(self._adapters.values()))
        return None

    def kinds(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))


__all__ = [
    "ConfigurableRuntimeProvider",
    "FakeRuntime",
    "ScriptedEvent",
    "text",
    "tool_proposed",
    "tool_result",
    "_Callbacks",
]
