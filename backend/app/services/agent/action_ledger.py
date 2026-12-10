"""The action ledger: receipts, replay classification, and announcements.

This module owns the persisted shape of a write decision: the ``applied`` receipt
row, what one existing receipt means for the next call with the same key, the
terminal announcement of a failed attempt, and the events a committed write
declares. It does not call a tool handler, does not judge policy, and does not
open a connection: every write goes through a store the caller already owns (an
open ``WriteTransaction`` or the store itself).

Why it is separate from ``action_dispatcher``: the dispatcher owns the validation
order and the executable edge; the ledger owns the row and event vocabulary that
outlives one call. The public values callers import (``WriteCommand``,
``WriteResult``, ``fingerprint_of``, the error classes) stay in the dispatcher;
``action_dispatcher`` re-exports the status names below so those imports are
unchanged.

What this module does not do: it does not decide whether a write is allowed, does
not choose a target revision, and does not fingerprint a command.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from app.services.agent.agent_store import ActionRecord, AgentStore, WriteTransaction
from app.services.agent.authorization import AuthorizationError
from app.services.agent.runtime_adapter import ACTIVE_RUN_STATES, EventType
from app.services.agent.tools import ToolResult, ToolSpec

logger = logging.getLogger(__name__)

PROPOSAL_STATUS = "proposed"
CONFIRMED_STATUS = "confirmed"
REJECTED_STATUS = "rejected"
APPLIED_STATUS = "applied"

#: How an existing receipt (one row per run + key) classifies the next call.
REPLAY = "replay"
APPLY_NEW = "apply_new"
APPLY_CONFIRMED = "apply_confirmed"


def record_decision_event(
    txn: WriteTransaction, record: ActionRecord, status: str, *, clock: Callable[[], datetime],
) -> None:
    payload: dict[str, object] = {"actionId": record.id, "tool": record.tool_name, "status": status}
    if status == APPLIED_STATUS:
        payload.update(resourceIds=list(record.resource_ids), revisions=dict(record.revisions))
    txn.append_event(
        run_id=record.run_id,
        event_type=EventType.TOOL_RESULT,
        timestamp=clock(),
        payload=payload,
    )


def record_receipt(
    target: WriteTransaction,
    *,
    tool_name: str,
    run_id: str,
    command_id: str,
    idempotency_key: str,
    fingerprint: str,
    confirmed_id: str | None,
    result: ToolResult,
    clock: Callable[[], datetime],
    new_id: Callable[[], str],
) -> ActionRecord:
    """Write the ``applied`` receipt on the store or on the open transaction.

    One owner for the receipt shape: the confirmed-proposal update and the
    new-row insert differ only in which row they land on.
    """

    fields = {
        "resource_ids": tuple(result.resource_ids),
        "revisions": dict(result.revisions),
    }
    if confirmed_id is not None:
        updated = target.update_action(
            confirmed_id, status=APPLIED_STATUS, fields=fields
        )
        if updated is None:  # pragma: no cover - defensive
            # Deferred for the same reason as ``classify_existing`` below.
            from app.services.agent.action_dispatcher import ActionNotFound

            raise ActionNotFound(f"action {confirmed_id} disappeared")
        run = target.get_run(run_id)
        if run is not None and run.state in ACTIVE_RUN_STATES:
            record_decision_event(target, updated, APPLIED_STATUS, clock=clock)
        return updated
    return target.record_action(
        ActionRecord(
            id=new_id(),
            run_id=run_id,
            tool_name=tool_name,
            command_id=command_id,
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
            status=APPLIED_STATUS,
            resource_ids=tuple(result.resource_ids),
            revisions=dict(result.revisions),
            created_at=clock(),
        )
    )


def classify_existing(
    existing: ActionRecord | None,
    *,
    fingerprint: str,
    idempotency_key: str,
) -> tuple[str, ActionRecord | None]:
    """Decide what one receipt for this key means for the next call.

    One owner for "same key, same request / same key, different request /
    not yet confirmed", so the pre-transaction check and the in-transaction
    re-check cannot drift into two answers.
    """

    if existing is None:
        return APPLY_NEW, None
    if existing.fingerprint != fingerprint:
        # Deferred import: ``action_dispatcher`` imports this module at import
        # time, so a module-level import here would be a package-initialization
        # cycle. The error class stays in the dispatcher because callers import
        # it from there (contracts §3, G6 scope).
        from app.services.agent.action_dispatcher import IdempotencyConflict

        raise IdempotencyConflict(
            "the same idempotency key was used with different input",
            detail={"idempotencyKey": idempotency_key},
        )
    if existing.status == APPLIED_STATUS:
        return REPLAY, existing
    if existing.status == REJECTED_STATUS:
        raise AuthorizationError(
            "this proposal was rejected", detail={"reason": "rejected"}
        )
    if existing.status == PROPOSAL_STATUS:
        raise AuthorizationError(
            "this proposal has not been confirmed yet",
            detail={"reason": "not_confirmed", "actionId": existing.id},
        )
    # A confirmed proposal continues on the same row.
    return APPLY_CONFIRMED, existing


def announce(
    spec: ToolSpec,
    run_id: str,
    result: ToolResult,
    *,
    appender: AgentStore | WriteTransaction,
    clock: Callable[[], datetime],
) -> None:
    """Append the events a committed write announces (contracts §6.5).

    Only the newly-applied path calls this: a replay returns
    ``already_applied`` and must not announce the artifact a second time,
    and a refusal never reaches here at all.

    ``appender`` is the dispatch's open transaction for a tool that joins it
    (so the event commits with the row and its receipt) or the store itself
    for one that does not. Either way the store's ``seq`` source stays
    single-writer.
    """
    if spec.on_commit is None:
        return
    for draft in spec.on_commit(result):
        appender.append_event(
            run_id=run_id,
            event_type=str(draft.event_type),
            timestamp=clock(),
            payload=dict(draft.payload),
        )


def applied_receipt(
    store: AgentStore, *, action_id: str, run_id: str, fingerprint: str
) -> ActionRecord | None:
    """The committed receipt for this exact proposal, if it landed.

    Read after a failure to tell "the write did not happen" (roll back and
    report) from "the write committed but the call still raised" (return the
    receipt, never a fake failure).
    """

    record = store.get_action(action_id)
    if (
        record is None
        or record.status != APPLIED_STATUS
        or record.run_id != run_id
        or record.fingerprint != fingerprint
    ):
        return None
    return record


def failed_attempt(
    store: AgentStore, *, action_id: str, run_id: str, fingerprint: str
) -> bool:
    """Whether this confirmation already failed once (no silent retry).

    The action row stays ``confirmed`` (the frozen set has no ``failed``), so
    the terminal ``tool_result`` announced for the failure is the durable
    record. Re-running the same confirmation would re-enter the domain with
    the same stale input; the honest answer is a new proposal.
    """

    events = store.list_events(run_id, after_seq=0, limit=10_000)
    for event in events:
        if str(event.type) != EventType.TOOL_RESULT:
            continue
        payload = event.payload
        if payload.get("actionId") != action_id:
            continue
        if payload.get("status") == "failed":
            return True
    return False


def announce_failure(
    store: AgentStore,
    *,
    action_id: str,
    run_id: str,
    tool_name: str,
    error: BaseException,
    clock: Callable[[], datetime],
) -> None:
    """Make a confirmed-but-unexecutable action terminal in the event stream.

    The row keeps ``confirmed`` (the frozen status set has no ``failed``), so
    without this event the UI would wait forever. Appending it must never
    turn a domain failure into a different one: a run that became terminal
    concurrently refuses the event, and that is the correct outcome.
    """

    try:
        store.append_event(
            run_id=run_id,
            event_type=EventType.TOOL_RESULT,
            timestamp=clock(),
            payload={
                "actionId": action_id,
                "tool": tool_name,
                "status": "failed",
                "error": {
                    "code": str(getattr(error, "code", "UNKNOWN")),
                    "message": str(error),
                },
            },
        )
    except Exception:  # noqa: BLE001 - the domain failure is the one to raise
        logger.debug(
            "could not announce the failed action %s (run %s is not active)",
            action_id,
            run_id,
        )
