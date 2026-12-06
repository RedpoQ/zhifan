"""Deterministic test runtime.

Two modes, both fully scripted — no model, no network, no subprocess:

``script``   events are emitted synchronously inside ``start`` and the outcome
             is reported before ``start`` returns. This makes state-machine
             tests assert on a settled run without polling.
``hang``     reports events from a worker thread that blocks on a
             threading.Event until ``cancel`` or ``close`` is called, which is
             how the cancellation path is exercised without sleeping. The
             worker has no deadline of its own: a run whose owner stopped
             listening must not invent a finish.

``FakeRuntime`` never proves that a real runtime is integrated. Tests that use
it must not be reported as evidence for DSH acceptance (implementation plan
§7.4-7); the integration check is a separate, explicitly triggered run.
"""

from __future__ import annotations

import logging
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

logger = logging.getLogger(__name__)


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
        self._closed = False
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
        """Stop reporting, then wait for the worker within the budget.

        Marking the runtime closed before releasing the worker is what makes a
        late worker harmless: it checks the flag before it reports, so a close
        that cannot wait for the worker (a starved shutdown budget clamps it to
        almost nothing) never leaves a finish pending against a store the owner
        has already dropped.
        """

        with self._lock:
            self._closed = True
        self._release.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout_seconds)
            if thread.is_alive():
                logger.warning(
                    "the worker of run %s is still running %.1fs after close; "
                    "it will not report a finish",
                    handle.run_id,
                    timeout_seconds,
                )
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

    def _stop_requested(self) -> bool:
        with self._lock:
            return self._cancelled or self._closed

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
            if self._stop_requested():
                break
            self._emit(callbacks, event)
        # Only ``cancel`` or ``close`` ends a hanging run. A deadline here would
        # let the worker finish a run its owner has forgotten, and the report
        # would land on a callback that reads a store which is already gone.
        self._release.wait()
        with self._lock:
            cancelled = self._cancelled
            closed = self._closed
            self._alive = False
        if closed:
            return
        callbacks.on_finished(
            RuntimeOutcome(finish_reason=FinishReason.CANCELLED)
            if cancelled
            else self._outcome
        )


__all__ = [
    "FakeRuntime",
    "ScriptedEvent",
    "text",
    "tool_proposed",
    "tool_result",
    "_Callbacks",
]
