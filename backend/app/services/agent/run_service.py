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
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Callable, Mapping, Protocol, Sequence
from uuid import uuid4

from app.services.agent.agent_store import (
    AgentStore,
    ConversationBusy as StoreConversationBusy,
    DeliveryAlreadyMade as StoreDeliveryAlreadyMade,
    MessageRecord,
    MessageRefKey,
    RunRecord,
)
from app.services.agent.policy_snapshot import (
    ToolPolicyReason,
    ToolPolicySnapshot,
    create_tool_policy_snapshot,
)
from app.services.agent.run_errors import (
    AgentError,
    ConversationBusy,
    DeliveryAlreadyMade,
    InvalidTransition,
    RunBudgetExceeded,
    RunInterrupted,
    RunNotActive,
    RunNotFound,
)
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

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext
    from app.services.agent.tools.catalog import ToolCatalog


# ---------------------------------------------------------------------------
# Errors (definitions in ``run_errors``; each carries a frozen code from
# contracts §1.5. Every name is re-exported here because that is where the
# existing import sites expect it.)
# ---------------------------------------------------------------------------


def _inactive_run_error(record: RunRecord) -> AgentError:
    """Pick the code that matches how the run actually ended.

    One owner for the mapping: ``interrupted`` is not a cancellation. Everything
    else that can no longer accept work (completed / failed / cancelled) keeps
    ``RUN_CANCELLED`` so existing clients do not change behaviour.
    """
    detail = {"state": record.state}
    if record.state == RunState.INTERRUPTED:
        return RunInterrupted(f"run {record.id} was interrupted", detail=detail)
    return RunNotActive(f"run {record.id} is {record.state}", detail=detail)


TRANSCRIPT_PERSIST_FAILED = "TRANSCRIPT_PERSIST_FAILED"
#: A provider turn that produced no text at all. ``completed`` would claim an
#: answer that does not exist, so the run ends ``failed`` and the user can resend.
EMPTY_RESPONSE = "EMPTY_RESPONSE"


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
        run_state: str,
    ) -> object: ...


class MessageRecorder(Protocol):
    """Builds the assistant message for a run that just settled.

    It **returns** a record instead of writing one: the message is committed by
    ``AgentStore.settle_run`` in the same transaction as the terminal state, so a
    ``completed`` run can never be missing its answer. The conversation owner
    still decides what an assistant message looks like.
    """

    def build_from_run(
        self,
        *,
        run_id: str,
        conversation_id: str,
        run_state: str,
        finish_reason: str | None = None,
        events: Sequence[object] = (),
        final_response: str = "",
        context: Mapping[str, object] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> MessageRecord | None: ...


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


def _within_deadline(deadline: float | None) -> bool:
    """True when the shutdown budget still allows another bounded step."""

    return deadline is None or time.monotonic() < deadline


class RunService:
    def __init__(
        self,
        store: AgentStore,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        limits: RunLimits | None = None,
        usage_recorder: UsageRecorder | None = None,
        message_recorder: MessageRecorder | None = None,
        tool_catalog: ToolCatalog | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._new_id = id_factory or (lambda: f"run_{uuid4().hex}")
        self._limits = limits or RunLimits()
        self._usage = usage_recorder
        self._messages = message_recorder
        self._tool_catalog = tool_catalog
        self._tool_policies: dict[str, ToolPolicySnapshot] = {}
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
        return self.require_active_state(self.get_run(run_id))

    def require_active_state(self, record: RunRecord | None) -> RunRecord:
        """The same "is this run still active" answer, for an already-read row.

        A caller that holds a store write transaction must judge the row it read
        *inside* that transaction: asking the store again would take a second
        connection and answer from a different moment. The error mapping stays
        here so both paths report the same code (``interrupted`` is not a
        cancellation).
        """

        if record is None:
            raise RunNotFound("run does not exist")
        if record.state not in ACTIVE_RUN_STATES:
            raise _inactive_run_error(record)
        return record

    # -- lifecycle --------------------------------------------------------
    def new_run_id(self) -> str:
        """Allocate a run id before anything that must name it is written.

        A caller that builds a record mentioning the run (its own user turn does,
        through the ref that links them) needs the id first, so the productive
        create has to accept it. Nothing observes the id until the insert commits.
        """

        return self._new_id()

    def create_run(
        self,
        *,
        conversation_id: str,
        user_input: str,
        runtime_kind: str,
        config: RuntimeConfigSnapshot | None,
        context: Mapping[str, object] | None = None,
        run_id: str | None = None,
        selected_tools: Sequence[str] | None = None,
        policy_source: str = "run_creation",
        authorized_material: MaterialContext | None = None,
        authorized_thread_id: str | None = None,
        authorized_thread_revision: int | None = None,
        user_message: MessageRecord | None = None,
        unique_ref: MessageRefKey | None = None,
    ) -> RunRecord:
        """Freeze tool selection and any server-confirmed material before insert.

        ``selected_tools=None`` considers all catalog tools; an empty sequence
        considers none. Material in the prompt context does not grant tool access.

        ``user_message`` is the run's own turn, committed by the store in the same
        transaction as the run, and ``unique_ref`` is the receipt the command that
        sends it cannot repeat. Both go to the exclusive insert, so a run never
        exists without its turn and a receipt that landed first refuses a second
        send instead of writing one.
        """

        now = self._clock()
        identifier = run_id or self._new_id()
        run_config = dict(config.public_view()) if config is not None else {}
        if config is not None:
            self._snapshots[identifier] = config
        if self._tool_catalog is not None:
            policy = create_tool_policy_snapshot(
                self._tool_catalog,
                selected_tools=tuple(selected_tools) if selected_tools is not None else self._tool_catalog.names(),
                source=policy_source,
                runtime_kind=runtime_kind,
                authorized_material=authorized_material,
                authorized_thread_id=authorized_thread_id, authorized_thread_revision=authorized_thread_revision,
            )
            self._tool_policies[identifier] = policy
            run_config["toolPolicy"] = {
                "source": policy.source,
                "decisions": [
                    {
                        "tool": decision.tool_name,
                        "allowed": decision.allowed,
                        "reason": str(decision.reason),
                        "depends_on": decision.depends_on,
                    }
                    for decision in policy.decisions
                ],
            }
        record = RunRecord(
            id=identifier,
            conversation_id=conversation_id,
            state=RunState.QUEUED,
            runtime_kind=runtime_kind,
            config=run_config,
            user_input=user_input,
            created_at=now,
            updated_at=now,
            context=dict(context or {}),
        )
        try:
            return self._store.insert_run_exclusive(
                record, message=user_message, unique_ref=unique_ref
            )
        except StoreConversationBusy as exc:
            self._snapshots.pop(identifier, None)
            self._tool_policies.pop(identifier, None)
            raise ConversationBusy(
                "this conversation already has an active run",
                detail={
                    "conversationId": conversation_id,
                    # The client offers "stop that run": a hung runtime keeps the
                    # run active until a cancel arrives, so a bare 409 is a dead end.
                    "runId": getattr(exc, "run_id", None),
                },
            ) from exc
        except StoreDeliveryAlreadyMade as exc:
            self._snapshots.pop(identifier, None)
            self._tool_policies.pop(identifier, None)
            raise DeliveryAlreadyMade(str(exc), run_id=exc.run_id) from exc

    def tool_policy_for(self, run_id: str) -> ToolPolicySnapshot | None:
        """Return this process's immutable policy snapshot for the run, if any."""

        return self._tool_policies.get(run_id)

    def start_run(
        self,
        run_id: str,
        *,
        adapter: RuntimeAdapter | None,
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
        policy = self._tool_policies.get(run_id)
        request = RuntimeStartRequest(
            run_id=run_id,
            config=snapshot,
            user_input=record.user_input,
            conversation=tuple(conversation),
            tool_names=tuple(sorted(policy.allowed_tools)) if policy is not None else (),
            context=dict(record.context),
            conversation_id=record.conversation_id,
            tool_policy=policy,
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

    def shutdown(
        self,
        *,
        reason: str = "shutdown",
        timeout_seconds: float = 5.0,
        total_deadline_seconds: float | None = None,
    ) -> None:
        """Converge live runs to ``interrupted``, then stop their runtimes.

        The state change comes first so a graceful quit is not reported as a
        running run that later "disappears". The startup reconcile then finds
        nothing to do, and a crash that skips this still converges.

        ``total_deadline_seconds`` bounds the whole sequence. The desktop shell
        kills this process a fixed number of seconds after asking it to quit, so
        stopping runtimes has to fit inside that window; every run still gets its
        state transition (a cheap write), and whatever is left with a live
        runtime is reported as skipped and converges at the next startup.
        """

        deadline = (
            None
            if total_deadline_seconds is None
            else time.monotonic() + total_deadline_seconds
        )

        handles = {run_id: handle for run_id, handle in list(self._handles.items())}
        for run_id in handles:
            try:
                self._finish(
                    run_id,
                    RunState.INTERRUPTED,
                    finish_reason=FinishReason.INTERRUPTED,
                    error_code=RunInterrupted.code,
                    error_message=f"the application is shutting down ({reason})",
                    payload={"reason": reason},
                )
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.exception("failed to converge run %s on shutdown", run_id)

        skipped: list[str] = []
        for run_id, handle in handles.items():
            adapter = self._adapters.pop(run_id, None)
            self._handles.pop(run_id, None)
            if adapter is None:
                continue
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                skipped.append(run_id)
                continue
            if not _within_deadline(deadline):
                skipped.append(run_id)
                continue
            close_timeout = (
                timeout_seconds if remaining is None else min(timeout_seconds, remaining)
            )
            try:
                # ``cancel`` stops the runtime process and has its own timeout; it
                # runs under the same deadline as ``close`` when one is set.
                adapter.cancel(handle, reason=reason)
                if not _within_deadline(deadline):
                    skipped.append(run_id)
                    continue
                close_timeout = (
                    timeout_seconds
                    if deadline is None
                    else min(timeout_seconds, deadline - time.monotonic())
                )
                if close_timeout <= 0:
                    skipped.append(run_id)
                    continue
                adapter.close(handle, timeout_seconds=close_timeout)
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.exception("failed to close runtime for run %s", run_id)
        self._handles.clear()
        if skipped:
            logger.warning(
                "shutdown deadline reached; left %d runtime(s) running for the next startup to reconcile: %s",
                len(skipped),
                ", ".join(skipped),
            )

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
                    error_code=RunInterrupted.code,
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
            raise _inactive_run_error(record)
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
        # The transcript is committed **with** the terminal state, never after it:
        # a run that reached ``completed`` with no stored answer cannot be
        # repaired later, because the terminal CAS has already been won.
        events = self._events_for_settlement(run_id)
        message = self._build_assistant_message(
            run_id=run_id,
            state=state,
            finish_reason=str(finish_reason),
            events=events,
            payload=payload,
        )
        fields = {
            "finished_at": now,
            "finish_reason": str(finish_reason),
            "error_code": error_code,
            "error_message": error_message,
        }
        if state == RunState.COMPLETED and self._messages is not None and message is None:
            # A completed run must carry its answer. When the provider streamed
            # nothing there is no message to commit, so the honest terminal state
            # is ``failed`` with an explicit code (the user can resend); the old
            # shape left ``completed`` with no reply and nothing to repair it.
            state = RunState.FAILED
            fields = {
                "finished_at": now,
                "finish_reason": str(FinishReason.ERROR),
                "error_code": EMPTY_RESPONSE,
                "error_message": (
                    "模型这次没有返回任何内容，所以这次运行没有完成。可以直接重新发送这一问。"
                ),
            }
            payload = {**dict(payload or {}), "errorCode": EMPTY_RESPONSE}
        try:
            updated, _stored = self._store.settle_run(
                run_id,
                allowed_from=ACTIVE_RUN_STATES,
                to_state=state,
                now=now,
                fields=fields,
                message=message,
            )
        except Exception:  # noqa: BLE001 - the run must still converge
            # The transcript could not be committed with the state. A ``completed``
            # run whose answer is missing is the one outcome we must never produce,
            # so the fallback settles *a different, honest* state: for a would-be
            # completion the run fails with TRANSCRIPT_PERSIST_FAILED (visible in
            # the UI), for cancelled/interrupted the user-visible state is kept but
            # no answer is claimed. Neither path is silent: both log the failure.
            logger.exception(
                "failed to commit run %s with its transcript; settling without it",
                run_id,
            )
            if state == RunState.COMPLETED:
                fallback_state = RunState.FAILED
                fallback_fields = {
                    "finished_at": now,
                    "finish_reason": str(FinishReason.ERROR),
                    "error_code": TRANSCRIPT_PERSIST_FAILED,
                    "error_message": (
                        "这次回复没有完整保存到对话记录里，因此不会被标记为已完成。"
                        "运行记录与已收到的文字仍保留；可以重新发送这一次提问。"
                    ),
                }
            else:
                fallback_state = state
                fallback_fields = fields
            updated, _stored = self._store.settle_run(
                run_id,
                allowed_from=ACTIVE_RUN_STATES,
                to_state=fallback_state,
                now=now,
                fields=fallback_fields,
                message=None,
            )
            if updated is not None:
                state = fallback_state
                fields = fallback_fields
                payload = {
                    **dict(payload or {}),
                    "errorCode": TRANSCRIPT_PERSIST_FAILED,
                }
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
        self._tool_policies.pop(run_id, None)
        self._record_usage(updated, snapshot, events=events)
        return updated

    def _events_for_settlement(self, run_id: str) -> Sequence[object]:
        """The run's committed events, read once for both settle-time hooks."""

        if self._usage is None and self._messages is None:
            return ()
        try:
            return tuple(self._store.list_events(run_id, after_seq=0, limit=10_000))
        except Exception:  # noqa: BLE001 - a lost read must not block the commit
            logger.exception("failed to read events for settled run %s", run_id)
            return ()

    def _build_assistant_message(
        self,
        *,
        run_id: str,
        state: RunState,
        finish_reason: str,
        events: Sequence[object],
        payload: Mapping[str, object] | None,
    ) -> MessageRecord | None:
        """Build the assistant message the store will commit with the state.

        Called before the transition, so it cannot know whether this attempt wins;
        a losing attempt simply discards the record (nothing was written). A
        build failure is logged and the run still settles - without a transcript,
        which is the truthful outcome when the text cannot be assembled.
        """

        if self._messages is None:
            return None
        record = self.get_run(run_id)
        final_response = ""
        if isinstance(payload, Mapping):
            value = payload.get("finalResponse")
            if isinstance(value, str):
                final_response = value
        try:
            return self._messages.build_from_run(
                run_id=run_id,
                conversation_id=record.conversation_id,
                run_state=str(state),
                finish_reason=finish_reason,
                events=events,
                final_response=final_response,
                # The frozen learning context, so the message can say which goal
                # and material it was generated against.
                context=record.context,
                clock=self._clock,
            )
        except Exception:  # noqa: BLE001 - the state must still settle
            logger.exception("failed to build the transcript for run %s", run_id)
            return None

    def _record_usage(
        self,
        record: RunRecord,
        snapshot: RuntimeConfigSnapshot | None,
        *,
        events: Sequence[object] | None = None,
    ) -> None:
        """Account for the run once it settled. Never raises into the caller.

        ``run_state`` is passed as the run state, not as a call status: the
        translation into ``provider_calls.status`` is owned by the usage
        service, which owns that column.
        """

        if self._usage is None:
            return
        try:
            if events is None:
                events = self._store.list_events(record.id, after_seq=0, limit=10_000)
            self._usage.record_from_run(
                run_id=record.id,
                config=snapshot,
                events=events,
                started_at=record.started_at or record.created_at,
                ended_at=record.finished_at or self._clock(),
                run_state=str(record.state),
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
    "MessageRecorder",
    "RunBudgetExceeded",
    "RunLimits",
    "RunNotActive",
    "RunNotFound",
    "RunService",
    "UsageRecorder",
    "legal_targets",
]
