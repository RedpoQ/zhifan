"""The in-process lease one chapter's generation holds, and its waiters.

Why this is not the session table: ``POST /api/artifacts/explainers`` must stay a
0-write route - the #1225 explainer baseline records ``writeStatements == 0`` for
its no-model and cache-hit scenarios, and a caller that hits the cache pays
nothing. So the legacy route can only dedup *inside this process*, and a durable
row would be a write it is not allowed to make.

``explainer_session_service`` owns the durable, cross-restart dedup for the
session routes; this module owns the in-process lease for direct callers of
``interactive_explainer_service``. The two differ in scope by design, and neither
implements the other's rule.

The lease is keyed by the cache identity (one chapter's deterministic artifact
id), so two different chapters never block each other.
"""
from __future__ import annotations

import threading

TURN_POLL_SECONDS = 0.05

_LOCK = threading.Lock()
_TURNS: dict[str, threading.Event] = {}


def begin_turn(artifact_id: str) -> threading.Event | None:
    """Take this cache id's turn, or return the event of the one already running.

    ``None`` means the caller owns the turn and must call :func:`end_turn`
    afterwards (including on failure); an :class:`threading.Event` means another
    request is generating the same chapter right now and this caller should wait
    for it and then re-read the cache instead of calling the model twice.
    """
    with _LOCK:
        running = _TURNS.get(artifact_id)
        if running is not None:
            return running
        _TURNS[artifact_id] = threading.Event()
        return None


def end_turn(artifact_id: str) -> None:
    """Release the turn and wake every request waiting on it."""
    with _LOCK:
        finished = _TURNS.pop(artifact_id, None)
    if finished is not None:
        finished.set()


def active_turns() -> int:
    """How many chapters this process is currently generating."""
    with _LOCK:
        return len(_TURNS)


def reset_for_tests() -> None:
    """Drop every lease; a test that leaves one behind would block the next."""
    with _LOCK:
        for event in _TURNS.values():
            event.set()
        _TURNS.clear()
