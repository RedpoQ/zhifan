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
from typing import Callable, Mapping
from uuid import uuid4

from app.services.agent.agent_store import ActionRecord, AgentStore
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.run_service import (
    AgentError,
    InvalidTransition,
    RunNotActive,
    RunService,
)
from app.services.agent.policy_snapshot import ToolPolicyReason, ToolPolicySnapshot
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
)

logger = logging.getLogger(__name__)

PROPOSAL_STATUS = "proposed"
CONFIRMED_STATUS = "confirmed"
REJECTED_STATUS = "rejected"
APPLIED_STATUS = "applied"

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

        record = self._runs.require_active(run_id)
        self._require_policy(record.id, tool_name)
        spec = self._catalog.require(tool_name)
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
        _ = spec
        return self._store.record_action(record)

    def confirm(
        self,
        action_id: str,
        *,
        action_category: str | None = None,
    ) -> Mapping[str, object]:
        """Issue the one-shot grant the user's confirmation authorises."""

        record = self._require_action(action_id)
        if record.status != PROPOSAL_STATUS:
            raise InvalidTransition(
                f"action {action_id} is {record.status}",
                detail={"reason": "not_proposed", "status": record.status},
            )
        self._runs.require_active(record.run_id)
        self._require_policy(record.run_id, record.tool_name)
        spec = self._catalog.require(record.tool_name)
        scope = self._scope_for(record, spec)
        grant = self._authorizations.issue(
            run_id=record.run_id,
            action_category=action_category or record.tool_name,
            scope=scope,
        )
        self._store.update_action(action_id, status=CONFIRMED_STATUS)
        return {
            "actionId": action_id,
            "authorizationRef": grant.ref,
            "expiresAt": grant.expires_at.isoformat(),
            "actionCategory": grant.action_category,
            "scope": dict(grant.scope),
        }

    def reject(self, action_id: str, *, reason: str = "user") -> ActionRecord:
        record = self._require_action(action_id)
        if record.status != PROPOSAL_STATUS:
            raise InvalidTransition(
                f"action {action_id} is {record.status}",
                detail={"reason": "not_proposed", "status": record.status},
            )
        updated = self._store.update_action(action_id, status=REJECTED_STATUS)
        assert updated is not None
        return updated

    def get_action(self, action_id: str) -> ActionRecord:
        return self._require_action(action_id)

    # -- dispatch ---------------------------------------------------------
    def dispatch(
        self,
        *,
        run_id: str,
        tool_name: str,
        command: WriteCommand,
    ) -> WriteResult:
        # 1. run must be active
        self._runs.require_active(run_id)

        # 2. this run's frozen policy must allow the tool and its inputs
        policy = self._require_policy(run_id, tool_name, arguments=command.payload)

        # 3. tool must exist and be available
        spec = self._catalog.require(tool_name)

        # 4. idempotency: replay or conflict, before anything is spent
        fingerprint = fingerprint_of(tool_name, command)
        existing = self._store.find_action(
            run_id=run_id, idempotency_key=command.idempotency_key
        )
        confirmed_id: str | None = None
        if existing is not None:
            if existing.fingerprint != fingerprint:
                raise IdempotencyConflict(
                    "the same idempotency key was used with different input",
                    detail={"idempotencyKey": command.idempotency_key},
                )
            if existing.status == APPLIED_STATUS:
                return WriteResult(
                    status="already_applied",
                    resource_ids=existing.resource_ids,
                    revisions=existing.revisions,
                    action_id=existing.id,
                )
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
            confirmed_id = existing.id

        # 4. authorization: consume the one-shot grant
        # ``artifact.create`` is the only grant-free WRITE tool
        # (``requires_grant=False``); the native runtime already calls it
        # directly. Every other WRITE tool keeps the guarded default of forced
        # authorization, and READ/PROPOSE honour ``requires_grant`` exactly.
        scope = self._scope_for_command(run_id, tool_name, command)
        if _requires_authorization(spec):
            self._authorizations.consume(
                command.authorization_ref,
                run_id=run_id,
                action_category=tool_name,
                scope=scope,
            )

        # 5. expected revision must still match
        if command.target is not None:
            self._assert_revision(command.target)

        # 6. execute, then record the committed result
        handler = spec.handler
        if handler is None:  # pragma: no cover - catalog.require already refused
            raise ToolNotAllowed(
                f"tool '{tool_name}' has no handler",
                detail={"reason": ToolPolicyReason.UNKNOWN_TOOL.value, "tool": tool_name},
            )
        # The handler gets a context that knows which run it is writing for
        # (contracts §6.4: the artifact row carries its ``run_id``) and which
        # dispatch it belongs to (contracts §7.1 rule 2: a domain service's
        # dedupe key is always this command's key, never one minted downstream).
        # Every other field is the one the composition handed over.
        context = replace(
            self._context,
            run_id=run_id,
            idempotency_key=command.idempotency_key,
            authorized_material=policy.authorized_material,
        )
        result: ToolResult = handler(context, command.payload)
        if confirmed_id is not None:
            updated = self._store.update_action(
                confirmed_id,
                status=APPLIED_STATUS,
                fields={
                    "resource_ids": tuple(result.resource_ids),
                    "revisions": dict(result.revisions),
                },
            )
            if updated is None:  # pragma: no cover - defensive
                raise ActionNotFound(f"action {confirmed_id} disappeared")
            stored = updated
        else:
            stored = self._store.record_action(
                ActionRecord(
                    id=self._new_id(),
                    run_id=run_id,
                    tool_name=tool_name,
                    command_id=command.command_id,
                    idempotency_key=command.idempotency_key,
                    fingerprint=fingerprint,
                    status=APPLIED_STATUS,
                    resource_ids=tuple(result.resource_ids),
                    revisions=dict(result.revisions),
                    created_at=self._clock(),
                )
            )
        self._announce(spec, run_id, result)
        return WriteResult(
            status="applied",
            resource_ids=stored.resource_ids,
            revisions=stored.revisions,
            action_id=stored.id,
        )

    # -- internals --------------------------------------------------------
    def _require_policy(
        self,
        run_id: str,
        tool_name: str,
        *,
        arguments: Mapping[str, object] | None = None,
    ) -> ToolPolicySnapshot:
        snapshot = self._runs.tool_policy_for(run_id)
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

    def _announce(self, spec: ToolSpec, run_id: str, result: ToolResult) -> None:
        """Append the events a committed write announces (contracts §6.5).

        Only the newly-applied path calls this: a replay returns
        ``already_applied`` and must not announce the artifact a second time,
        and a refusal never reaches here at all.

        The event goes through the store the dispatcher already holds rather
        than a fresh ``RunEventWriter``: a second writer would own a second text
        buffer, so ordering against buffered ``text_delta`` fragments would be a
        promise this module cannot keep.

        Order matters: the action row is written first. If the append fails, a
        retry replays the recorded result and cannot re-execute the write, so the
        worst case is an artifact without its event, never a second artifact.
        """
        if spec.on_commit is None:
            return
        for draft in spec.on_commit(result):
            self._store.append_event(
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

    def _scope_for(self, record: ActionRecord, spec: ToolSpec) -> dict[str, object]:
        """Scope a confirmation to exactly what the user saw proposed."""

        _ = spec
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
