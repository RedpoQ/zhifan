"""The bound on how many explainer model tasks one process runs at once.

A generation runs on a thread of its own, so without a bound every click on
"重新生成" adds one more live model call and one more daemon thread: the provider
and the process both absorb a fan-out no single learner asked for. The bound
refuses instead of queueing, because the learner asked for one explanation rather
than for a place in a queue they cannot see - the run routes next door answer the
same way.

A slot is held until its thread has really exited. A cancelled attempt therefore
still counts: the provider is still answering it and its write still has to be
refused, so releasing on "the learner cancelled" would let the same learner open
unbounded attempts that only look cancelled.
"""
from __future__ import annotations

import threading

MAX_IN_FLIGHT_MODEL_TASKS = 4

_LOCK = threading.Lock()
_IN_FLIGHT = 0


def acquire() -> bool:
    """Reserve one slot, or report that none is free."""
    global _IN_FLIGHT
    with _LOCK:
        if _IN_FLIGHT >= MAX_IN_FLIGHT_MODEL_TASKS:
            return False
        _IN_FLIGHT += 1
        return True


def release() -> None:
    global _IN_FLIGHT
    with _LOCK:
        _IN_FLIGHT = max(0, _IN_FLIGHT - 1)


def in_flight_count() -> int:
    """How many model tasks this process currently holds a slot for."""
    with _LOCK:
        return _IN_FLIGHT


def reset_for_tests() -> None:
    global _IN_FLIGHT
    with _LOCK:
        _IN_FLIGHT = 0


__all__ = [
    "MAX_IN_FLIGHT_MODEL_TASKS",
    "acquire",
    "in_flight_count",
    "release",
    "reset_for_tests",
]
