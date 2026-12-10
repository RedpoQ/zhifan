"""The waiting half of a live proposal: a decision, or the window closing.

``ActionDispatcher`` proposes a write on behalf of a live run and then waits for
the user's decision. That wait used to have exactly two exits — a decision row
appeared, or the caller's run stopped — so a proposal nobody answered left its
run in ``awaiting_confirmation`` for as long as the process lived. The run budget
could not help: it is only asserted when an event arrives, and a waiting run
produces none (``#149`` R-04).

The window now has one exit more: :data:`DECISION_EXPIRED`. Its length is *not* a
new tuning number — the caller passes the grant TTL of the service that will honour
the confirmation (``AuthorizationService.ttl_seconds``), so "how long may a person
think" has one owner and the panel can never promise a longer decision than the
grant it produces honours. A caller that queues behind such a wait uses the same
window for its own bound (``#149`` R-03).

Split out of ``action_dispatcher`` (which is at its registered size ceiling, gate
G11) along the seam it already had: the dispatcher owns the validation order and
the executable edge, this module owns "wait until decided". The decision stays a
persisted row; the in-process event only shortens a poll.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.services.agent.action_ledger import (
    APPLIED_STATUS,
    CONFIRMED_STATUS,
    REJECTED_STATUS,
)

if TYPE_CHECKING:
    from app.services.agent.agent_store import AgentStore

#: How long a waiting worker sleeps before re-reading the action row. The row is
#: the decision source; the wake-up event only shortens the wait.
DECISION_POLL_SECONDS = 0.25

#: Statuses a decision can end in for a waiting live run.
DECISION_CONFIRMED = CONFIRMED_STATUS
DECISION_REJECTED = REJECTED_STATUS
DECISION_APPLIED = APPLIED_STATUS
DECISION_CANCELLED = "cancelled"
DECISION_GONE = "gone"
#: Nobody decided inside the window: the run must end instead of waiting forever.
DECISION_EXPIRED = "expired"


class ConfirmationWaiter:
    """Wait for one proposal's decision, bounded by the confirmation window."""

    def __init__(self, store: AgentStore, *, window_seconds: float) -> None:
        if window_seconds <= 0:
            raise ValueError("the confirmation window must be positive")
        self._store = store
        self._window = float(window_seconds)
        self._lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}

    @property
    def window_seconds(self) -> float:
        """The longest a proposal may wait, and therefore the longest a write
        call may queue behind one."""

        return self._window

    def signal(self, action_id: str) -> None:
        """Wake the worker waiting on this proposal, if there is one."""

        with self._lock:
            event = self._events.get(action_id)
        if event is not None:
            event.set()

    def await_decision(self, action_id: str, *, should_stop: Callable[[], bool]) -> str:
        """Block until the proposal is decided, the caller stops, or the window closes.

        Returns one of the ``DECISION_*`` values. ``should_stop`` is checked between
        reads, so a cancel wakes the wait even when no decision ever arrives;
        :data:`DECISION_EXPIRED` is the bounded answer for "nobody ever decided".
        A decision that lands exactly at the deadline wins: the read comes before
        the deadline check.
        """

        deadline = time.monotonic() + self._window
        event = self._event(action_id)
        try:
            while True:
                record = self._store.get_action(action_id)
                if record is None:
                    return DECISION_GONE
                if record.status == DECISION_CONFIRMED:
                    return DECISION_CONFIRMED
                if record.status == DECISION_REJECTED:
                    return DECISION_REJECTED
                if record.status == DECISION_APPLIED:
                    return DECISION_APPLIED
                if should_stop():
                    return DECISION_CANCELLED
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return DECISION_EXPIRED
                # Never sleep past the deadline: the last poll is partial.
                event.wait(min(DECISION_POLL_SECONDS, remaining))
                event.clear()
        finally:
            with self._lock:
                if self._events.get(action_id) is event:
                    self._events.pop(action_id, None)

    def _event(self, action_id: str) -> threading.Event:
        with self._lock:
            event = self._events.get(action_id)
            if event is None:
                event = threading.Event()
                self._events[action_id] = event
            return event


__all__ = [
    "DECISION_APPLIED",
    "DECISION_CANCELLED",
    "DECISION_CONFIRMED",
    "DECISION_EXPIRED",
    "DECISION_GONE",
    "DECISION_POLL_SECONDS",
    "DECISION_REJECTED",
    "ConfirmationWaiter",
]
