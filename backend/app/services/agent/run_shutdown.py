"""Quit-time policy for stopping the runtimes of live runs.

The desktop shell force-kills this process a fixed number of seconds after
asking it to quit (``IPC_STOP_TIMEOUT`` in ``lib.rs``), so stopping runtimes has
to fit in a budget. The state transition of each run is *not* bounded here: a
graceful quit must never leave a run looking active. Only the expensive half --
``cancel`` (stops the runtime process under the runtime's own timeout) and
``close`` (releases its resources) -- runs while the budget lasts.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from typing import Any, Protocol

logger = logging.getLogger(__name__)

# ``cancel`` waits on the runtime's own timeout, so it is only attempted while
# enough budget is left for it to finish.
CANCEL_RESERVE_SECONDS = 3.0


class StopRuntime(Protocol):
    def cancel(self, handle: Any, *, reason: str) -> None: ...

    def close(self, handle: Any, *, timeout_seconds: float) -> None: ...


def stop_runtimes(
    pending: Iterable[tuple[str, Any, StopRuntime]],
    *,
    reason: str,
    timeout_seconds: float,
    deadline: float | None,
) -> None:
    """Stop each pending runtime, skipping those the budget no longer allows."""

    for run_id, handle, adapter in pending:
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left < CANCEL_RESERVE_SECONDS:
            logger.warning(
                "shutdown budget exhausted; left the runtime of run %s running "
                "for the next startup to reconcile",
                run_id,
            )
            continue
        try:
            adapter.cancel(handle, reason=reason)
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                continue
            adapter.close(
                handle,
                timeout_seconds=timeout_seconds if left is None else min(timeout_seconds, left),
            )
        except Exception:  # noqa: BLE001 - a failed quit is still a quit
            logger.exception("failed to close runtime for run %s", run_id)
