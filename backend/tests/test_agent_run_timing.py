"""Per-run timing derived from existing rows (#356).

The projection may not invent facts, so these tests pin down what it is allowed
to claim:

* a completed turn computes all four segments from timestamps that already
  exist, and its terminal segment carries ``finish_reason``;
* two interleaved tool calls pair by their own ``callId`` — the first result
  never lands on the second proposal;
* a failed or cancelled turn still yields the whole-turn segment plus the real
  ``finish_reason``/``error_code``, and the artifact it saved *before* failing is
  still readable through the existing restore read (nothing was rewritten for
  it);
* the handshake is reported as ``no_source`` with no bounds, never estimated.

Events are synthetic: no model, no runtime, no process.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.agent.agent_store import ConversationRecord, RunRecord, StoredEvent
from app.services.agent.conversation_service import ConversationService
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_errors import RunNotFound
from app.services.agent.run_timing import (
    SEGMENT_KINDS,
    SEGMENT_REASONS,
    SEGMENT_STATES,
    TOOL_CALL_STATES,
    project_run_timing,
)
from app.services.agent.runtime_adapter import ACTIVE_RUN_STATES, EventType

CREATED = datetime(2026, 4, 2, 9, 0, 0, tzinfo=UTC)
CONVERSATION = "conv-356"


def _store() -> MemoryAgentStore:
    store = MemoryAgentStore()
    store.create_conversation(
        ConversationRecord(
            id=CONVERSATION,
            title="timing",
            created_at=CREATED,
            updated_at=CREATED,
        )
    )
    return store


def _insert_run(
    store: MemoryAgentStore,
    *,
    run_id: str = "run-356",
    created_at: datetime = CREATED,
    started_at: datetime | None,
    state: str = "running",
) -> None:
    store.insert_run(
        RunRecord(
            id=run_id,
            conversation_id=CONVERSATION,
            state=state,
            runtime_kind="fake",
            config={},
            user_input="这一问只用于测试事件时间",
            created_at=created_at,
            updated_at=created_at,
            started_at=started_at,
        )
    )


def _append(
    store: MemoryAgentStore,
    event_type: EventType,
    at: datetime,
    payload: dict[str, object] | None = None,
    *,
    run_id: str = "run-356",
) -> StoredEvent:
    return store.append_event(
        run_id=run_id,
        event_type=event_type,
        timestamp=at,
        payload=payload or {},
    )


def _settle(
    store: MemoryAgentStore,
    *,
    run_id: str = "run-356",
    state: str,
    finish_reason: str,
    now: datetime,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    """The owner's own settlement path: state/fields, then the terminal event."""

    store.transition_run(
        run_id,
        allowed_from=frozenset(str(value) for value in ACTIVE_RUN_STATES),
        to_state=state,
        now=now,
        fields={
            "finished_at": now,
            "finish_reason": finish_reason,
            "error_code": error_code,
            "error_message": error_message,
        },
    )
    payload: dict[str, object] = {"state": state}
    if error_code is not None:
        payload["errorCode"] = error_code
        payload["errorMessage"] = error_message
    _append(store, EventType.TERMINAL, now, payload, run_id=run_id)


def _segment(view: dict[str, object], kind: str) -> dict[str, object]:
    for segment in view["segments"]:  # type: ignore[union-attr]
        if segment["kind"] == kind:
            return segment
    raise AssertionError(f"segment {kind} missing from {view['segments']!r}")


# ---------------------------------------------------------------------------
# 1. A completed turn
# ---------------------------------------------------------------------------


def test_completed_turn_reports_four_segments_from_existing_timestamps() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=800)
    first_text = started + timedelta(milliseconds=1500)
    proposed = first_text + timedelta(milliseconds=200)
    result = proposed + timedelta(milliseconds=400)
    terminal = result + timedelta(milliseconds=1000)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, first_text, {"text": "先看边界条件。"})
    _append(
        store,
        EventType.TOOL_PROPOSED,
        proposed,
        {"callId": "call-1", "tool": "note.edit", "arguments": {"body": "x"}},
    )
    _append(
        store,
        EventType.TOOL_RESULT,
        result,
        {"callId": "call-1", "tool": "note.edit", "ok": True, "result": "applied"},
    )
    _settle(
        store, state="completed", finish_reason="completed", now=terminal
    )

    timing = project_run_timing(store, "run-356", read_at=terminal)
    view = timing.to_wire()

    assert [segment["kind"] for segment in view["segments"]] == list(SEGMENT_KINDS)
    launch = _segment(view, "launch")
    assert launch["state"] == "ready"
    assert launch["durationMs"] == 800
    assert launch["source"] == {
        "start": "agent_runs.created_at",
        "end": "agent_runs.started_at",
    }

    first = _segment(view, "firstText")
    assert first["state"] == "ready"
    assert first["durationMs"] == 1500

    whole = _segment(view, "terminal")
    assert whole["state"] == "ready"
    assert whole["durationMs"] == int((terminal - CREATED).total_seconds() * 1000)

    assert view["finishReason"] == "completed"
    assert view["state"] == "completed"
    assert view["errorCode"] is None
    assert view["missingSegments"] == []
    assert view["openSegments"] == []
    assert view["noSourceSegments"] == ["handshake"]
    assert view["truncated"] is False
    assert view["eventCount"] == 4

    tool = view["toolCalls"][0]
    assert tool["state"] == "ready"
    assert tool["durationMs"] == 400
    assert tool["ok"] is True

    # The closed vocabularies are what a client switches on.
    assert {segment["state"] for segment in view["segments"]} <= SEGMENT_STATES
    assert {
        segment["reason"] for segment in view["segments"] if segment["reason"] is not None
    } <= SEGMENT_REASONS
    assert {tool["state"] for tool in view["toolCalls"]} <= TOOL_CALL_STATES


def test_handshake_has_no_source_and_is_never_estimated() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=300)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, started + timedelta(seconds=1), {"text": "好"})
    _settle(
        store, state="completed", finish_reason="completed", now=started + timedelta(seconds=2)
    )

    handshake = _segment(project_run_timing(store, "run-356").to_wire(), "handshake")

    # No bounds, no number: the DSH handshake produces no run_events row, and
    # ``started_at`` is written before it runs, so it lives inside firstText.
    assert handshake == {
        "kind": "handshake",
        "state": "no_source",
        "startedAt": None,
        "endedAt": None,
        "durationMs": None,
        "source": None,
        "reason": "handshake_not_recorded",
    }


# ---------------------------------------------------------------------------
# 2. Two tool calls must not shift into each other
# ---------------------------------------------------------------------------


def test_two_tool_calls_pair_by_call_id_not_by_completion_order() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=100)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, started + timedelta(milliseconds=100), {"text": "两处"})
    # Proposals in one order, results in the opposite order.
    _append(
        store,
        EventType.TOOL_PROPOSED,
        started + timedelta(seconds=1),
        {"callId": "call-a", "tool": "note.edit"},
    )
    _append(
        store,
        EventType.TOOL_PROPOSED,
        started + timedelta(seconds=2),
        {"callId": "call-b", "tool": "artifact.create"},
    )
    _append(
        store,
        EventType.TOOL_RESULT,
        started + timedelta(seconds=5),
        {"callId": "call-b", "tool": "artifact.create", "ok": True},
    )
    _append(
        store,
        EventType.TOOL_RESULT,
        started + timedelta(seconds=9),
        {"callId": "call-a", "tool": "note.edit", "ok": False},
    )
    _settle(
        store, state="completed", finish_reason="completed", now=started + timedelta(seconds=10)
    )

    calls = project_run_timing(store, "run-356").to_wire()["toolCalls"]

    assert [call["callId"] for call in calls] == ["call-a", "call-b"]
    by_id = {call["callId"]: call for call in calls}
    # Each result closes its own proposal: 8s for a, 3s for b.
    assert by_id["call-a"]["durationMs"] == 8000
    assert by_id["call-a"]["proposedSeq"] == 2
    assert by_id["call-a"]["resultSeq"] == 5
    assert by_id["call-a"]["ok"] is False
    assert by_id["call-b"]["durationMs"] == 3000
    assert by_id["call-b"]["proposedSeq"] == 3
    assert by_id["call-b"]["resultSeq"] == 4
    assert by_id["call-b"]["ok"] is True
    # Privacy: arguments/result text never travels through this projection.
    assert "arguments" not in by_id["call-a"]
    assert "result" not in by_id["call-a"]


def test_unkeyed_events_pair_in_arrival_order_and_unpaired_ones_are_reported() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=100)
    _insert_run(store, started_at=started)
    _append(store, EventType.TOOL_PROPOSED, started + timedelta(seconds=1), {"tool": "note.edit"})
    _append(store, EventType.TOOL_PROPOSED, started + timedelta(seconds=2), {"tool": "note.edit"})
    # Only the first proposal is answered; a keyed result answers no proposal.
    _append(store, EventType.TOOL_RESULT, started + timedelta(seconds=3), {"tool": "note.edit"})
    _append(
        store,
        EventType.TOOL_RESULT,
        started + timedelta(seconds=4),
        {"callId": "call-orphan", "tool": "note.edit"},
    )

    view = project_run_timing(store, "run-356").to_wire()
    calls = view["toolCalls"]

    # An active run with no terminal event: the whole-turn segment is open, and
    # the reason names the missing fact instead of a duration.
    assert _segment(view, "terminal")["state"] == "open"
    assert _segment(view, "terminal")["reason"] == "run_not_terminal"
    assert view["openSegments"] == ["firstText", "terminal"]

    assert [(call["state"], call["durationMs"]) for call in calls] == [
        ("ready", 2000),
        ("open", None),
        ("missing_proposal", None),
    ]
    assert calls[1]["reason"] == "tool_result_pending"
    assert calls[2]["callId"] == "call-orphan"
    assert calls[2]["reason"] == "proposal_not_recorded"


# ---------------------------------------------------------------------------
# 3. A failed turn: terminal facts survive, and its saved artifact is readable
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "finish_reason", "error_code", "error_message"),
    [
        ("failed", "error", "PROVIDER_UNAVAILABLE", "provider refused the request"),
        ("cancelled", "cancelled", None, None),
        ("completed", "max-tokens", None, None),
    ],
)
def test_failed_cancelled_and_truncated_turns_still_report_the_whole_turn(
    state: str, finish_reason: str, error_code: str | None, error_message: str | None
) -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=500)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, started + timedelta(seconds=1), {"text": "部分回复"})
    settled = started + timedelta(seconds=7)
    _settle(
        store,
        state=state,
        finish_reason=finish_reason,
        now=settled,
        error_code=error_code,
        error_message=error_message,
    )

    view = project_run_timing(store, "run-356").to_wire()

    assert view["state"] == state
    assert view["finishReason"] == finish_reason
    assert view["errorCode"] == error_code
    whole = _segment(view, "terminal")
    assert whole["state"] == "ready"
    assert whole["durationMs"] == 7500
    assert whole["endedAt"] == settled.isoformat()
    assert view["finishedAt"] == settled.isoformat()
    assert view["missingSegments"] == []
    # The reply text itself is never copied into the projection.
    assert "部分回复" not in repr(view)


def test_artifact_saved_before_a_failed_turn_is_still_readable() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=200)
    _insert_run(store, started_at=started)
    _append(
        store,
        EventType.ARTIFACT_READY,
        started + timedelta(seconds=3),
        {
            "artifactId": "art-356",
            "kind": "explainer",
            "rendererKind": "blocks",
            "title": "二分边界",
            "revision": 2,
        },
    )
    _settle(
        store,
        state="failed",
        finish_reason="error",
        now=started + timedelta(seconds=4),
        error_code="PROVIDER_STREAM_BROKEN",
        error_message="stream ended before the reply finished",
    )

    # Existing restore read: artifact_ready events of the conversation's own
    # runs, regardless of how those runs ended. Nothing had to be added for it.
    refs = ConversationService(store).list_artifact_refs(CONVERSATION)

    assert refs == (
        {
            "kind": "artifact",
            "artifactId": "art-356",
            "artifactKind": "explainer",
            "rendererKind": "blocks",
            "title": "二分边界",
            "revision": 2,
        },
    )
    view = project_run_timing(store, "run-356").to_wire()
    assert view["errorCode"] == "PROVIDER_STREAM_BROKEN"
    assert _segment(view, "terminal")["state"] == "ready"


# ---------------------------------------------------------------------------
# Edge cases: an unknown run, an unstarted run, a truncated event window
# ---------------------------------------------------------------------------


def test_unknown_run_is_refused_instead_of_returning_an_empty_projection() -> None:
    with pytest.raises(RunNotFound):
        project_run_timing(_store(), "run-missing")


def test_unstarted_run_names_the_absent_started_at() -> None:
    store = _store()
    _insert_run(store, started_at=None)

    view = project_run_timing(store, "run-356").to_wire()

    assert _segment(view, "launch")["state"] == "missing"
    assert _segment(view, "launch")["reason"] == "run_not_started"
    assert _segment(view, "firstText")["state"] == "missing"
    assert _segment(view, "firstText")["reason"] == "run_not_started"
    assert view["missingSegments"] == ["launch", "firstText"]


def test_truncated_event_window_is_reported_instead_of_claimed_absent() -> None:
    store = _store()
    started = CREATED + timedelta(milliseconds=100)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, started + timedelta(milliseconds=100), {"text": "a"})
    _append(store, EventType.TEXT_DELTA, started + timedelta(milliseconds=200), {"text": "b"})
    _append(store, EventType.TEXT_DELTA, started + timedelta(milliseconds=300), {"text": "c"})
    _settle(
        store, state="completed", finish_reason="completed", now=started + timedelta(seconds=1)
    )

    view = project_run_timing(store, "run-356", max_events=2).to_wire()

    assert view["truncated"] is True
    assert view["eventCount"] == 2
    whole = _segment(view, "terminal")
    assert whole["state"] == "missing"
    assert whole["reason"] == "event_window_truncated"


def test_active_run_without_text_keeps_first_text_open() -> None:
    store = _store()
    _insert_run(store, started_at=CREATED + timedelta(milliseconds=50))

    view = project_run_timing(store, "run-356").to_wire()

    assert _segment(view, "firstText")["state"] == "open"
    assert _segment(view, "firstText")["durationMs"] is None
    assert view["openSegments"] == ["firstText", "terminal"]
    assert view["noSourceSegments"] == ["handshake"]


def test_settled_run_without_a_terminal_event_names_the_missing_row() -> None:
    """A write that lost its terminal event is data damage, not a live run."""

    store = _store()
    started = CREATED + timedelta(milliseconds=100)
    _insert_run(store, started_at=started)
    _append(store, EventType.TEXT_DELTA, started + timedelta(seconds=1), {"text": "答"})
    # The state moved, the terminal event never landed (equivalent to a store
    # that wrote the row without its event).
    store.transition_run(
        "run-356",
        allowed_from=frozenset(str(value) for value in ACTIVE_RUN_STATES),
        to_state="completed",
        now=started + timedelta(seconds=2),
        fields={"finished_at": started + timedelta(seconds=2), "finish_reason": "completed"},
    )

    view = project_run_timing(store, "run-356").to_wire()

    whole = _segment(view, "terminal")
    assert whole["state"] == "missing"
    assert whole["reason"] == "terminal_event_missing"
    assert whole["durationMs"] is None
    assert view["missingSegments"] == ["terminal"]
