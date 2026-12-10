"""Account for a settled run exactly once, without breaking the state machine.

Split out of ``run_service`` (which is at its registered size ceiling, gate G11)
along the seam it already had: the service owns *when* accounting runs (after the
terminal commit, and never for a lost race), this module owns *how* a settled run
becomes one recorded provider call.

Two rules live here, and both are the reason this is a module instead of four
lines inside the caller:

* accounting never raises into the caller - a bookkeeping failure must not stop a
  run from settling, so it is logged and swallowed;
* ``run_state`` is passed as the run state, not as a call status: the translation
  into ``provider_calls.status`` belongs to the usage service, which owns that
  column.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.agent.agent_store import AgentStore, RunRecord
    from app.services.agent.run_service import UsageRecorder
    from app.services.agent.runtime_adapter import RuntimeConfigSnapshot

logger = logging.getLogger(__name__)


def record_settled_run(
    usage: UsageRecorder | None,
    store: AgentStore,
    record: RunRecord,
    snapshot: RuntimeConfigSnapshot | None,
    *,
    clock: Callable[[], datetime],
    events: Sequence[object] | None = None,
) -> None:
    """Account for one settled run. Never raises into the caller."""

    if usage is None:
        return
    try:
        if events is None:
            events = store.list_events(record.id, after_seq=0, limit=10_000)
        usage.record_from_run(
            run_id=record.id,
            config=snapshot,
            events=events,
            started_at=record.started_at or record.created_at,
            ended_at=record.finished_at or clock(),
            run_state=str(record.state),
        )
    except Exception:  # noqa: BLE001 - accounting must not break the state machine
        logger.exception("usage accounting failed for run %s", record.id)


__all__ = ["record_settled_run"]
