"""Event stream: monotonic seq, text coalescing, bounded paging, one terminal."""

from __future__ import annotations

import json

import pytest

from app.services.agent.agent_store import DuplicateTerminalEvent, RunAlreadyTerminal
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_events import (
    MAX_EVENT_PAGE_BYTES,
    MAX_EVENT_PAGE_SIZE,
    MAX_TEXT_EVENT_BYTES,
    RunEventWriter,
    has_gap,
    read_page,
)
from app.services.agent.runtime_adapter import EventType, RunState
from tests.agent_support import MutableClock

CONFIG = {"providerProfileId": "p", "provider": "deepseek-official", "modelId": "m", "baseUrl": "u"}


def _store() -> tuple[MemoryAgentStore, str]:
    store = MemoryAgentStore()
    from datetime import UTC, datetime

    now = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
    from app.services.agent.agent_store import RunRecord

    store.insert_run(
        RunRecord(
            id="run-1",
            conversation_id="conv-1",
            state=RunState.RUNNING,
            runtime_kind="fake",
            config=CONFIG,
            user_input="x",
            created_at=now,
            updated_at=now,
        )
    )
    return store, "run-1"


def test_text_is_coalesced_instead_of_one_row_per_token() -> None:
    store, run_id = _store()
    clock = MutableClock()
    writer = RunEventWriter(store, clock=clock)

    assert writer.emit_text(run_id, "二") == []
    assert writer.emit_text(run_id, "分") == []
    assert writer.emit_text(run_id, "查找") == []
    assert store.count_events(run_id) == 0

    emitted = writer.flush(run_id)
    assert [event.type for event in emitted] == [EventType.TEXT_DELTA]
    assert emitted[0].payload["text"] == "二分查找"
    assert store.count_events(run_id) == 1


def test_text_flushes_automatically_once_the_window_elapses() -> None:
    store, run_id = _store()
    clock = MutableClock()
    writer = RunEventWriter(store, clock=clock, coalesce_window_seconds=0.1)

    writer.emit_text(run_id, "a")
    clock.advance(0.2)
    emitted = writer.emit_text(run_id, "b")

    assert [event.payload["text"] for event in emitted] == ["ab"]


def test_non_text_event_flushes_pending_text_first_to_keep_order() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())

    writer.emit_text(run_id, "先说话")
    writer.emit(run_id, EventType.TOOL_PROPOSED, {"tool": "document.list"})

    events = list(store.events_for(run_id))
    assert [event.type for event in events] == [
        EventType.TEXT_DELTA,
        EventType.TOOL_PROPOSED,
    ]
    assert [event.seq for event in events] == [1, 2]


def test_long_text_is_chunked_not_truncated() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock(), max_text_event_bytes=1024)

    writer.emit_text(run_id, "字" * 3000)  # 9000 UTF-8 bytes
    emitted = writer.flush(run_id)

    assert len(emitted) >= 9
    for event in emitted:
        assert len(event.payload["text"].encode("utf-8")) <= 1024
        assert "字" in event.payload["text"]
    assert "".join(event.payload["text"] for event in emitted) == "字" * 3000


def test_seq_is_monotonic_and_contiguous_across_pages() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())
    for index in range(25):
        writer.emit(run_id, EventType.TOOL_RESULT, {"tool": f"t{index}"})

    collected: list[int] = []
    cursor = 0
    while True:
        page = read_page(store, run_id, after=cursor, limit=10)
        assert not has_gap(page.events, after=cursor)
        collected.extend(event.seq for event in page.events)
        cursor = page.next_cursor
        if not page.has_more:
            break

    assert collected == list(range(1, 26))
    assert cursor == 25


def test_page_size_is_clamped_well_below_the_frame_limit() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())
    for index in range(MAX_EVENT_PAGE_SIZE + 50):
        writer.emit(run_id, EventType.TOOL_RESULT, {"tool": f"t{index}"})

    page = read_page(store, run_id, after=0, limit=10_000)

    assert len(page.events) == MAX_EVENT_PAGE_SIZE
    assert page.has_more is True


def test_page_bytes_are_capped_so_one_page_stays_small() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())
    blob = "x" * 300_000
    for _ in range(5):
        writer.emit(run_id, EventType.TOOL_RESULT, {"blob": blob})

    page = read_page(store, run_id, after=0, limit=100, max_bytes=512 * 1024)

    assert len(page.events) == 1
    assert page.has_more is True
    encoded = len(
        json.dumps([event.to_wire() for event in page.events], ensure_ascii=False).encode()
    )
    assert encoded <= MAX_EVENT_PAGE_BYTES


def test_gap_detection_flags_a_skipped_sequence() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())
    for index in range(3):
        writer.emit(run_id, EventType.TOOL_RESULT, {"tool": str(index)})

    page = read_page(store, run_id, after=0, limit=10)
    assert has_gap(page.events, after=0) is False
    # The page starts at seq 1, so a client claiming cursor 2 has a gap.
    assert has_gap(page.events, after=2) is True
    assert has_gap(page.events[2:], after=2) is False
    assert has_gap(page.events[1:], after=0) is True


def test_only_one_terminal_event_per_run() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())

    writer.emit_terminal(run_id, state=str(RunState.COMPLETED))

    with pytest.raises(DuplicateTerminalEvent):
        writer.emit_terminal(run_id, state=str(RunState.CANCELLED))


def test_terminal_run_refuses_further_non_terminal_events() -> None:
    store, run_id = _store()
    writer = RunEventWriter(store, clock=MutableClock())

    store.transition_run(
        run_id,
        allowed_from=frozenset({"running"}),
        to_state=RunState.CANCELLED,
        now=MutableClock()(),
    )
    with pytest.raises(RunAlreadyTerminal):
        writer.emit(run_id, EventType.TOOL_RESULT, {"tool": "document.list"})


def test_runs_do_not_share_sequence_numbers() -> None:
    store, run_id = _store()
    now = MutableClock()()
    from app.services.agent.agent_store import RunRecord

    store.insert_run(
        RunRecord(
            id="run-2",
            conversation_id="conv-1",
            state=RunState.RUNNING,
            runtime_kind="fake",
            config=CONFIG,
            user_input="y",
            created_at=now,
            updated_at=now,
        )
    )
    writer = RunEventWriter(store, clock=MutableClock())

    first = writer.emit(run_id, EventType.TOOL_RESULT, {"tool": "a"})
    second = writer.emit("run-2", EventType.TOOL_RESULT, {"tool": "b"})

    assert (first.seq, second.seq) == (1, 1)
