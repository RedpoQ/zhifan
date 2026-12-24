"""The live reply fragments of one generation attempt, and who may read them.

Why this module exists apart from the model client and apart from the explainer:
a streamed reply is a transport fact ("text is arriving"), while "what a learner
may read from it" is a per-action judgement. The client must not learn the
explainer's content rules (#1230), and the explainer must not learn SSE. So the
client emits plain text fragments into a sink it is handed, and this module holds
the one sink that is live right now for the attempt a caller is polling.

The sink is not tied to any one action's shape: :class:`LiveReply` holds a
*consumer* callable, and this module only records fragments and asks that callable
what may be read. ``app.services.explainer_preview.PreviewBuffer`` is today's
consumer (the explainer's first readable block); the practice pack (#1231) binds
its own, with its own partial-JSON reader, and nothing here changes. That is why
this module knows no field names, no allow-list and no sentence rule.

Scope is deliberately one attempt, never the process:

* the sink is created by whoever owns the attempt (``explainer_session_service``
  for a generation session) and dropped in the same ``finally`` that releases the
  slot, so a cancelled, failed, interrupted or settled attempt leaves nothing to
  read;
* :func:`attempt` binds that sink to the thread doing the work, so the model
  access can ask "is the action running here watched?" without every generation
  path threading an attempt id down to the client. A thread with no binding (a
  synchronous route) answers nothing, which is exactly the plain JSON protocol;
* it holds only the attempt's ``PreviewBuffer``, so a restart has nothing to
  reconcile - the durable session row is already the record of what happened;
* it is registered under the attempt id the caller already knows, so reading a
  preview is a lookup by that id rather than "whatever was generated last".

The registry is bounded so a leaked entry cannot be accumulated forever: the
oldest attempt is dropped when the cap is reached, which loses a preview nobody
was going to read anyway.
"""
from __future__ import annotations

import contextlib
import contextvars
import threading
from collections.abc import Iterator
from typing import Any, Protocol

from app.services.explainer_preview import PreviewBuffer

MAX_LIVE_ATTEMPTS = 16


class FragmentConsumer(Protocol):
    """What an action must offer to read its own partial reply.

    ``reset`` forgets the previous reply, ``feed`` takes text as it arrives, and
    ``wire`` answers the shape a poller reads (or ``None`` when nothing is
    presentable yet). The explainer's
    :class:`~app.services.explainer_preview.PreviewBuffer` satisfies it, and so can
    a practice pack's reader without this module learning any field name.

    ``reset`` is part of the contract rather than something the caller remembers to
    do, because a session that retries asks the model twice and the two replies
    answer different questions. A consumer that cannot forget would keep showing
    the refused reply's sentences beside the retry's.
    """

    def reset(self) -> None: ...

    def feed(self, fragment: str) -> None: ...

    def wire(self) -> dict[str, Any] | None: ...


class LiveReply:
    """The fragment sink of one attempt, and the view a poller reads from it."""

    __slots__ = ("_consumer",)

    def __init__(self, consumer: FragmentConsumer | None = None) -> None:
        self._consumer: FragmentConsumer = (
            consumer if consumer is not None else PreviewBuffer()
        )

    def __call__(self, fragment: str) -> None:
        """The client's ``on_fragment``: one piece of text arrived."""
        self._consumer.feed(fragment)

    def reset(self) -> None:
        """Discard what has been read so far; a new reply is about to arrive.

        A session that retries calls the model a second time, and the second reply
        answers a different question (a refusal, a missing field, a truncated
        body). Keeping the first reply's sentences beside the second's would show
        the learner a body that was never published, and a block glued from two
        replies is not a prefix of either. Resetting at the start of every model
        call is what keeps "the preview is this attempt's own reply" true.
        """
        self._consumer.reset()

    def read(self) -> dict[str, Any] | None:
        return self._consumer.wire()


class LiveReplyRegistry:
    """The bounded table of attempts whose reply is still arriving."""

    def __init__(self, capacity: int = MAX_LIVE_ATTEMPTS) -> None:
        self._lock = threading.Lock()
        self._live: dict[str, LiveReply] = {}
        self._capacity = capacity

    def open(
        self, attempt_id: str, consumer: FragmentConsumer | None = None
    ) -> LiveReply:
        """Start (or restart) the sink of one attempt.

        ``consumer`` is the action's own reader of partial text; leaving it out
        gives the explainer's, so today's call sites say nothing they do not mean.

        Re-opening an id that is already live replaces it: a retry inside the same
        session asks a different question, so the previous reply's sentences must
        not survive into it.
        """
        live = LiveReply(consumer)
        with self._lock:
            while len(self._live) >= self._capacity:
                if attempt_id in self._live and len(self._live) == 1:
                    break
                self._live.pop(next(iter(self._live)))
            self._live[attempt_id] = live
        return live

    def read(self, attempt_id: str) -> dict[str, Any] | None:
        with self._lock:
            live = self._live.get(attempt_id)
        return None if live is None else live.read()

    def read_sink(self, attempt_id: str) -> LiveReply | None:
        """The sink itself, for a caller that must hand it to the model client."""
        with self._lock:
            return self._live.get(attempt_id)

    def close(self, attempt_id: str) -> None:
        with self._lock:
            self._live.pop(attempt_id, None)

    def size(self) -> int:
        with self._lock:
            return len(self._live)

    def clear(self) -> None:
        with self._lock:
            self._live.clear()


registry = LiveReplyRegistry()

_RUNNING: contextvars.ContextVar[LiveReply | None] = contextvars.ContextVar(
    "live_reply_running", default=None
)


@contextlib.contextmanager
def attempt(
    attempt_id: str, consumer: FragmentConsumer | None = None
) -> Iterator[LiveReply]:
    """Own ``attempt_id``'s sink for the work done inside this block.

    Opening, binding and closing happen together because an attempt that is open
    but unbound, or bound but never closed, is a preview a panel can read after
    the action it describes has ended.
    """
    live = registry.open(attempt_id, consumer)
    token = _RUNNING.set(live)
    try:
        yield live
    finally:
        _RUNNING.reset(token)
        registry.close(attempt_id)


def running() -> LiveReply | None:
    """The sink of the attempt executing on this thread, or ``None``."""
    return _RUNNING.get()


__all__ = [
    "FragmentConsumer",
    "MAX_LIVE_ATTEMPTS",
    "LiveReply",
    "LiveReplyRegistry",
    "attempt",
    "registry",
    "running",
]
