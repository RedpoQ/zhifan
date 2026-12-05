"""The tool contract: value types, error classes, and the shared shape checks.

Nothing here is a tool. This module states what a tool *is* (``ToolSpec``), what
a tool call receives (``ToolContext``) and returns (``ToolResult``), and what a
committed write announces (``CommittedEvent``). The helpers at the bottom are
the checks those modules share — stated once, so ``note.create`` and
``document.read_unit`` cannot drift into two notions of "required".

Rules encoded here:

* one definition per tool: name, risk, JSON Schema, handler, and the dependency
  it needs. The run service and the MCP server read the same specs, so the
  model-facing tool list cannot drift from the executable one;
* an unavailable tool stays visible with a stated reason, which is what lets the
  UI say "笔记功能尚未就绪" rather than "已完成";
* a write that commits declares the event it announces (contracts §6.5), next to
  its handler: one owner for the event name and its payload, and the dispatcher
  remains the only writer of events;
* a domain refusal keeps its own meaning at the execution boundary (contracts
  §7.1 rule 5): one table of domain error types maps to a named reason, so no
  transport can turn "your argument is wrong" into "this tool is broken".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Mapping

from app.services.agent.run_service import AgentError
from app.services.agent.policy_snapshot import ToolPolicyReason
from app.services.activity_service import ActivityError
from app.services.goal_intent_service import GoalError
from app.services.note_service import NoteError

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext


class ToolGroup(StrEnum):
    QUERY = "query"
    WORKSPACE = "workspace"
    NOTE = "note"
    GOAL = "goal"
    ACTIVITY = "activity"
    REVIEW = "review"
    ARTIFACT = "artifact"


class ToolRisk(StrEnum):
    READ = "read"
    PROPOSE = "propose"
    WRITE = "write"


class ToolResourceNotFound(AgentError):
    """The requested domain object does not exist (frozen RESOURCE_NOT_FOUND)."""

    code = "RESOURCE_NOT_FOUND"


class ToolNotAllowed(AgentError):
    """The tool is unknown, out of scope, or its dependency has not landed.

    No new error code is invented: the frozen set has no "tool" code, and this
    failure is exactly "the runtime cannot perform this capability".
    """

    code = "MODEL_CAPABILITY_UNSUPPORTED"


@dataclass(frozen=True, slots=True)
class WriteTarget:
    """The exact resource revision a write addresses.

    Stated next to the tool contract because a proposal has to show the user
    which version it will edit (``tool_proposed.payload.target``) and the
    dispatcher has to bind the confirmation to that same number.
    """

    resource_id: str
    expected_revision: int


@dataclass(frozen=True, slots=True)
class ProposalPlan:
    """What a native proposal shows, and the version it binds.

    ``payload`` is the validated argument set the execution owner will finally
    run: only the fields the user is asked to review, never a run id, an
    authorization reference or a caller-supplied internal identifier.
    ``target`` is the exact revision the confirmation is bound to; ``None`` for
    a create, which has no version yet.
    """

    payload: Mapping[str, object]
    target: WriteTarget | None = None


ProposalPlanBuilder = Callable[
    [Mapping[str, object], Mapping[str, object] | None], "ProposalPlan"
]


@dataclass(frozen=True, slots=True)
class ToolContext:
    db_path: Path | str
    #: The run a write belongs to, when there is one. A read tool ignores it; a
    #: write tool stamps it on the row it creates. ``None`` is the honest value
    #: outside a run (the MCP stdio path has no run), so it has to be optional.
    run_id: str | None = None
    #: The dispatch's ``command.idempotency_key``, which is the *only* source of
    #: a write's dedupe key (contracts §7.1 rule 2). The handler passes this same
    #: value to its domain service instead of minting a second key; ``None``
    #: outside a dispatch, where no write can happen anyway.
    idempotency_key: str | None = None
    #: Exact material approved in the run's tool policy. A scoped read returns
    #: this frozen projection instead of fetching a broader or newer body.
    authorized_material: MaterialContext | None = None
    #: The current study thread confirmed by the run's frozen policy. The model
    #: never supplies this identity; scoped thread tools may only read it.
    authorized_thread_id: str | None = None
    authorized_thread_revision: int | None = None
    #: The open write transaction the execution owner is running this call in
    #: (``AgentStore.write_transaction``), when there is one. A write whose row
    #: must commit together with its receipt and its announced event inserts
    #: through this handle; opening a second connection would either block on
    #: the held write lock or land a row nothing recorded. ``None`` is the honest
    #: value everywhere else (a read tool, the MCP stdio path, a handler called
    #: directly), and those writes keep opening their own connection.
    connection: sqlite3.Connection | None = None


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a successful tool call returns.

    A write result must carry the real persisted ids and revisions; a read
    result carries data and no ids. An empty ``resource_ids`` on a write is a
    bug, not a style choice.
    """

    payload: Mapping[str, object] = field(default_factory=dict)
    resource_ids: tuple[str, ...] = ()
    revisions: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CommittedEvent:
    """One event a write announces after its result is committed.

    Declaration only: ``ActionDispatcher`` is the single writer, because the
    event has to be skipped when a replay returns ``already_applied`` and only
    the dispatcher knows which path ran.
    """

    event_type: str
    payload: Mapping[str, object]


ToolHandler = Callable[[ToolContext, Mapping[str, object]], ToolResult]
CommittedEventBuilder = Callable[[ToolResult], tuple[CommittedEvent, ...]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    group: ToolGroup
    risk: ToolRisk
    description: str
    input_schema: Mapping[str, object]
    handler: ToolHandler | None
    requires_grant: bool = False
    depends_on: str | None = None
    unavailable_reason: str | None = None
    #: What this tool announces once its write committed; ``None`` announces
    #: nothing (every read tool, and every write tool without an event).
    on_commit: CommittedEventBuilder | None = None
    #: Whether this tool's handler inserts through ``ToolContext.connection`` when
    #: the dispatcher supplies one. Only such a tool can commit its row, its
    #: receipt and its announced event in one transaction (``artifact.create``).
    #: The default is ``False`` and must stay that way for a handler that opens
    #: its own connection: running it while the dispatch holds the database write
    #: lock would make it wait on a lock this thread is holding.
    joins_dispatch_transaction: bool = False
    #: A Native run may only *propose* this write: the model-facing call records
    #: a proposal and never runs the handler. The live run executes it once the
    #: user confirms, in the transaction that re-checks the confirmed action.
    native_proposal: bool = False
    #: The one validator/normalizer a ``native_proposal`` tool uses for both the
    #: preview and the execution payload, so what the user saw and what the
    #: dispatcher will run cannot drift into two different argument sets.
    proposal_plan: ProposalPlanBuilder | None = None

    @property
    def available(self) -> bool:
        return self.handler is not None and self.unavailable_reason is None

    def public_view(self) -> dict[str, object]:
        return {
            "name": self.name,
            "group": str(self.group),
            "risk": str(self.risk),
            "description": self.description,
            "inputSchema": dict(self.input_schema),
            "requiresGrant": self.requires_grant,
            "available": self.available,
            "unavailableReason": self.unavailable_reason,
            "dependsOn": self.depends_on,
        }


# ---------------------------------------------------------------------------
# Shared argument shape checks (no domain rules)
# ---------------------------------------------------------------------------


def require_argument(arguments: Mapping[str, object], key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolNotAllowed(
            f"argument '{key}' is required",
            detail={"reason": "invalid_arguments", "argument": key},
        )
    return value


def string_argument(arguments: Mapping[str, object], key: str) -> str:
    """A required string argument whose emptiness the domain decides.

    ``note.create`` refuses a blank title but accepts an empty body, and that
    split belongs to the note service (contracts §7.1 rule 6): repeating it here
    would fork the rule.
    """
    value = arguments.get(key)
    if not isinstance(value, str):
        raise ToolNotAllowed(
            f"argument '{key}' is required",
            detail={"reason": "invalid_arguments", "argument": key},
        )
    return value


def optional_positive_int(arguments: Mapping[str, object], key: str) -> int | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ToolNotAllowed(
            f"argument '{key}' must be a positive integer",
            detail={"reason": "invalid_arguments", "argument": key},
        )
    return value


def dispatch_key(context: ToolContext, tool: str) -> str:
    """The dispatch's own key, never a second one (contracts §7.1 rule 2).

    A write reached through ``ActionDispatcher`` always has a key. Without one
    here the write would either create a duplicate on retry or need a locally
    minted key, and both are worse than refusing: the capability is simply not
    reachable on this path.
    """
    key = context.idempotency_key
    if not key:
        raise ToolNotAllowed(
            f"{tool} needs the dispatch idempotency key",
            detail={"reason": ToolPolicyReason.UNAVAILABLE.value, "tool": tool},
        )
    return key


#: The one wording for a declared tool whose domain service has not landed. It
#: is stated once because it is shown to the model and to the user ("笔记功能尚
#: 未就绪" comes from here), so two spellings would be two answers to the same
#: question.
UNWIRED_REASON = "the agent write path is not wired yet"


def unavailable_handler(name: str, depends_on: str, reason: str) -> ToolHandler:
    """A refusing stub for a declared tool whose domain service has not landed.

    It exists so the declaration is honest: the model-facing list includes the
    tool, calling it raises with the missing slice named, and nothing ever
    claims a save that did not happen.
    """

    def handler(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
        raise ToolNotAllowed(
            f"{name} is not available yet: {reason}",
            detail={
                "reason": ToolPolicyReason.UNAVAILABLE.value,
                "tool": name,
                "dependsOn": depends_on,
            },
        )

    return handler


def unwired(name: str, depends_on: str) -> Mapping[str, object]:
    """The ``handler`` / ``depends_on`` / ``unavailable_reason`` of a stub.

    Spread into the spec: ``ToolSpec(..., **unwired("note.link", "W4-04"))``.
    Both fields describe the same missing slice, so a spec cannot end up naming
    one slice in ``dependsOn`` and another in the reason.
    """

    return {
        "handler": unavailable_handler(name, depends_on, UNWIRED_REASON),
        "depends_on": depends_on,
        "unavailable_reason": f"{UNWIRED_REASON} (slice {depends_on})",
    }


# ---------------------------------------------------------------------------
# Domain refusals at the execution boundary (contracts §7.1 rule 5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DomainRefusal:
    """One domain error class, the reason it keeps on the wire, and the next step.

    Stated once here because every transport reports the same refusal: the frozen
    domain ``code`` and message travel untouched (§7.1 rule 5 — no new error code),
    and only the *outer* reason changes from ``internal_error`` to the domain's
    own name. ``next_step`` is what makes the refusal actionable for the model:
    a rejection it can correct, rather than a tool it believes is broken.
    """

    error_type: type[BaseException]
    reason: str
    next_step: str


#: The domain errors a tool handler may raise. ``NoteError`` / ``ActivityError`` /
#: ``GoalError`` are ``ValueError`` subclasses carrying a frozen code; a plain
#: ``ValueError`` is not in this table on purpose, because it is a handler bug.
DOMAIN_REFUSALS: tuple[DomainRefusal, ...] = (
    DomainRefusal(
        NoteError,
        "note_error",
        "Fix the note arguments (a title of at most 200 characters, for example) "
        "and retry: nothing was written. note.create takes no goal links — create "
        "the note, then link it to goals.",
    ),
    DomainRefusal(
        ActivityError,
        "activity_error",
        "Fix the activity arguments (a real calendar day for occurredAt, for "
        "example) and retry: nothing was recorded.",
    ),
    DomainRefusal(
        GoalError,
        "goal_error",
        "Fix the goal arguments and retry: nothing was written.",
    ),
)

#: ``document_reading.read_learning_unit`` raises the *builtin* ``LookupError`` for
#: an id that is not there. Matched by exact type: ``KeyError`` and ``IndexError``
#: subclass it and are handler bugs, not "this id does not exist" refusals.
LOOKUP_REFUSAL = DomainRefusal(
    LookupError,
    "lookup_error",
    "Check the ids against the material this run was approved for, then retry.",
)


def domain_refusal_detail(exc: BaseException) -> dict[str, object] | None:
    """The ``structuredContent.error`` body for a domain refusal, else ``None``.

    ``None`` means "not a refusal we recognise": the caller must report it as an
    internal error and keep the stack, because that failure is a bug rather than
    an argument the model can correct.
    """

    if type(exc) is LookupError:
        refusal: DomainRefusal | None = LOOKUP_REFUSAL
    else:
        refusal = next(
            (rule for rule in DOMAIN_REFUSALS if isinstance(exc, rule.error_type)),
            None,
        )
    if refusal is None:
        return None
    detail: dict[str, object] = {
        "reason": refusal.reason,
        "message": str(exc),
        "nextStep": refusal.next_step,
    }
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        detail["domainCode"] = code
    return detail

