"""``confirmation_wait``: the wait for a decision now has a bounded end.

``#149`` R-04: a proposal nobody answered used to keep its run in
``awaiting_confirmation`` with no exit at all - the run budget is only asserted
when an event arrives, and a waiting run produces none. These tests pin the three
exits of the wait and the fact that the window is the one number the caller
passes in (the grant TTL), not a second one.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import pytest

from app.services.agent.action_ledger import (
    APPLIED_STATUS,
    CONFIRMED_STATUS,
    PROPOSAL_STATUS,
    REJECTED_STATUS,
)
from app.services.agent.agent_store import ActionRecord
from app.services.agent.authorization import DEFAULT_TTL_SECONDS, AuthorizationService
from app.services.agent.confirmation_wait import (
    DECISION_APPLIED,
    DECISION_CANCELLED,
    DECISION_CONFIRMED,
    DECISION_EXPIRED,
    DECISION_GONE,
    DECISION_REJECTED,
    ConfirmationWaiter,
)
from app.services.agent.memory_store import MemoryAgentStore

SHORT_WINDOW = 0.05


def _store_with_proposal(action_id: str = "act-1") -> MemoryAgentStore:
    store = MemoryAgentStore()
    store.record_action(
        ActionRecord(
            id=action_id,
            run_id="run-1",
            tool_name="note.create",
            command_id="call-1",
            idempotency_key="run-1:call-1",
            fingerprint="fingerprint-1",
            status=PROPOSAL_STATUS,
            resource_ids=(),
            revisions={},
            created_at=datetime.now(UTC),
        )
    )
    return store


def test_no_decision_inside_the_window_ends_the_wait() -> None:
    store = _store_with_proposal()
    waiter = ConfirmationWaiter(store, window_seconds=SHORT_WINDOW)

    started = time.monotonic()
    decision = waiter.await_decision("act-1", should_stop=lambda: False)
    elapsed = time.monotonic() - started

    assert decision == DECISION_EXPIRED
    # Bounded by the window, not by the poll interval: the last poll is partial.
    assert elapsed < 1.0


def test_a_decision_that_lands_inside_the_window_wins() -> None:
    store = _store_with_proposal()
    waiter = ConfirmationWaiter(store, window_seconds=1.0)

    def decide() -> None:
        time.sleep(0.02)
        store.update_action("act-1", status=CONFIRMED_STATUS)
        waiter.signal("act-1")

    threading.Thread(target=decide, daemon=True).start()
    started = time.monotonic()

    assert waiter.await_decision("act-1", should_stop=lambda: False) == DECISION_CONFIRMED
    # The persisted row is the decision source; the event only shortens the wait.
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (CONFIRMED_STATUS, DECISION_CONFIRMED),
        (REJECTED_STATUS, DECISION_REJECTED),
        (APPLIED_STATUS, DECISION_APPLIED),
    ],
)
def test_a_decision_recorded_before_the_wait_is_not_lost(status: str, expected: str) -> None:
    store = _store_with_proposal()
    store.update_action("act-1", status=status)

    waiter = ConfirmationWaiter(store, window_seconds=SHORT_WINDOW)

    assert waiter.await_decision("act-1", should_stop=lambda: False) == expected


def test_a_stopped_caller_does_not_wait_for_the_window() -> None:
    store = _store_with_proposal()
    waiter = ConfirmationWaiter(store, window_seconds=30.0)

    stopped = threading.Event()
    threading.Timer(0.02, stopped.set).start()

    assert waiter.await_decision("act-1", should_stop=stopped.is_set) == DECISION_CANCELLED


def test_a_vanished_proposal_is_gone_not_expired() -> None:
    waiter = ConfirmationWaiter(MemoryAgentStore(), window_seconds=SHORT_WINDOW)

    assert waiter.await_decision("missing", should_stop=lambda: False) == DECISION_GONE


def test_the_window_is_the_grant_ttl_of_the_service_that_honours_it() -> None:
    """One owner for "how long a person may decide": the issued grant's TTL."""

    store = MemoryAgentStore()
    assert AuthorizationService(store).ttl_seconds == float(DEFAULT_TTL_SECONDS)

    tightened = AuthorizationService(store, ttl_seconds=90)
    assert tightened.ttl_seconds == 90.0


def test_a_window_must_be_positive() -> None:
    with pytest.raises(ValueError):
        ConfirmationWaiter(MemoryAgentStore(), window_seconds=0)
