"""Read-only commitment projection of one run's proposed actions.

The persisted facts are the run row and its event stream. This module adds no
table, column, status value, write path or second action ledger; it only answers
one recovery question for every service-owned proposal in a run:

* ``draft``: an unconfirmed proposal left behind by a run that is no longer
  waiting for confirmation. It never executed, nothing was written, and it will
  not execute on its own.
* ``pending_confirmation``: the run is ``awaiting_confirmation`` and this
  proposal is still the open decision.
* ``committed``: an ``applied`` receipt exists in the event stream. The write is
  durable and a retry with the same idempotency key replays that receipt instead
  of writing a second time.

The conclusion is only valid for the run's complete event stream: ``iter_run_events``
reads it by ``seq`` past the runtime's ``max_events`` budget, because the
dispatcher and ledger append decision and receipt events directly and a run can
therefore end above that budget. Projecting a truncated prefix would drop a
committed receipt and report the proposal as an unexecuted draft.

A proposal the user confirmed but that never produced a receipt is
``unconfirmed``: it is not committed, and it is never retried automatically.
Rejected and failed proposals are reported as ``declined`` and ``failed`` and
never count as committed either.

Event payloads without a service ``actionId`` are runtime telemetry, not
actions the dispatcher owns, so they are not listed here.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping

from app.services.agent.agent_store import AgentStore, RunRecord, StoredEvent
from app.services.agent.runtime_adapter import TERMINAL_RUN_STATES, EventType, RunState
from app.services.agent.tools import ToolCatalog, ToolRisk

PROJECTION_VERSION = "zhifan_run_action_recovery_v1"

EVENT_PAGE_SIZE = 200

PHASE_DRAFT = "draft"
PHASE_PENDING_CONFIRMATION = "pending_confirmation"
PHASE_COMMITTED = "committed"
PHASE_UNCONFIRMED = "unconfirmed"
PHASE_DECLINED = "declined"
PHASE_FAILED = "failed"

STATUS_PROPOSED = "proposed"
STATUS_CONFIRMED = "confirmed"
STATUS_REJECTED = "rejected"
STATUS_APPLIED = "applied"
STATUS_ALREADY_APPLIED = "already_applied"
STATUS_FAILED = "failed"

RETRY_SAFE_READ = "safe_read"
RETRY_IDEMPOTENT_REPLAY = "idempotent_replay"
RETRY_NO_AUTOMATIC_RETRY = "no_automatic_retry"

_STATUS_RANK = {
    STATUS_PROPOSED: 0,
    STATUS_CONFIRMED: 1,
    STATUS_REJECTED: 1,
    STATUS_APPLIED: 2,
    STATUS_ALREADY_APPLIED: 2,
    STATUS_FAILED: 2,
}
_STATUS_ALIASES = {
    "applied": STATUS_APPLIED,
    "already_applied": STATUS_ALREADY_APPLIED,
    "already-applied": STATUS_ALREADY_APPLIED,
    "alreadyapplied": STATUS_ALREADY_APPLIED,
    "rejected": STATUS_REJECTED,
    "failed": STATUS_FAILED,
    "error": STATUS_FAILED,
    "proposed": STATUS_PROPOSED,
    "confirmed": STATUS_CONFIRMED,
}
_COMMITTED_STATUSES = frozenset({STATUS_APPLIED, STATUS_ALREADY_APPLIED})


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _normalise_status(value: object) -> str | None:
    text = _text(value)
    return None if text is None else _STATUS_ALIASES.get(text.lower())


def _observed_status(payload: Mapping[str, object]) -> str | None:
    explicit = _normalise_status(payload.get("status"))
    if explicit is not None:
        return explicit
    if payload.get("ok") is False:
        return STATUS_FAILED
    return None


def _resource_ids(payload: Mapping[str, object]) -> tuple[str, ...]:
    raw = payload.get("resourceIds")
    if not isinstance(raw, list):
        return ()
    return tuple(item.strip() for item in raw if isinstance(item, str) and item.strip())


def _revisions(payload: Mapping[str, object]) -> dict[str, int]:
    raw = payload.get("revisions")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(key, str)
        and isinstance(value, int)
        and not isinstance(value, bool)
    }


def iter_run_events(
    store: AgentStore, run_id: str, *, page_size: int = EVENT_PAGE_SIZE
) -> Iterator[StoredEvent]:
    """Every persisted event of one run, one bounded page at a time.

    The runtime's ``max_events`` budget is enforced where the model loop writes
    through ``RunEventWriter``; decision and receipt events go straight to the
    store and are not counted. Following ``seq`` until the store has no more
    rows is therefore the only read that cannot lose the ``applied`` receipt at
    the tail of a long run.
    """

    after_seq = 0
    while True:
        page = store.list_events(run_id, after_seq=after_seq, limit=page_size)
        if not page:
            return
        for event in page:
            yield event
        last_seq = page[-1].seq
        if last_seq <= after_seq:  # pragma: no cover - defensive, seq is monotonic
            return
        after_seq = last_seq


def _proposals(
    events: Iterable[StoredEvent],
) -> tuple[list[dict[str, object]], list[tuple[str, str, Mapping[str, object]]]]:
    drafts: list[dict[str, object]] = []
    by_id: dict[str, dict[str, object]] = {}
    results: list[tuple[str, str, Mapping[str, object]]] = []
    for event in events:
        kind = str(event.type)
        payload = event.payload
        if kind == str(EventType.TOOL_PROPOSED):
            action_id = _text(payload.get("actionId"))
            if action_id is None or action_id in by_id:
                continue
            draft: dict[str, object] = {
                "actionId": action_id,
                "tool": _text(payload.get("tool")),
                "status": STATUS_PROPOSED,
                "target": payload.get("target"),
                "arguments": payload.get("arguments"),
                "resourceIds": [],
                "revisions": {},
            }
            drafts.append(draft)
            by_id[action_id] = draft
            continue
        if kind == str(EventType.TOOL_RESULT):
            action_id = _text(payload.get("actionId"))
            status = _observed_status(payload)
            if action_id is not None and status is not None:
                results.append((action_id, status, payload))
    return drafts, results


def _apply_result(
    draft: dict[str, object], status: str, payload: Mapping[str, object]
) -> None:
    current = str(draft["status"])
    if _STATUS_RANK[status] <= _STATUS_RANK[current]:
        return
    draft["status"] = status
    if status in _COMMITTED_STATUSES:
        draft["resourceIds"] = list(_resource_ids(payload))
        draft["revisions"] = _revisions(payload)


def _phase(status: str, run_state: str) -> str:
    if status in _COMMITTED_STATUSES:
        return PHASE_COMMITTED
    if status == STATUS_PROPOSED:
        if run_state == str(RunState.AWAITING_CONFIRMATION):
            return PHASE_PENDING_CONFIRMATION
        return PHASE_DRAFT
    if status == STATUS_CONFIRMED:
        return PHASE_UNCONFIRMED
    if status == STATUS_REJECTED:
        return PHASE_DECLINED
    return PHASE_FAILED


def _retry_policy(tool: object, phase: str, catalog: ToolCatalog | None) -> str:
    if phase == PHASE_COMMITTED:
        return RETRY_IDEMPOTENT_REPLAY
    name = tool if isinstance(tool, str) else None
    spec = None if catalog is None or name is None else catalog.get(name)
    if spec is not None and spec.risk is ToolRisk.READ:
        return RETRY_SAFE_READ
    return RETRY_NO_AUTOMATIC_RETRY


def project_run_actions(
    *,
    run: RunRecord,
    events: Iterable[StoredEvent],
    catalog: ToolCatalog | None = None,
) -> dict[str, object]:
    """Project each service-owned action of one run from its durable facts.

    ``events`` must be the run's complete event stream (see ``iter_run_events``).
    """

    drafts, results = _proposals(events)
    by_id = {str(draft["actionId"]): draft for draft in drafts}
    for action_id, status, payload in results:
        draft = by_id.get(action_id)
        if draft is not None:
            _apply_result(draft, status, payload)
    state = str(run.state)
    actions: list[dict[str, object]] = []
    for draft in drafts:
        status = str(draft["status"])
        phase = _phase(status, state)
        actions.append(
            {
                **draft,
                "phase": phase,
                "committed": phase == PHASE_COMMITTED,
                "canConfirm": phase == PHASE_PENDING_CONFIRMATION,
                "canReject": phase == PHASE_PENDING_CONFIRMATION,
                "retry": _retry_policy(draft.get("tool"), phase, catalog),
            }
        )
    return {
        "projectionVersion": PROJECTION_VERSION,
        "runId": run.id,
        "runState": state,
        "runTerminal": state in {str(item) for item in TERMINAL_RUN_STATES},
        "actions": actions,
    }


__all__ = [
    "EVENT_PAGE_SIZE",
    "PHASE_COMMITTED",
    "PHASE_DECLINED",
    "PHASE_DRAFT",
    "PHASE_FAILED",
    "PHASE_PENDING_CONFIRMATION",
    "PHASE_UNCONFIRMED",
    "PROJECTION_VERSION",
    "RETRY_IDEMPOTENT_REPLAY",
    "RETRY_NO_AUTOMATIC_RETRY",
    "RETRY_SAFE_READ",
    "iter_run_events",
    "project_run_actions",
]
