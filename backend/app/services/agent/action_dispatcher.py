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
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Callable, Mapping
from uuid import uuid4

from app.services.agent.agent_store import (
    ActionRecord,
    AgentStore,
    RunRecord,
    WriteTransaction,
)
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.run_service import (
    AgentError,
    InvalidTransition,
    RunNotActive,
    RunService,
)
from app.services.agent.policy_snapshot import (
    DSH_RUNTIME_KIND,
    GRANT_FREE_WRITE_TOOL,
    NATIVE_RUNTIME_KIND,
    ToolPolicyReason,
    ToolPolicySnapshot,
)
from app.services.agent.runtime_adapter import ACTIVE_RUN_STATES, EventType, RunState
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    WriteTarget,
)
from app.services.agent.tools.artifacts import committed_result, normalize_artifact_arguments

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

#: How long a waiting live run sleeps before re-reading the action row. The
#: persisted row is the decision source; the wake-up event only shortens the
#: wait, so a missed notification costs at most this much latency.
DECISION_POLL_SECONDS = 0.25

#: Statuses a decision can end in for a waiting live run.
DECISION_CONFIRMED = CONFIRMED_STATUS
DECISION_REJECTED = REJECTED_STATUS
DECISION_APPLIED = APPLIED_STATUS
DECISION_CANCELLED = "cancelled"
DECISION_GONE = "gone"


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
        # Decision wake-ups for proposals made by a live runtime. The persisted
        # action row stays the source of truth; these events only keep a waiting
        # worker from sleeping on a decision that already landed.
        self._decision_lock = threading.Lock()
        self._decision_events: dict[str, threading.Event] = {}

    # -- proposals --------------------------------------------------------
    def propose(
        self,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
        policy: ToolPolicySnapshot | None = None,
    ) -> ActionRecord:
        """Record a proposal without any side effect.

        Idempotent on ``(run, idempotency_key)``: a provider that repeats the
        same tool call id resolves to the action already recorded, not a second
        card and not a duplicate-key error. The same key with a different
        fingerprint is a hard conflict, exactly like a dispatch retry.
        """

        self._require_policy(run_id, tool_name, arguments=command.payload, policy=policy)
        self._catalog.require(tool_name)
        fingerprint = fingerprint_of(tool_name, command)
        with self._store.write_transaction() as txn:
            self._runs.require_active_state(txn.get_run(run_id))
            existing = txn.find_action(
                run_id=run_id, idempotency_key=command.idempotency_key
            )
            if existing is not None:
                if existing.fingerprint != fingerprint:
                    raise IdempotencyConflict(
                        "the same idempotency key was used with different input",
                        detail={"idempotencyKey": command.idempotency_key},
                    )
                return existing
            record = ActionRecord(
                id=self._new_id(),
                run_id=run_id,
                tool_name=tool_name,
                command_id=command.command_id,
                idempotency_key=command.idempotency_key,
                fingerprint=fingerprint,
                status=PROPOSAL_STATUS,
                resource_ids=(),
                revisions={},
                created_at=self._clock(),
            )
            preview: dict[str, object] = {
                "actionId": record.id,
                "tool": record.tool_name,
                # What the user is asked to confirm: the validated visible fields
                # only. No run id, authorization reference or fingerprint travels
                # in the preview - the fingerprint stays server-side.
                "arguments": dict(command.payload),
            }
            if command.target is not None:
                preview["target"] = {
                    "resourceId": command.target.resource_id,
                    "expectedRevision": command.target.expected_revision,
                }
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
        self._signal_decision(action_id)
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
        self._signal_decision(action_id)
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
        # A Native proposal can only be executed by the run that made it, and the
        # run lives in a conversation. Both halves of that scope are therefore
        # mandatory for this class of proposal: an un-scoped confirm would let a
        # caller react to an action id it only observed, without naming the run
        # and conversation the user actually saw. Every other (legacy) path keeps
        # the optional behaviour it has today.
        spec = self._catalog.get(record.tool_name)
        native = spec is not None and spec.native_proposal
        if native and (run_id is None or conversation_id is None):
            raise ActionNotFound(
                "a native proposal is decided with its run and conversation"
            )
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

    # -- live-run proposals ------------------------------------------------
    #
    # A Native run that can only *propose* a write keeps the validated command in
    # memory and waits here. The user's decision is a persisted row (the same
    # source the HTTP confirm/reject path writes), so a decision that landed
    # before the wait started is not lost; the in-process event only shortens the
    # wait. Execution stays with the waiting run: the request thread must never
    # recompose and run a command on its behalf.

    def await_decision(
        self,
        action_id: str,
        *,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> str:
        """Block until the proposal is decided; return the deciding status.

        Returns ``confirmed``, ``rejected``, ``applied`` (a replay already won),
        ``gone`` (the row disappeared) or ``cancelled`` (the caller's run was
        terminated). ``should_stop`` is checked between reads, so a cancel wakes
        the wait even when no decision ever arrives.
        """

        event = self._decision_event(action_id)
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
                event.wait(DECISION_POLL_SECONDS)
                event.clear()
        finally:
            with self._decision_lock:
                if self._decision_events.get(action_id) is event:
                    self._decision_events.pop(action_id, None)

    def enter_native_wait(self, run_id: str) -> RunRecord:
        """Move the waiting live run to ``awaiting_confirmation``.

        The state owner stays ``RunService`` on purpose: this is the same
        transition the API/UI read, not a second flag. A run that already moved
        on returns as it is, and the caller must stop when it is not awaiting.
        """

        return self._runs.request_confirmation(run_id)

    def leave_native_wait(self, run_id: str) -> RunRecord:
        """Return the live run to ``running`` after its decision was handled.

        Compare-and-set from ``awaiting_confirmation``: if a cancel landed first,
        the terminal record is returned and nothing is revived.
        """

        return self._runs.resume_after_confirmation(run_id)

    def execute_live_proposal(
        self, *, run_id: str, tool_name: str, call_id: str, idempotency_key: str,
        arguments: Mapping[str, object], policy: ToolPolicySnapshot | None = None,
        should_stop: Callable[[], bool],
    ) -> ToolResult | None:
        """Wait for the existing decision path, then execute the same proposal."""

        run = self._runs.require_active(run_id)
        self._require_policy(run_id, tool_name, policy=policy)
        spec = self._catalog.require(tool_name)
        if should_stop():
            return None
        plan = (
            spec.proposal_plan(arguments, run.context)
            if spec.native_proposal and spec.proposal_plan is not None else None
        )
        if plan is None:
            raise ToolNotAllowed(
                f"{tool_name} has no proposal plan",
                detail={"reason": "invalid_arguments", "tool": tool_name},
            )
        command = WriteCommand(
            command_id=call_id, idempotency_key=idempotency_key,
            payload=plan.payload, target=plan.target,
        )
        action = self.propose(run_id=run_id, tool_name=tool_name, command=command, policy=policy)
        if self.enter_native_wait(run_id).state != RunState.AWAITING_CONFIRMATION:
            return None
        try:
            decision = self.await_decision(action.id, should_stop=should_stop)
            if should_stop() or decision in (DECISION_CANCELLED, DECISION_GONE):
                return None
            if decision == DECISION_REJECTED:
                result = ToolResult(payload={"status": "rejected", "actionId": action.id, "tool": tool_name})
            else:
                result = self.complete_native_proposal(
                    action.id, run_id=run_id, tool_name=tool_name, command=command,
                )
        except RunNotActive:
            return None
        finally:
            resumed = self.leave_native_wait(run_id)
        return result if resumed.state in ACTIVE_RUN_STATES else None

    def complete_native_proposal(
        self,
        action_id: str,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
    ) -> ToolResult:
        """Run a confirmed native proposal exactly once, in one transaction.

        The waiting run holds the validated command; this method re-checks inside
        the write transaction that the action is still the same confirmed
        proposal for the same run (fingerprint), and that the run is still
        active. The note owner then re-reads the target revision in that same
        transaction, so the confirmed version - not a version read earlier - is
        the one edited. The note row, the ``applied`` receipt and the
        ``tool_result`` event commit together and are returned only after the
        commit, so the model never sees an uncommitted result.

        A failure rolls the whole transaction back (nothing written) and is
        announced as a terminal ``tool_result`` with ``status="failed"``: the
        action row keeps ``confirmed`` because the frozen status set has no
        ``failed``, and an exhausted confirmation is not silently retried.
        """

        spec = self._catalog.require(tool_name)
        if not spec.native_proposal or spec.handler is None:
            raise ToolNotAllowed(
                f"{tool_name} is not a native proposal tool",
                detail={"reason": "not_a_native_proposal", "tool": tool_name},
            )
        fingerprint = fingerprint_of(tool_name, command)
        if self._failed_attempt(action_id=action_id, run_id=run_id, fingerprint=fingerprint):
            # This confirmation already ran and failed; the row keeps
            # ``confirmed`` because there is no ``failed`` status, so the event
            # log is the durable marker that stops a second execution.
            raise InvalidTransition(
                "this confirmation already failed; ask for a new proposal",
                detail={"reason": "execution_failed", "actionId": action_id},
            )
        decided = False
        try:
            with self._store.write_transaction() as txn:
                record = txn.get_action(action_id)
                if record is None or record.run_id != run_id or record.tool_name != tool_name:
                    raise ActionNotFound("action does not belong to this run")
                if record.fingerprint != fingerprint:
                    raise IdempotencyConflict(
                        "the recorded proposal does not match this command",
                        detail={"actionId": action_id},
                    )
                if record.status == APPLIED_STATUS:
                    return ToolResult(
                        payload={"status": "already_applied"},
                        resource_ids=record.resource_ids,
                        revisions=record.revisions,
                    )
                if record.status != CONFIRMED_STATUS:
                    raise InvalidTransition(
                        f"action {action_id} is {record.status}",
                        detail={"reason": "not_confirmed", "status": record.status},
                    )
                self._runs.require_active_state(txn.get_run(run_id))
                decided = True
                context = replace(
                    self._context,
                    run_id=run_id,
                    idempotency_key=command.idempotency_key,
                    connection=txn.connection(),
                )
                result = spec.handler(context, command.payload)
                self._record_receipt(
                    txn,
                    spec=spec,
                    run_id=run_id,
                    command=command,
                    fingerprint=fingerprint,
                    confirmed_id=action_id,
                    result=result,
                )
                return result
        except Exception as exc:  # noqa: BLE001 - announce, then re-raise
            # A commit can succeed and the response still fail (a lost commit
            # acknowledgement, an error after the row landed). That must not be
            # reported to the model as a failed write: the durable receipt is
            # the fact, and it wins over the exception.
            committed = self._applied_receipt(
                action_id=action_id, run_id=run_id, fingerprint=fingerprint
            )
            if committed is not None:
                return ToolResult(
                    payload={"status": "already_applied"},
                    resource_ids=committed.resource_ids,
                    revisions=committed.revisions,
                )
            if decided:
                self._announce_failure(
                    action_id=action_id, run_id=run_id, tool_name=tool_name, error=exc
                )
            raise

    def client_dispatch(
        self,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
    ) -> WriteResult:
        """The public dispatch entry: never the executor of a native proposal.

        A native proposal is executable only by the live run that made it, which
        holds the validated command in memory and re-checks the confirmed action
        in the write transaction. Letting this entry run it would let a client
        recompose the command after the confirmation, with the confirmed
        reference as the only thing tying it to what the user saw.
        """

        spec = self._catalog.get(tool_name)
        if spec is not None and spec.native_proposal:
            raise ToolNotAllowed(
                "this action can only be executed by the run that proposed it",
                detail={"reason": "native_proposal_only", "tool": tool_name},
            )
        return self.dispatch(run_id=run_id, tool_name=tool_name, command=command)

    # -- dispatch ---------------------------------------------------------
    def execute_read(
        self,
        *,
        run_id: str,
        tool_name: str,
        arguments: Mapping[str, object],
        policy: ToolPolicySnapshot | None = None,
    ) -> ToolResult:
        """Execute one policy-approved read without a write receipt or grant.

        MCP runs in a subprocess, so it cannot consult the parent RunService's
        in-memory policy map. The caller supplies the frozen server-generated
        snapshot; this method still re-reads the durable run state and applies
        the same policy, catalog and material-scope checks as a write dispatch.
        """

        self._runs.require_active(run_id)
        resolved_policy = self._require_policy(
            run_id, tool_name, arguments=arguments, policy=policy,
        )
        spec = self._catalog.require(tool_name)
        if spec.risk is not ToolRisk.READ or spec.requires_grant:
            raise ToolNotAllowed(
                "this entry accepts grant-free read tools only",
                detail={"reason": "not_a_read_tool", "tool": tool_name},
            )
        if spec.handler is None:  # pragma: no cover - catalog.require already refused
            raise ToolNotAllowed(
                f"tool '{tool_name}' has no handler",
                detail={"reason": ToolPolicyReason.UNKNOWN_TOOL.value, "tool": tool_name},
            )
        context = replace(
            self._context, run_id=run_id, authorized_material=resolved_policy.authorized_material,
            authorized_thread_id=resolved_policy.authorized_thread_id, authorized_thread_revision=resolved_policy.authorized_thread_revision,
        )
        return spec.handler(context, arguments)

    def execute_artifact(
        self, *, run_id: str, call_id: str, idempotency_key: str,
        arguments: Mapping[str, object], policy: ToolPolicySnapshot | None,
    ) -> ToolResult:
        """Return the stored artifact for a model call or its replay."""

        result = self.dispatch(
            run_id=run_id, tool_name=GRANT_FREE_WRITE_TOOL,
            command=WriteCommand(
                command_id=call_id, idempotency_key=idempotency_key,
                payload=normalize_artifact_arguments(arguments),
            ),
            policy=policy,
        )
        if not result.resource_ids:
            raise ToolNotAllowed("artifact.create reported no stored resource")
        return committed_result(self._context, result.resource_ids[0])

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
        run = self._runs.require_active(run_id)

        # 2. this run's frozen policy must allow the tool and its inputs
        resolved_policy = self._require_policy(
            run_id, tool_name, arguments=command.payload, policy=policy
        )

        # 3. tool must exist and be available
        spec = self._catalog.require(tool_name)

        # The waiting Native or DSH run holds the approved command in memory.
        if spec.native_proposal and run.runtime_kind in {NATIVE_RUNTIME_KIND, DSH_RUNTIME_KIND}:
            raise ToolNotAllowed(
                "this action can only be executed by the live run that proposed it",
                detail={"reason": "native_proposal_only", "tool": tool_name},
            )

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
        # (``requires_grant=False``). The other writes require authorization.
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

    def _applied_receipt(
        self, *, action_id: str, run_id: str, fingerprint: str
    ) -> ActionRecord | None:
        """The committed receipt for this exact proposal, if it landed.

        Read after a failure to tell "the write did not happen" (roll back and
        report) from "the write committed but the call still raised" (return the
        receipt, never a fake failure).
        """

        record = self._store.get_action(action_id)
        if (
            record is None
            or record.status != APPLIED_STATUS
            or record.run_id != run_id
            or record.fingerprint != fingerprint
        ):
            return None
        return record

    def _failed_attempt(self, *, action_id: str, run_id: str, fingerprint: str) -> bool:
        """Whether this confirmation already failed once (no silent retry).

        The action row stays ``confirmed`` (the frozen set has no ``failed``), so
        the terminal ``tool_result`` announced for the failure is the durable
        record. Re-running the same confirmation would re-enter the domain with
        the same stale input; the honest answer is a new proposal.
        """

        events = self._store.list_events(run_id, after_seq=0, limit=10_000)
        for event in events:
            if str(event.type) != EventType.TOOL_RESULT:
                continue
            payload = event.payload
            if payload.get("actionId") != action_id:
                continue
            if payload.get("status") == "failed":
                return True
        return False

    def _announce_failure(
        self,
        *,
        action_id: str,
        run_id: str,
        tool_name: str,
        error: BaseException,
    ) -> None:
        """Make a confirmed-but-unexecutable action terminal in the event stream.

        The row keeps ``confirmed`` (the frozen status set has no ``failed``), so
        without this event the UI would wait forever. Appending it must never
        turn a domain failure into a different one: a run that became terminal
        concurrently refuses the event, and that is the correct outcome.
        """

        try:
            self._store.append_event(
                run_id=run_id,
                event_type=EventType.TOOL_RESULT,
                timestamp=self._clock(),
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

    def _decision_event(self, action_id: str) -> threading.Event:
        with self._decision_lock:
            event = self._decision_events.get(action_id)
            if event is None:
                event = threading.Event()
                self._decision_events[action_id] = event
            return event

    def _signal_decision(self, action_id: str) -> None:
        with self._decision_lock:
            event = self._decision_events.get(action_id)
        if event is not None:
            event.set()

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
