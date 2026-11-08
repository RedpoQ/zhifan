"""The single owner of the run state machine.

Every legal transition lives here. A runtime adapter reports *events* and an
*outcome*; it never writes a run state, so "one terminal commit per run" is
enforced in one place:

* :meth:`RunService._finish` performs a compare-and-set from the active states
  only. When the run already finished (cancel raced the completion, or a second
  runtime callback arrived), the store refuses and nothing is written — no
  second terminal event, no rewritten finish reason.
* :meth:`RunService.reconcile_after_restart` converges everything still active
  in the store to ``interrupted``. That is what makes an app crash or a killed
  runtime safe: a run either has a committed terminal state or becomes
  ``interrupted``; it is never retried automatically.

Budget rules are deliberately explicit instead of hidden in a timeout: an
event-count or wall-clock limit turns into an ``interrupted`` terminal state,
which the UI can show truthfully.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable, Mapping, Protocol, Sequence
from uuid import uuid4

from app.services.agent.agent_store import AgentStore, RunRecord
from app.services.agent.run_events import RunEventWriter
from app.services.agent.runtime_adapter import (
    ACTIVE_RUN_STATES,
    FINISH_REASON_TO_STATE,
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    FinishReason,
    RunHandle,
    RuntimeAdapter,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartRequest,
    RuntimeUnavailable,
    RunState,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Errors (each carries a frozen error code from contracts §1.5)
# ---------------------------------------------------------------------------


class AgentError(RuntimeError):
    code = "SOURCE_UNAVAILABLE"

    def __init__(self, message: str, *, detail: Mapping[str, object] | None = None) -> None:
        super().__init__(message)
        self.detail = dict(detail or {})


class RunNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class RunNotActive(AgentError):
    """The run finished, so no further work is allowed."""

    code = "RUN_CANCELLED"


class RunBudgetExceeded(AgentError):
    code = "RUN_INTERRUPTED"


class InvalidTransition(AgentError):
    code = "STALE_CONTEXT"


class UsageRecorder(Protocol):
    """Accounting hook called once per settled run.

    Declared here (not imported from ``usage_service``) because that module
    imports ``AgentError`` from this one; a concrete implementation is injected
    by the composition root.
    """

    def record_from_run(
        self,
        *,
        run_id: str,
        config: RuntimeConfigSnapshot | None,
        events: Sequence[object],
        started_at: datetime | None,
        ended_at: datetime | None,
        status: str,
    ) -> object: ...


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunLimits:
    """Initial tuning parameters, not a measured performance promise."""

    max_events: int = 5_000
    max_duration_seconds: int = 900


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class RunService:
    def __init__(
        self,
        store: AgentStore,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        limits: RunLimits | None = None,
        usage_recorder: UsageRecorder | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._new_id = id_factory or (lambda: f"run_{uuid4().hex}")
        self._limits = limits or RunLimits()
        self._usage = usage_recorder
        self._writer = RunEventWriter(store, clock=self._clock)
        # Process-local: a restart loses handles, which is exactly why the
        # reconcile step exists.
        self._handles: dict[str, RunHandle] = {}
        self._adapters: dict[str, RuntimeAdapter] = {}
        self._snapshots: dict[str, RuntimeConfigSnapshot] = {}

    # -- reads -----------------------------------------------------------
    @property
    def events(self) -> RunEventWriter:
        return self._writer

    def get_run(self, run_id: str) -> RunRecord:
        record = self._store.get_run(run_id)
        if record is None:
            raise RunNotFound(f"run {run_id} does not exist")
        return record

    def require_active(self, run_id: str) -> RunRecord:
        record = self.get_run(run_id)
        if record.state not in ACTIVE_RUN_STATES:
            raise RunNotActive(
                f"run {run_id} is {record.state}",
                detail={"state": record.state},
            )
        return record

    # -- lifecycle --------------------------------------------------------
    def create_run(
        self,
        *,
        conversation_id: str,
        user_input: str,
        runtime_kind: str,
        config: RuntimeConfigSnapshot | None,
        context: Mapping[str, object] | None = None,
        run_id: str | None = None,
    ) -> RunRecord:
        now = self._clock()
        identifier = run_id or self._new_id()
        record = RunRecord(
            id=identifier,
            conversation_id=conversation_id,
            state=RunState.QUEUED,
            runtime_kind=runtime_kind,
            config=config.public_view() if config is not None else {},
            user_input=user_input,
            created_at=now,
            updated_at=now,
            context=dict(context or {}),
        )
        if config is not None:
            self._snapshots[identifier] = config
        return self._store.insert_run(record)

    def start_run(
        self,
        run_id: str,
        *,
        adapter: RuntimeAdapter | None,
        tool_names: Sequence[str] = (),
        conversation: Sequence[Mapping[str, object]] = (),
    ) -> RunRecord:
        """Move ``queued`` to ``running`` and hand the run to the runtime.

        The adapter must not be called unless the transition succeeded, so a
        run cancelled between ``create`` and ``start`` never launches a process.
        """

        if adapter is None:
            raise RuntimeUnavailable(
                "no agent runtime is configured; DSH integration is not authorized yet"
            )
        record = self.get_run(run_id)
        if record.state != RunState.QUEUED:
            # Cancelled or finished between create and start: never launch.
            return record
        snapshot = self._snapshots.get(run_id)
        if snapshot is None:
            raise InvalidTransition(
                f"run {run_id} has no configuration snapshot", detail={"runId": run_id}
            )
        started = self._store.transition_run(
            run_id,
            allowed_from=frozenset({RunState.QUEUED}),
            to_state=RunState.RUNNING,
            now=self._clock(),
            fields={"started_at": self._clock()},
        )
        if started is None:
            # Someone cancelled or finished it first; do not launch anything.
            return self.get_run(run_id)

        self._adapters[run_id] = adapter
        callbacks = _RunCallbacks(self, run_id, adapter)
        request = RuntimeStartRequest(
            run_id=run_id,
            config=snapshot,
            user_input=record.user_input,
            conversation=tuple(conversation),
            tool_names=tuple(tool_names),
            context=dict(record.context),
        )
        try:
            handle = adapter.start(request, callbacks)
        except Exception as exc:  # noqa: BLE001 - adapter failures are provider failures
            logger.exception("agent runtime failed to start for run %s", run_id)
            self._finish(
                run_id,
                RunState.FAILED,
                finish_reason=FinishReason.ERROR,
                # The adapter classifies (unknown model / rejected credential /
                # unreachable provider); only fall back when it did not.
                error_code=getattr(exc, "code", None) or "PROVIDER_UNAVAILABLE",
                error_message=str(exc),
                payload={
                    "httpStatus": getattr(exc, "http_status", None),
                    "providerCode": getattr(exc, "provider_code", None),
                },
            )
            return self.get_run(run_id)
        self._handles[run_id] = handle
        return self.get_run(run_id)

    def request_confirmation(self, run_id: str) -> RunRecord:
        updated = self._store.transition_run(
            run_id,
            allowed_from=frozenset({RunState.RUNNING}),
            to_state=RunState.AWAITING_CONFIRMATION,
            now=self._clock(),
        )
        return updated or self.get_run(run_id)

    def resume_after_confirmation(self, run_id: str) -> RunRecord:
        updated = self._store.transition_run(
            run_id,
            allowed_from=frozenset({RunState.AWAITING_CONFIRMATION}),
            to_state=RunState.RUNNING,
            now=self._clock(),
        )
        return updated or self.get_run(run_id)

    def cancel(self, run_id: str, *, reason: str = "user") -> RunRecord:
        """Cancel the business run, then terminate the runtime.

        The state change comes first so any concurrent write is refused even if
        the runtime is slow to die. Already committed actions stay committed;
        nothing claims a rollback.
        """

        record = self.get_run(run_id)
        if record.state in TERMINAL_RUN_STATES:
            return record
        cancelled = self._finish(
            run_id,
            RunState.CANCELLED,
            finish_reason=FinishReason.CANCELLED,
            error_code=None,
            error_message=None,
            payload={"reason": reason},
        )
        self._terminate(run_id, reason=reason)
        return cancelled

    def shutdown(self, *, reason: str = "shutdown", timeout_seconds: float = 5.0) -> None:
        """Converge live runs to ``interrupted``, then stop their runtimes.

        The state change comes first so a graceful quit is not reported as a
        running run that later "disappears". The startup reconcile then finds
        nothing to do, and a crash that skips this still converges.
        """

        for run_id in list(self._handles):
            try:
                self._finish(
                    run_id,
                    RunState.INTERRUPTED,
                    finish_reason=FinishReason.INTERRUPTED,
                    error_code="RUN_INTERRUPTED",
                    error_message=f"the application is shutting down ({reason})",
                    payload={"reason": reason},
                )
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.exception("failed to converge run %s on shutdown", run_id)
            handle = self._handles.pop(run_id, None)
            adapter = self._adapters.pop(run_id, None)
            if handle is None or adapter is None:
                continue
            try:
                adapter.cancel(handle, reason=reason)
                adapter.close(handle, timeout_seconds=timeout_seconds)
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.exception("failed to close runtime for run %s", run_id)
        self._handles.clear()

    def reconcile_after_restart(self) -> list[RunRecord]:
        """Converge every still-active run to ``interrupted``.

        Called once at startup. Nothing is retried: a run whose runtime died
        may have committed writes we cannot verify, so replay is forbidden.
        """

        converged: list[RunRecord] = []
        for state in sorted(ACTIVE_RUN_STATES):
            for record in self._store.list_runs_in_states(frozenset({state})):
                updated = self._finish(
                    record.id,
                    RunState.INTERRUPTED,
                    finish_reason=FinishReason.INTERRUPTED,
                    error_code="RUN_INTERRUPTED",
                    error_message="the application restarted while this run was active",
                    payload={"reason": "restart"},
                )
                if updated.state == RunState.INTERRUPTED:
                    converged.append(updated)
        self._handles.clear()
        return converged

    # -- budgets ----------------------------------------------------------
    def assert_within_budget(self, run_id: str) -> None:
        record = self.get_run(run_id)
        if record.state in TERMINAL_RUN_STATES:
            raise RunNotActive(
                f"run {run_id} is {record.state}", detail={"state": record.state}
            )
        started = record.started_at or record.created_at
        elapsed = (self._clock() - started).total_seconds()
        if elapsed > self._limits.max_duration_seconds:
            raise RunBudgetExceeded(
                f"run {run_id} exceeded {self._limits.max_duration_seconds}s",
                detail={"elapsedSeconds": round(elapsed, 3)},
            )
        count = self._store.count_events(run_id)
        if count >= self._limits.max_events:
            raise RunBudgetExceeded(
                f"run {run_id} exceeded {self._limits.max_events} events",
                detail={"eventCount": count},
            )

    # -- internals --------------------------------------------------------
    def _terminate(self, run_id: str, *, reason: str) -> None:
        handle = self._handles.pop(run_id, None)
        adapter = self._adapters.pop(run_id, None)
        if handle is None or adapter is None:
            return
        try:
            adapter.cancel(handle, reason=reason)
            adapter.close(handle, timeout_seconds=5.0)
        except Exception:  # noqa: BLE001 - terminating is best effort
            logger.exception("failed to terminate runtime for run %s", run_id)

    def _finish(
        self,
        run_id: str,
        state: RunState,
        *,
        finish_reason: FinishReason,
        error_code: str | None,
        error_message: str | None,
        payload: Mapping[str, object] | None = None,
    ) -> RunRecord:
        if state not in TERMINAL_RUN_STATES:
            raise InvalidTransition(f"{state} is not a terminal state")
        snapshot = self._snapshots.get(run_id)
        # Buffered text must land while the run is still non-terminal; after the
        # commit the store refuses new events, by design.
        try:
            self._writer.flush(run_id)
        except Exception:  # noqa: BLE001 - a lost race must not block the commit
            logger.debug("dropping buffered text for run %s", run_id)
        now = self._clock()
        updated = self._store.transition_run(
            run_id,
            allowed_from=ACTIVE_RUN_STATES,
            to_state=state,
            now=now,
            fields={
                "finished_at": now,
                "finish_reason": str(finish_reason),
                "error_code": error_code,
                "error_message": error_message,
            },
        )
        if updated is None:
            # Another terminal transition won. Keep its result untouched.
            return self.get_run(run_id)
        try:
            self._writer.emit_terminal(
                run_id, state=str(state), payload=dict(payload or {})
            )
        except Exception:  # noqa: BLE001 - the state is already the commit point
            logger.warning("failed to append the terminal event for run %s", run_id)
        self._snapshots.pop(run_id, None)
        self._record_usage(updated, snapshot)
        return updated

    def _record_usage(
        self, record: RunRecord, snapshot: RuntimeConfigSnapshot | None
    ) -> None:
        """Account for the run once it settled. Never raises into the caller."""

        if self._usage is None:
            return
        try:
            events = self._store.list_events(record.id, after_seq=0, limit=10_000)
            self._usage.record_from_run(
                run_id=record.id,
                config=snapshot,
                events=events,
                started_at=record.started_at or record.created_at,
                ended_at=record.finished_at or self._clock(),
                status=str(record.state),
            )
        except Exception:  # noqa: BLE001 - accounting must not break the state machine
            logger.exception("usage accounting failed for run %s", record.id)


class _RunCallbacks(RuntimeCallbacks):
    """Bridge from a runtime's reports to events and the terminal transition."""

    def __init__(self, service: RunService, run_id: str, adapter: RuntimeAdapter) -> None:
        self._service = service
        self._run_id = run_id
        self._adapter = adapter

    def on_event(self, draft: RuntimeEventDraft) -> None:
        try:
            self._service.assert_within_budget(self._run_id)
        except RunBudgetExceeded as exc:
            self._service._finish(
                self._run_id,
                RunState.INTERRUPTED,
                finish_reason=FinishReason.INTERRUPTED,
                error_code=exc.code,
                error_message=str(exc),
            )
            self._service._terminate(self._run_id, reason="budget")
            return
        except RunNotActive:
            return
        writer = self._service.events
        if draft.type is EventType.TEXT_DELTA:
            writer.emit_text(self._run_id, str(draft.payload.get("text", "")))
            return
        try:
            writer.emit(self._run_id, draft.type, dict(draft.payload))
        except Exception:  # noqa: BLE001 - a finished run refuses events
            logger.debug("dropping event for inactive run %s", self._run_id)

    def on_finished(self, outcome: RuntimeOutcome) -> None:
        state = FINISH_REASON_TO_STATE[outcome.finish_reason]
        record = self._service.get_run(self._run_id)
        if record.state in TERMINAL_RUN_STATES:
            return
        payload: dict[str, object] = {}
        if outcome.final_response:
            payload["finalResponse"] = outcome.final_response
        if outcome.error_code:
            # The UI shows "网关 401" from these two fields; they must travel with
            # the terminal event because the run row stores only the domain code.
            payload["errorCode"] = outcome.error_code
            payload["httpStatus"] = outcome.http_status
            payload["providerCode"] = outcome.provider_code
            if outcome.error_message:
                payload["errorMessage"] = outcome.error_message
        self._service._finish(
            self._run_id,
            state,
            finish_reason=outcome.finish_reason,
            error_code=outcome.error_code,
            error_message=outcome.error_message,
            payload=payload or None,
        )
        self._service._handles.pop(self._run_id, None)
        self._service._adapters.pop(self._run_id, None)


def legal_targets(state: RunState) -> frozenset[RunState]:
    """Expose the transition table for tests and the UI."""
    return RUN_STATE_ORDER[state]


__all__ = [
    "AgentError",
    "InvalidTransition",
    "RunBudgetExceeded",
    "RunLimits",
    "RunNotActive",
    "RunNotFound",
    "RunService",
    "legal_targets",
]
