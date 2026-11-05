"""Run event append, coalescing and paged reads.

Constraints this module implements (implementation plan §7.3, contracts §1.4):

* one page is bounded (200 events / 1 MiB) because the transport has no
  streaming and a 32 MiB frame is the ceiling we must never approach;
* ``seq`` is contiguous per run because the store assigns it under one writer;
* consecutive ``text_delta`` fragments are merged in a short window, so a token
  stream does not become one database row per token;
* a run gets exactly one ``terminal`` event, and it is appended only by the
  caller that won the terminal state transition (see ``run_service``);
* readers see gaps only if a page was truncated, and the client refetches from
  its own last ``seq`` — the server never invents sequence numbers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable, Mapping, Sequence

from app.services.agent.agent_store import AgentStore, StoredEvent
from app.services.agent.runtime_adapter import EventType

# One page stays well below the 32 MiB frame limit. The numbers are tuning
# parameters, not a measured performance guarantee.
MAX_EVENT_PAGE_BYTES = 1024 * 1024
DEFAULT_EVENT_PAGE_SIZE = 100
MAX_EVENT_PAGE_SIZE = 200

# A single text event is chunked rather than truncated: shrinking on write keeps
# pages readable instead of producing one oversized event that blocks paging.
MAX_TEXT_EVENT_BYTES = 64 * 1024

# Merge window for consecutive text deltas.
TEXT_COALESCE_WINDOW_SECONDS = 0.12


@dataclass(frozen=True, slots=True)
class AgentEvent:
    """Wire shape of one event (contracts §1.4)."""

    run_id: str
    seq: int
    type: str
    timestamp: datetime
    payload: Mapping[str, object]

    def to_wire(self) -> dict[str, object]:
        return {
            "runId": self.run_id,
            "seq": self.seq,
            "type": self.type,
            "timestamp": self.timestamp.isoformat(),
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True)
class EventPage:
    events: tuple[AgentEvent, ...]
    next_cursor: int
    has_more: bool

    def to_wire(self) -> dict[str, object]:
        return {
            "events": [event.to_wire() for event in self.events],
            "nextCursor": self.next_cursor,
            "hasMore": self.has_more,
        }


def _encoded_size(payload: Mapping[str, object]) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _chunk_text(value: str, *, limit: int) -> list[str]:
    """Split text on UTF-8 byte boundaries, never inside a character."""

    if limit <= 0:
        return [value] if value else []
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return [value] if value else []
    chunks: list[str] = []
    start = 0
    total = len(encoded)
    while start < total:
        end = min(start + limit, total)
        # A boundary is safe only at a character start: either the end of the
        # buffer, or a byte that does not continue a multi-byte sequence.
        while end > start and end < total and (encoded[end] & 0xC0) == 0x80:
            end -= 1
        if end == start:  # pragma: no cover - defensive, limit < one character
            end = min(start + limit, total)
        chunks.append(encoded[start:end].decode("utf-8"))
        start = end
    return [chunk for chunk in chunks if chunk]


class RunEventWriter:
    """Appends events for one or more runs and merges consecutive text."""

    def __init__(
        self,
        store: AgentStore,
        *,
        clock: Callable[[], datetime] | None = None,
        coalesce_window_seconds: float = TEXT_COALESCE_WINDOW_SECONDS,
        max_text_event_bytes: int = MAX_TEXT_EVENT_BYTES,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._window = coalesce_window_seconds
        self._max_text_bytes = max_text_event_bytes
        self._pending_text: dict[str, str] = {}
        self._pending_since: dict[str, datetime] = {}

    # -- writes ----------------------------------------------------------
    def emit_text(self, run_id: str, value: str) -> list[AgentEvent]:
        """Buffer text; the caller decides when a page should see it."""

        if not value:
            return []
        if run_id not in self._pending_text:
            self._pending_text[run_id] = value
            self._pending_since[run_id] = self._clock()
        else:
            self._pending_text[run_id] += value
        if self._window_elapsed(run_id):
            return self.flush(run_id)
        return []

    def flush(self, run_id: str) -> list[AgentEvent]:
        text = self._pending_text.pop(run_id, "")
        self._pending_since.pop(run_id, None)
        if not text:
            return []
        emitted: list[AgentEvent] = []
        for chunk in _chunk_text(text, limit=self._max_text_bytes):
            emitted.append(self._append(run_id, EventType.TEXT_DELTA, {"text": chunk}))
        return emitted

    def emit(
        self,
        run_id: str,
        event_type: EventType | str,
        payload: Mapping[str, object] | None = None,
    ) -> AgentEvent:
        """Append a non-text event, flushing buffered text first to keep order."""

        self.flush(run_id)
        return self._append(run_id, event_type, payload or {})

    def emit_terminal(
        self,
        run_id: str,
        *,
        state: str,
        payload: Mapping[str, object] | None = None,
    ) -> AgentEvent:
        """Append the run's single ``terminal`` event.

        Only the caller that won the terminal transition may call this; the
        store rejects a second terminal event as a second line of defence.
        """

        self.flush(run_id)
        body = {"state": state}
        body.update(payload or {})
        return self._append(run_id, EventType.TERMINAL, body)

    def pending_text_bytes(self, run_id: str) -> int:
        return _encoded_size({"text": self._pending_text.get(run_id, "")})

    # -- internals -------------------------------------------------------
    def _window_elapsed(self, run_id: str) -> bool:
        since = self._pending_since.get(run_id)
        if since is None:
            return True
        return (self._clock() - since).total_seconds() >= self._window

    def _append(
        self,
        run_id: str,
        event_type: EventType | str,
        payload: Mapping[str, object],
    ) -> AgentEvent:
        stored = self._store.append_event(
            run_id=run_id,
            event_type=str(event_type),
            timestamp=self._clock(),
            payload=dict(payload),
        )
        return _to_agent_event(stored)


def _to_agent_event(stored: StoredEvent) -> AgentEvent:
    return AgentEvent(
        run_id=stored.run_id,
        seq=stored.seq,
        type=stored.type,
        timestamp=stored.timestamp,
        payload=stored.payload,
    )


def read_page(
    store: AgentStore,
    run_id: str,
    *,
    after: int = 0,
    limit: int = DEFAULT_EVENT_PAGE_SIZE,
    max_bytes: int = MAX_EVENT_PAGE_BYTES,
) -> EventPage:
    """Read one bounded, ordered page of a run's events."""

    if after < 0:
        raise ValueError("after must be >= 0")
    if limit <= 0:
        raise ValueError("limit must be > 0")
    effective_limit = min(limit, MAX_EVENT_PAGE_SIZE)
    rows: Sequence[StoredEvent] = store.list_events(
        run_id, after_seq=after, limit=effective_limit + 1
    )
    events: list[AgentEvent] = []
    consumed_bytes = 0
    for row in rows:
        event = _to_agent_event(row)
        size = _encoded_size({"type": event.type, "payload": dict(event.payload)})
        if events and consumed_bytes + size > max_bytes:
            break
        events.append(event)
        consumed_bytes += size
        if len(events) == effective_limit:
            break
    next_cursor = events[-1].seq if events else after
    has_more = len(rows) > len(events)
    return EventPage(events=tuple(events), next_cursor=next_cursor, has_more=has_more)


def has_gap(events: Sequence[AgentEvent], *, after: int) -> bool:
    """Return True when a page skips a sequence number (client must refetch)."""

    expected = after + 1
    for event in events:
        if event.seq != expected:
            return True
        expected += 1
    return False
