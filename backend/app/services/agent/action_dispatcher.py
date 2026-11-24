"""Write dispatch: fixed validation order, then the owning domain service.

The order is not an implementation detail — it is the contract, because each
step exists to stop a specific failure mode:

    1. run is active            stop a cancelled/finished run from writing
    2. tool is registered and   stop a runtime from calling something the
       available                product does not offer (or has not built yet)
    3. idempotency key replay   a retry returns the recorded result; the same
                                key with different input is a hard conflict
    4. authorization grant      consume the user's one-shot confirmation
    5. expected revision        refuse a stale target instead of overwriting
    6. execute + record         call the domain service, then persist the
                                result in the same logical step

Step 6 is one store transaction (``AgentStore.write_transaction``): inside it
this module re-checks the run state and the receipt, runs the handler with the
transaction's connection, writes the ``applied`` receipt and appends the event
the write declares. The row a handler inserts therefore commits with its receipt
and its announcement, and a replay can neither write nor announce twice. The
run's terminal transition takes the same write lock, so "cancel lands before the
write" and "write lands before the cancel" are ordered by the database rather
than by timing.

Steps 3-before-4 is deliberate: a replay must not require a fresh grant, and the
conflict must be detected before anything is spent or written.

What this module does not do: it does not open a database connection, does not
write SQL, and does not call private helpers of a domain module. Handlers declared
in ``app.services.agent.tools`` are the only executable edge.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Callable, Mapping
from uuid import uuid4

from app.services.agent.agent_store import ActionRecord, AgentStore, WriteTransaction
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.run_service import (
    AgentError,
    InvalidTransition,
    RunNotActive,
    RunService,
)
from app.services.agent.policy_snapshot import ToolPolicyReason, ToolPolicySnapshot
from app.services.agent.runtime_adapter import ACTIVE_RUN_STATES, EventType
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext

PROPOSAL_STATUS = "proposed"
CONFIRMED_STATUS = "confirmed"
REJECTED_STATUS = "rejected"
APPLIED_STATUS = "applied"

#: How an existing receipt (one row per run + key) classifies the next call.
_REPLAY = "replay"
_APPLY_NEW = "apply_new"
_APPLY_CONFIRMED = "apply_confirmed"

#: The single grant-free WRITE tool. Every other WRITE tool keeps the guarded
#: default (forced authorization) even if its ``requires_grant`` was left at the
#: ``ToolSpec`` default of ``False``; READ/PROPOSE honour ``requires_grant``
#: exactly as before.
GRANT_FREE_WRITE_TOOL = "artifact.create"


def _requires_authorization(spec: ToolSpec) -> bool:
    """Whether a dispatch must consume a one-shot grant for this spec."""
    if spec.name == GRANT_FREE_WRITE_TOOL:
        return spec.requires_grant
    return spec.requires_grant or spec.risk is ToolRisk.WRITE


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


class RevisionConflict(AgentError):
    code = "REVISION_CONFLICT"


class IdempotencyConflict(AgentError):
    code = "IDEMPOTENCY_CONFLICT"


class ActionNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class ToolPolicyDenied(ToolNotAllowed):
    code = "tool_not_allowed"


@dataclass(frozen=True, slots=True)
class WriteTarget:
    resource_id: str
    expected_revision: int


@dataclass(frozen=True, slots=True)
class WriteCommand:
    command_id: str
    idempotency_key: str
    payload: Mapping[str, object] = field(default_factory=dict)
    target: WriteTarget | None = None
    authorization_ref: str = ""


@dataclass(frozen=True, slots=True)
class WriteResult:
    status: str  # "applied" | "already_applied"
    resource_ids: tuple[str, ...]
    revisions: Mapping[str, int]
    action_id: str

    def to_wire(self) -> dict[str, object]:
        return {
            "status": self.status,
            "resourceIds": list(self.resource_ids),
            "revisions": dict(self.revisions),
            "actionId": self.action_id,
        }


def fingerprint_of(tool_name: str, command: WriteCommand) -> str:
    """Stable digest of "what was asked", independent of key and grant."""

    body = {
        "tool": tool_name,
        "commandId": command.command_id,
        "target": None
        if command.target is None
        else {
            "resourceId": command.target.resource_id,
            "expectedRevision": command.target.expected_revision,
        },
        "payload": command.payload,
    }
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------


class ActionDispatcher:
    def __init__(
        self,
        *,
        store: AgentStore,
        runs: RunService,
        authorizations: AuthorizationService,
        catalog: ToolCatalog,
        context: ToolContext,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        revision_reader: Callable[[ToolContext, str], int | None] | None = None,
    ) -> None:
        self._store = store
        self._runs = runs
        self._authorizations = authorizations
        self._catalog = catalog
        self._context = context
        self._clock = clock or (lambda: datetime.now(UTC))
        self._new_id = id_factory or (lambda: f"act_{uuid4().hex}")
        # No note/goal repository exists yet, so revision reads are injected
        # rather than guessed. A write tool without a reader cannot claim a
        # revision match.
        self._revision_reader = revision_reader

    # -- proposals --------------------------------------------------------
    def propose(
        self,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
    ) -> ActionRecord:
        """Record a proposal without any side effect."""

        self._require_policy(run_id, tool_name, arguments=command.payload)
        self._catalog.require(tool_name)
        record = ActionRecord(
            id=self._new_id(),
            run_id=run_id,
            tool_name=tool_name,
            command_id=command.command_id,
            idempotency_key=command.idempotency_key,
            fingerprint=fingerprint_of(tool_name, command),
            status=PROPOSAL_STATUS,
            resource_ids=(),
            revisions={},
            created_at=self._clock(),
        )
        preview: dict[str, object] = {"actionId": record.id, "tool": record.tool_name}
        if command.target is not None:
            preview["target"] = {
                "resourceId": command.target.resource_id,
                "expectedRevision": command.target.expected_revision,
            }
        with self._store.write_transaction() as txn:
            self._runs.require_active_state(txn.get_run(run_id))
            txn.record_action(record)
            txn.append_event(
                run_id=run_id,
                event_type=EventType.TOOL_PROPOSED,
                timestamp=self._clock(),
                payload=preview,
            )
        return record

    def confirm(
        self,
        action_id: str,
        *,
        action_category: str | None = None,
        run_id: str | None = None,
        conversation_id: str | None = None,
    ) -> Mapping[str, object]:
        """Confirm the exact proposal and issue its grant in one transaction."""

        with self._store.write_transaction() as txn:
            record = self._proposal_for_decision(txn, action_id, run_id, conversation_id)
            self._require_policy(record.run_id, record.tool_name)
            self._catalog.require(record.tool_name)
            grant = self._authorizations.issue(
                run_id=record.run_id,
                action_category=action_category or record.tool_name,
                scope=self._scope_for(record),
                transaction=txn,
            )
            txn.update_action(action_id, status=CONFIRMED_STATUS)
            self._record_decision_event(txn, record, CONFIRMED_STATUS)
        return {
            "actionId": action_id,
            "authorizationRef": grant.ref,
            "expiresAt": grant.expires_at.isoformat(),
            "actionCategory": grant.action_category,
            "scope": dict(grant.scope),
        }

    def reject(
        self, action_id: str, *, reason: str = "user", run_id: str | None = None,
        conversation_id: str | None = None,
    ) -> ActionRecord:
        with self._store.write_transaction() as txn:
            record = self._proposal_for_decision(txn, action_id, run_id, conversation_id)
            updated = txn.update_action(action_id, status=REJECTED_STATUS)
            self._record_decision_event(txn, record, REJECTED_STATUS)
        assert updated is not None
        return updated

    def _record_decision_event(
        self, txn: WriteTransaction, record: ActionRecord, status: str,
    ) -> None:
        payload: dict[str, object] = {"actionId": record.id, "tool": record.tool_name, "status": status}
        if status == APPLIED_STATUS:
            payload.update(resourceIds=list(record.resource_ids), revisions=dict(record.revisions))
        txn.append_event(
            run_id=record.run_id,
            event_type=EventType.TOOL_RESULT,
            timestamp=self._clock(),
            payload=payload,
        )

    def _proposal_for_decision(
        self,
        txn: WriteTransaction,
        action_id: str,
        run_id: str | None,
        conversation_id: str | None,
    ) -> ActionRecord:
        record = txn.get_action(action_id)
        if record is None:
            raise ActionNotFound(f"action {action_id} does not exist")
        run = txn.get_run(record.run_id)
        if (run_id is not None or conversation_id is not None) and (
            run is None or run.id != run_id or run.conversation_id != conversation_id
        ):
            raise ActionNotFound("action does not belong to this run and conversation")
        if record.status != PROPOSAL_STATUS:
            raise InvalidTransition(
                f"action {action_id} is {record.status}",
                detail={"reason": "not_proposed", "status": record.status},
            )
        self._runs.require_active_state(run)
        return record

    def get_action(self, action_id: str) -> ActionRecord:
        return self._require_action(action_id)

    # -- dispatch ---------------------------------------------------------
    def dispatch(
        self,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
        policy: ToolPolicySnapshot | None = None,
    ) -> WriteResult:
        """Apply one write command, or replay the one already recorded for its key.

        Steps 1-5 run before anything is spent or written (the grant is single
        use and is consumed by the authorization owner). Step 6 has two shapes,
        chosen by the tool's own declaration:

        * ``spec.joins_dispatch_transaction`` - the handler can insert through the
          dispatch's connection, so the handler's row, its ``applied`` receipt and
          the event it announces are **one** transaction. That is what makes
          ``artifact.create`` a single commit and orders it against the run's
          terminal transition (both take the same write lock).
        * otherwise - the handler opens its own connection, exactly as before.
          It must **not** be called while the dispatch holds the write lock: the
          handler would wait on the lock this thread is holding (``database is
          locked`` after the busy timeout). Those writes keep their existing
          transaction contract; this slice only narrows atomicity to tools that
          declared they can join a connection.

        ``policy`` is the run's frozen snapshot when the caller already holds it
        (the Native runtime receives it in its start request). It is the same
        server-side object the run service froze, never a model- or
        client-supplied widening; without it the run service's own snapshot for
        the run is used.
        """

        # 1. run must be active
        self._runs.require_active(run_id)

        # 2. this run's frozen policy must allow the tool and its inputs
        resolved_policy = self._require_policy(
            run_id, tool_name, arguments=command.payload, policy=policy
        )

        # 3. tool must exist and be available
        spec = self._catalog.require(tool_name)

        # 4. idempotency: replay or conflict, before anything is spent
        fingerprint = fingerprint_of(tool_name, command)
        existing = self._store.find_action(
            run_id=run_id, idempotency_key=command.idempotency_key
        )
        verdict, recorded = self._classify_existing(
            existing, fingerprint=fingerprint, idempotency_key=command.idempotency_key
        )
        if verdict == _REPLAY and recorded is not None:
            return _replayed(recorded)
        confirmed_id = recorded.id if verdict == _APPLY_CONFIRMED else None

        # 5. authorization: consume the one-shot grant
        # ``artifact.create`` is the only grant-free WRITE tool
        # (``requires_grant=False``), and it is the only Native write, so the
        # Native path reaches this line without a grant. Every other WRITE tool
        # keeps the guarded default of forced authorization, and READ/PROPOSE
        # honour ``requires_grant`` exactly.
        scope = self._scope_for_command(run_id, tool_name, command)
        if _requires_authorization(spec):
            self._authorizations.consume(
                command.authorization_ref,
                run_id=run_id,
                action_category=tool_name,
                scope=scope,
            )

        # 6. expected revision must still match
        if command.target is not None:
            self._assert_revision(command.target)

        # 7. execute + record + announce
        if spec.handler is None:  # pragma: no cover - catalog.require already refused
            raise ToolNotAllowed(
                f"tool '{tool_name}' has no handler",
                detail={"reason": ToolPolicyReason.UNKNOWN_TOOL.value, "tool": tool_name},
            )
        if spec.joins_dispatch_transaction:
            return self._apply_in_one_transaction(
                spec=spec,
                run_id=run_id,
                command=command,
                fingerprint=fingerprint,
                confirmed_id=confirmed_id,
                authorized_material=resolved_policy.authorized_material,
            )
        return self._apply_separately(
            spec=spec,
            run_id=run_id,
            command=command,
            fingerprint=fingerprint,
            confirmed_id=confirmed_id,
            authorized_material=resolved_policy.authorized_material,
        )

    # -- step 7: the two execution shapes ---------------------------------
    def _apply_in_one_transaction(
        self,
        *,
        spec: ToolSpec,
        run_id: str,
        command: WriteCommand,
        fingerprint: str,
        confirmed_id: str | None,
        authorized_material: "MaterialContext | None",
    ) -> WriteResult:
        """Commit the handler's row, its receipt and its event together.

        Only for a tool that declared it can write through the supplied
        connection (``ToolSpec.joins_dispatch_transaction``).
        """

        handler = spec.handler
        assert handler is not None  # the caller refused otherwise
        with self._store.write_transaction() as txn:
            # The state read here is the one the commit is ordered against: the
            # lock is already held, so a cancel that arrives after this point
            # lands after the write, and one that arrived before it is visible.
            self._runs.require_active_state(txn.get_run(run_id))
            # A concurrent retry of the same key may have committed between step
            # 4 and this transaction. Re-read the receipt inside the lock rather
            # than inserting a second row and hoping the unique key catches it.
            inside = txn.find_action(
                run_id=run_id, idempotency_key=command.idempotency_key
            )
            verdict, recorded = self._classify_existing(
                inside,
                fingerprint=fingerprint,
                idempotency_key=command.idempotency_key,
            )
            if verdict == _REPLAY and recorded is not None:
                return _replayed(recorded)
            if verdict == _APPLY_CONFIRMED and recorded is not None:
                confirmed_id = recorded.id
            # The handler gets a context that knows which run it is writing for
            # (contracts §6.4: the artifact row carries its ``run_id``), which
            # dispatch it belongs to (contracts §7.1 rule 2: a domain service's
            # dedupe key is always this command's key, never one minted
            # downstream) and the transaction its row must join.
            context = replace(
                self._context,
                run_id=run_id,
                idempotency_key=command.idempotency_key,
                authorized_material=authorized_material,
                connection=txn.connection(),
            )
            result: ToolResult = handler(context, command.payload)
            stored = self._record_receipt(
                txn,
                spec=spec,
                run_id=run_id,
                command=command,
                fingerprint=fingerprint,
                confirmed_id=confirmed_id,
                result=result,
            )
            self._announce(spec, run_id, result, appender=txn)
            return WriteResult(
                status="applied",
                resource_ids=stored.resource_ids,
                revisions=stored.revisions,
                action_id=stored.id,
            )

    def _apply_separately(
        self,
        *,
        spec: ToolSpec,
        run_id: str,
        command: WriteCommand,
        fingerprint: str,
        confirmed_id: str | None,
        authorized_material: "MaterialContext | None",
    ) -> WriteResult:
        """The unchanged contract for a handler that owns its own connection.

        The handler runs first, outside any dispatch transaction, and only then
        are the receipt and the announced event written - each in the store's own
        transaction. The window that leaves (a row whose receipt is missing) is
        the pre-existing contract for these tools and is **not** what this slice
        fixes; wrapping them would deadlock on the write lock they take
        themselves.
        """

        handler = spec.handler
        assert handler is not None  # the caller refused otherwise
        context = replace(
            self._context,
            run_id=run_id,
            idempotency_key=command.idempotency_key,
            authorized_material=authorized_material,
            connection=None,
        )
        result: ToolResult = handler(context, command.payload)
        with self._store.write_transaction() as txn:
            stored = self._record_receipt(
                txn,
                spec=spec,
                run_id=run_id,
                command=command,
                fingerprint=fingerprint,
                confirmed_id=confirmed_id,
                result=result,
            )
        self._announce(spec, run_id, result, appender=self._store)
        return WriteResult(
            status="applied",
            resource_ids=stored.resource_ids,
            revisions=stored.revisions,
            action_id=stored.id,
        )

    def _record_receipt(
        self,
        target: WriteTransaction,
        *,
        spec: ToolSpec,
        run_id: str,
        command: WriteCommand,
        fingerprint: str,
        confirmed_id: str | None,
        result: ToolResult,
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
                raise ActionNotFound(f"action {confirmed_id} disappeared")
            run = target.get_run(run_id)
            if run is not None and run.state in ACTIVE_RUN_STATES:
                self._record_decision_event(target, updated, APPLIED_STATUS)
            return updated
        return target.record_action(
            ActionRecord(
                id=self._new_id(),
                run_id=run_id,
                tool_name=spec.name,
                command_id=command.command_id,
                idempotency_key=command.idempotency_key,
                fingerprint=fingerprint,
                status=APPLIED_STATUS,
                resource_ids=tuple(result.resource_ids),
                revisions=dict(result.revisions),
                created_at=self._clock(),
            )
        )

    def _classify_existing(
        self,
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
            return _APPLY_NEW, None
        if existing.fingerprint != fingerprint:
            raise IdempotencyConflict(
                "the same idempotency key was used with different input",
                detail={"idempotencyKey": idempotency_key},
            )
        if existing.status == APPLIED_STATUS:
            return _REPLAY, existing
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
        return _APPLY_CONFIRMED, existing

    # -- internals --------------------------------------------------------
    def _require_policy(
        self,
        run_id: str,
        tool_name: str,
        *,
        arguments: Mapping[str, object] | None = None,
        policy: ToolPolicySnapshot | None = None,
    ) -> ToolPolicySnapshot:
        snapshot = policy if policy is not None else self._runs.tool_policy_for(run_id)
        if snapshot is None:
            reason = ToolPolicyReason.MISSING_SNAPSHOT
            depends_on = None
        else:
            decision = snapshot.decision_for(tool_name, arguments=arguments)
            if decision.allowed:
                return snapshot
            reason = decision.reason
            depends_on = decision.depends_on
        detail: dict[str, object] = {"reason": reason.value, "tool": tool_name}
        if depends_on is not None:
            detail["dependsOn"] = depends_on
        raise ToolPolicyDenied(
            "本次运行策略不允许使用此工具。",
            detail=detail,
        )

    def _announce(
        self,
        spec: ToolSpec,
        run_id: str,
        result: ToolResult,
        *,
        appender: AgentStore | WriteTransaction,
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
                timestamp=self._clock(),
                payload=dict(draft.payload),
            )

    def _require_action(self, action_id: str) -> ActionRecord:
        record = self._store.get_action(action_id)
        if record is None:
            raise ActionNotFound(f"action {action_id} does not exist")
        return record

    def _scope_for_command(
        self, run_id: str, tool_name: str, command: WriteCommand
    ) -> dict[str, object]:
        """Scope a dispatch the same way a confirmation was scoped.

        The fingerprint covers the command id, target and payload, so a grant
        confirms exactly one proposed command rather than a whole tool.
        """

        return {
            "runId": run_id,
            "tool": tool_name,
            "fingerprint": fingerprint_of(tool_name, command),
        }

    def _scope_for(self, record: ActionRecord) -> dict[str, object]:
        """Scope a confirmation to exactly what the user saw proposed."""

        return {
            "runId": record.run_id,
            "tool": record.tool_name,
            "fingerprint": record.fingerprint,
        }

    def _assert_revision(self, target: WriteTarget) -> None:
        if self._revision_reader is None:
            raise RevisionConflict(
                "this tool cannot verify the target revision yet",
                detail={
                    "reason": "revision_reader_missing",
                    "resourceId": target.resource_id,
                },
            )
        current = self._revision_reader(self._context, target.resource_id)
        if current is None:
            raise RevisionConflict(
                "the target resource no longer exists",
                detail={"reason": "resource_gone", "resourceId": target.resource_id},
            )
        if current != target.expected_revision:
            raise RevisionConflict(
                f"expected revision {target.expected_revision}, stored {current}",
                detail={
                    "reason": "stale",
                    "resourceId": target.resource_id,
                    "expectedRevision": target.expected_revision,
                    "currentRevision": current,
                },
            )


def _replayed(record: ActionRecord) -> WriteResult:
    """The recorded result of a write that already committed."""

    return WriteResult(
        status="already_applied",
        resource_ids=record.resource_ids,
        revisions=record.revisions,
        action_id=record.id,
    )


__all__ = [
    "APPLIED_STATUS",
    "CONFIRMED_STATUS",
    "ActionDispatcher",
    "ActionNotFound",
    "IdempotencyConflict",
    "PROPOSAL_STATUS",
    "REJECTED_STATUS",
    "RevisionConflict",
    "WriteCommand",
    "WriteResult",
    "WriteTarget",
    "fingerprint_of",
]
