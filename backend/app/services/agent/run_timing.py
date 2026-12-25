"""Per-run timing segments, derived from rows that already exist (read-only).

A coach turn's latency question — "where did the time go?" — can be answered
from what the Agent domain already persists, so this module adds no fact:

================================  ==========================================
segment                           bounds (both already recorded)
================================  ==========================================
launch                            ``agent_runs.created_at`` → ``started_at``
first reply text                  ``started_at`` → first ``text_delta``
one tool call (per proposal)      ``tool_proposed`` → its ``tool_result``
whole turn                        ``agent_runs.created_at`` → ``terminal``
================================  ==========================================

The rows are ``agent_runs`` and ``run_events`` (``m0004_agent_tables``). Every
bound above is a column or an event ``timestamp`` that the run state machine
already writes, which is why this projection needs **no migration, no new
column, no new event type and no writer**. It is a pure read
(``ARCHITECTURE_CONTRACT`` §6): there is no ``INSERT``/``UPDATE``/``DELETE`` in
this module and none may be added.

The one segment that has no source
----------------------------------
The DSH handshake (``dsh_launch.handshake``: ``initialize`` → readiness receipts
→ ``session/prompt``) completes **before** the runtime reports its first event,
so no ``run_events`` row marks its end. ``RunService.start_run`` writes
``started_at`` at the ``queued`` → ``running`` transition, i.e. *before*
``adapter.start`` runs the handshake: the handshake therefore sits **inside** the
first-reply segment, not before ``started_at``. It is reported as ``no_source``
with every bound ``None``; it is never estimated from the surrounding windows,
because an invented "handshake time" would be indistinguishable from a measured
one.

Segment states (closed vocabulary, in the style of ``sourceState`` / ``omitted``
in ``learning_context``):

* ``ready`` — both bounds are recorded facts and ``durationMs`` is theirs;
* ``open`` — the start is recorded, the end is not yet (an active run);
* ``missing`` — the run recorded nothing usable for this segment; ``reason``
  names the absent fact instead of guessing a number;
* ``no_source`` — the event vocabulary has no row for the segment at all.

Privacy: only opaque ids, sealed names (tool names, run state, reason codes) and
timestamps leave this module. Payload text — prompts, replies, tool arguments
and tool results — is never copied, following the closed-set diagnostics rule in
``model_call_record``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.services.agent.agent_store import AgentStore, RunRecord, StoredEvent
from app.services.agent.run_errors import RunNotFound
from app.services.agent.runtime_adapter import EventType

#: A run's event log is read in one pass. ``RunService`` budgets a run to fewer
#: events than this and usage accounting reads with the same ceiling, so a
#: normal run is never truncated; when one is, ``truncated`` says so instead of
#: reporting a segment computed from half a log.
MAX_TIMING_EVENTS = 10_000

#: One turn's tool calls are a handful; the cap keeps a pathological log from
#: turning a diagnostic into a large payload, and ``omittedToolCalls`` counts
#: exactly what was left out.
MAX_TOOL_CALLS = 200

SEGMENT_KINDS = ("launch", "firstText", "handshake", "terminal")
SEGMENT_STATES = frozenset({"ready", "open", "missing", "no_source"})
#: Why a segment has no duration. Closed set: a reason doubles as the code a
#: client or a test can assert on, so it may not be prose.
SEGMENT_REASONS = frozenset(
    {
        "run_not_started",
        "no_text_delta",
        "run_not_terminal",
        "terminal_event_missing",
        "handshake_not_recorded",
        "event_window_truncated",
        "bounds_not_comparable",
    }
)
TOOL_CALL_STATES = frozenset({"ready", "open", "missing", "missing_proposal"})
TOOL_CALL_REASONS = frozenset(
    {"tool_result_pending", "proposal_not_recorded", "bounds_not_comparable"}
)


@dataclass(frozen=True, slots=True)
class TimingSegment:
    """One span of a run, with the two recorded facts it was derived from."""

    kind: str
    state: str
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_ms: int | None = None
    #: Which existing rows/events bound this span, e.g.
    #: ``{"start": "agent_runs.started_at", "end": "run_events[text_delta].timestamp"}``.
    #: ``None`` for ``no_source``: nothing is claimed to bound it.
    source: Mapping[str, str] | None = None
    reason: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "state": self.state,
            "startedAt": None if self.started_at is None else self.started_at.isoformat(),
            "endedAt": None if self.ended_at is None else self.ended_at.isoformat(),
            "durationMs": self.duration_ms,
            "source": None if self.source is None else dict(self.source),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ToolCallSpan:
    """One ``tool_proposed`` → ``tool_result`` pair of a run.

    Pairing uses the payloads' own ``callId`` when both sides carry one, and
    falls back to proposal/result order only for the sides that carry none; a
    keyed result never pairs with a differently keyed proposal. An unpaired
    result is reported as ``missing_proposal`` rather than being attached to the
    nearest open call.

    Spans are listed in proposal order, then the results no proposal announced.
    """

    call_id: str | None
    tool: str | None
    proposed_seq: int | None
    proposed_at: datetime | None
    result_seq: int | None
    result_at: datetime | None
    duration_ms: int | None
    state: str
    #: ``tool_result.ok`` when the result reported one; ``None`` when unpaired.
    ok: bool | None = None
    reason: str | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "callId": self.call_id,
            "tool": self.tool,
            "proposedSeq": self.proposed_seq,
            "proposedAt": (
                None if self.proposed_at is None else self.proposed_at.isoformat()
            ),
            "resultSeq": self.result_seq,
            "resultAt": None if self.result_at is None else self.result_at.isoformat(),
            "durationMs": self.duration_ms,
            "state": self.state,
            "ok": self.ok,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RunTiming:
    """Where one run's time went, plus the terminal facts that ended it."""

    run_id: str
    state: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    finish_reason: str | None
    error_code: str | None
    segments: tuple[TimingSegment, ...]
    tool_calls: tuple[ToolCallSpan, ...]
    omitted_tool_calls: int
    tool_call_limit: int
    event_count: int
    #: The event window was cut at ``MAX_TIMING_EVENTS``, so a segment computed
    #: from the tail of the log may be understated. Reported, never hidden.
    truncated: bool
    read_at: datetime

    def _kinds_in(self, *states: str) -> list[str]:
        return [segment.kind for segment in self.segments if segment.state in states]

    def to_wire(self) -> dict[str, object]:
        return {
            "runId": self.run_id,
            "state": self.state,
            "createdAt": self.created_at.isoformat(),
            "startedAt": None if self.started_at is None else self.started_at.isoformat(),
            "finishedAt": (
                None if self.finished_at is None else self.finished_at.isoformat()
            ),
            "finishReason": self.finish_reason,
            "errorCode": self.error_code,
            "segments": [segment.to_wire() for segment in self.segments],
            # One glance at what is absent, before reading per-segment reasons:
            # a segment with no source (handshake) is listed apart from a segment
            # whose facts the run simply never recorded.
            "missingSegments": self._kinds_in("missing"),
            "openSegments": self._kinds_in("open"),
            "noSourceSegments": self._kinds_in("no_source"),
            "toolCalls": [span.to_wire() for span in self.tool_calls],
            "omittedToolCalls": self.omitted_tool_calls,
            "toolCallLimit": self.tool_call_limit,
            "eventCount": self.event_count,
            "truncated": self.truncated,
            "readAt": self.read_at.isoformat(),
        }


def _duration_ms(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None:
        return None
    try:
        return round((end - start).total_seconds() * 1000)
    except (TypeError, OverflowError):
        # Mixed naive/aware timestamps from a hand-written row: no number is
        # better than a silently wrong one.
        return None


def _span(
    kind: str,
    start: datetime | None,
    end: datetime | None,
    *,
    source: Mapping[str, str],
    start_reason: str,
    end_reason: str,
    end_state: str = "open",
) -> TimingSegment:
    """Build one bounded segment, keeping "absent" and "still running" apart."""

    if start is None:
        return TimingSegment(kind=kind, state="missing", source=source, reason=start_reason)
    if end is None:
        return TimingSegment(
            kind=kind,
            state=end_state,
            started_at=start,
            source=source,
            reason=end_reason,
        )
    duration = _duration_ms(start, end)
    if duration is None:
        return TimingSegment(
            kind=kind,
            state="missing",
            started_at=start,
            ended_at=end,
            source=source,
            reason="bounds_not_comparable",
        )
    return TimingSegment(
        kind=kind,
        state="ready",
        started_at=start,
        ended_at=end,
        duration_ms=duration,
        source=source,
    )


def _first_of_type(events: Sequence[StoredEvent], event_type: EventType) -> StoredEvent | None:
    for event in events:
        if str(event.type) == event_type.value:
            return event
    return None


def _text(value: object) -> str | None:
    """A payload field only when it is a usable, bounded name (never text)."""

    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    if not trimmed or len(trimmed) > 200:
        return None
    return trimmed


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


@dataclass
class _PendingCall:
    """One proposal while its result may still arrive (pairing scratch space)."""

    call_id: str | None
    tool: str | None
    proposed_seq: int
    proposed_at: datetime
    result_seq: int | None = None
    result_at: datetime | None = None
    duration_ms: int | None = None
    state: str = "open"
    ok: bool | None = None
    reason: str | None = "tool_result_pending"

    def close(self, event: StoredEvent, payload: Mapping[str, object]) -> None:
        self.result_seq = event.seq
        self.result_at = event.timestamp
        self.duration_ms = _duration_ms(self.proposed_at, event.timestamp)
        self.ok = _bool(payload.get("ok"))
        if self.duration_ms is None:
            self.state = "missing"
            self.reason = "bounds_not_comparable"
        else:
            self.state = "ready"
            self.reason = None

    def built(self) -> ToolCallSpan:
        return ToolCallSpan(
            call_id=self.call_id,
            tool=self.tool,
            proposed_seq=self.proposed_seq,
            proposed_at=self.proposed_at,
            result_seq=self.result_seq,
            result_at=self.result_at,
            duration_ms=self.duration_ms,
            state=self.state,
            ok=self.ok,
            reason=self.reason,
        )


def _call_spans(
    events: Sequence[StoredEvent], limit: int
) -> tuple[tuple[ToolCallSpan, ...], int]:
    """Pair ``tool_proposed`` with ``tool_result`` in ``seq`` order.

    Both payloads carry ``callId`` (the DSH adapter copies it from
    ``tool/call``/``tool/result``), so the key is used whenever both sides have
    one. Events without a key pair in arrival order: the second proposal opens
    the second span, so two interleaved calls cannot shift into each other. A
    keyed result never lands on a differently keyed proposal; an unmatched one
    is reported as ``missing_proposal`` instead of being attached to the nearest
    open call.
    """

    proposals: list[_PendingCall] = []
    orphans: list[ToolCallSpan] = []
    by_call_id: dict[str, _PendingCall] = {}
    unkeyed: list[_PendingCall] = []

    for event in events:
        kind = str(event.type)
        if kind not in (EventType.TOOL_PROPOSED.value, EventType.TOOL_RESULT.value):
            continue
        payload = event.payload if isinstance(event.payload, Mapping) else {}
        call_id = _text(payload.get("callId"))
        tool = _text(payload.get("tool"))

        if kind == EventType.TOOL_PROPOSED.value:
            pending = _PendingCall(
                call_id=call_id,
                tool=tool,
                proposed_seq=event.seq,
                proposed_at=event.timestamp,
            )
            proposals.append(pending)
            if call_id is None:
                unkeyed.append(pending)
            else:
                by_call_id.setdefault(call_id, pending)
            continue

        if call_id is not None:
            pending = by_call_id.pop(call_id, None)
        else:
            pending = unkeyed.pop(0) if unkeyed else None
        if pending is None:
            orphans.append(
                ToolCallSpan(
                    call_id=call_id,
                    tool=tool,
                    proposed_seq=None,
                    proposed_at=None,
                    result_seq=event.seq,
                    result_at=event.timestamp,
                    duration_ms=None,
                    state="missing_proposal",
                    ok=_bool(payload.get("ok")),
                    reason="proposal_not_recorded",
                )
            )
            continue
        pending.close(event, payload)

    # Proposal order first (that is the order the model asked for them), then
    # the results no proposal ever announced.
    ordered = [pending.built() for pending in proposals] + orphans
    omitted = max(0, len(ordered) - limit)
    return tuple(ordered[:limit]), omitted


def _terminal_event(events: Sequence[StoredEvent]) -> StoredEvent | None:
    for event in events:
        if str(event.type) == EventType.TERMINAL.value:
            return event
    return None


def project_run_timing(
    store: AgentStore,
    run_id: str,
    *,
    read_at: datetime | None = None,
    max_events: int = MAX_TIMING_EVENTS,
    max_tool_calls: int = MAX_TOOL_CALLS,
) -> RunTiming:
    """Read one run's segments and terminal facts. Never writes.

    ``RunNotFound`` (not an empty projection) when the id does not exist: a
    missing run and a run with no timing are different answers.
    """

    record: RunRecord | None = store.get_run(run_id)
    if record is None:
        raise RunNotFound(f"run {run_id} does not exist")

    events = tuple(store.list_events(run_id, after_seq=0, limit=max_events))
    total = store.count_events(run_id)
    truncated = total > len(events)

    first_text = _first_of_type(events, EventType.TEXT_DELTA)
    terminal = _terminal_event(events)

    launch = _span(
        "launch",
        record.created_at,
        record.started_at,
        source={"start": "agent_runs.created_at", "end": "agent_runs.started_at"},
        start_reason="run_not_started",
        end_reason="run_not_started",
        end_state="missing",
    )

    first_text_span = _span(
        "firstText",
        record.started_at,
        first_text.timestamp if first_text is not None else None,
        source={
            "start": "agent_runs.started_at",
            "end": "run_events[text_delta].timestamp",
        },
        start_reason="run_not_started",
        end_reason="no_text_delta",
        # A turn that is over and never streamed text is missing that fact; one
        # still running simply has not produced it yet.
        end_state="missing" if record.is_terminal() else "open",
    )

    # Deliberately sourceless: the DSH handshake ends before the first run event
    # and ``started_at`` is written before it starts, so no existing row marks
    # either edge. Estimation here would be invention (see module docstring).
    handshake = TimingSegment(
        kind="handshake",
        state="no_source",
        reason="handshake_not_recorded",
    )

    if terminal is not None:
        terminal_absence = ("open", "run_not_terminal")  # unused: both bounds exist
    elif truncated:
        # "No terminal event in what we read" is not "the run has none".
        terminal_absence = ("missing", "event_window_truncated")
    elif record.is_terminal():
        terminal_absence = ("missing", "terminal_event_missing")
    else:
        terminal_absence = ("open", "run_not_terminal")
    whole_turn = _span(
        "terminal",
        record.created_at,
        terminal.timestamp if terminal is not None else None,
        source={
            "start": "agent_runs.created_at",
            "end": "run_events[terminal].timestamp",
        },
        start_reason="run_not_started",
        end_reason=terminal_absence[1],
        end_state=terminal_absence[0],
    )

    tool_calls, omitted = _call_spans(events, max_tool_calls)

    return RunTiming(
        run_id=run_id,
        state=str(record.state),
        created_at=record.created_at,
        started_at=record.started_at,
        finished_at=record.finished_at,
        finish_reason=record.finish_reason,
        error_code=record.error_code,
        segments=(launch, first_text_span, handshake, whole_turn),
        tool_calls=tool_calls,
        omitted_tool_calls=omitted,
        tool_call_limit=max_tool_calls,
        event_count=len(events),
        truncated=truncated,
        read_at=read_at or datetime.now(UTC),
    )


__all__ = [
    "MAX_TIMING_EVENTS",
    "MAX_TOOL_CALLS",
    "SEGMENT_KINDS",
    "SEGMENT_REASONS",
    "SEGMENT_STATES",
    "TOOL_CALL_REASONS",
    "TOOL_CALL_STATES",
    "RunTiming",
    "TimingSegment",
    "ToolCallSpan",
    "project_run_timing",
]
