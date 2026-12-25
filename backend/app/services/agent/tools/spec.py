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
  transport can turn "your argument is wrong" into "this tool is broken";
* the declared ``input_schema`` is a gate, not a comment (#479): the execution
  boundary refuses an argument the schema does not allow, naming the field and
  the rule, before the handler runs and before a one-shot grant is spent.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.activity_service import ActivityError
from app.services.agent.policy_snapshot import (
    AuthorizedReadScope,
    LearningScopeKind,
    ToolPolicyReason,
)
from app.services.agent.run_service import AgentError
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
    authorized_learning_scope: LearningScopeKind = LearningScopeKind.NONE

    @property
    def read_scope(self) -> AuthorizedReadScope:
        """The one server-built read scope every detail check compares against."""

        material = self.authorized_material
        kind = self.authorized_learning_scope
        if kind is LearningScopeKind.NONE and (
            material is not None or self.authorized_thread_id is not None
        ):
            kind = LearningScopeKind.LOCAL
        return AuthorizedReadScope(
            kind=kind,
            document_id=None if material is None else material.document_id,
            learning_unit_id=None if material is None else material.learning_unit_id,
            content_revision_id=(
                None if material is None else material.content_revision_id
            ),
            thread_id=self.authorized_thread_id,
            thread_revision=self.authorized_thread_revision,
        )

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


def refuse_argument(
    field: str, message: str, fix: str, *, rule: str | None = None
) -> ToolNotAllowed:
    """The one body a refused argument carries, built in one place (#762).

    ``field`` is the argument path the model has to change, and ``fix`` is the
    edit that makes the next call legal. Both are stated here rather than at each
    raise site because a refusal that names neither leaves the model guessing,
    and guessing is what turned three of seven ``artifact_create`` calls in the
    ``long`` scenario into the same rejection with no way forward.
    """
    return ToolNotAllowed(
        message,
        detail=ArgumentRefusal(
            field=field, message=message, fix=fix, rule=rule
        ).detail(),
    )


def require_authorized_unit(
    context: ToolContext,
    document_id: str,
    learning_unit_id: str,
    *,
    content_revision_id: str | None = None,
) -> None:
    """Refuse a unit detail outside the run's frozen read scope."""

    if context.read_scope.allows_unit(
        document_id, learning_unit_id, content_revision_id=content_revision_id
    ):
        return
    raise ToolNotAllowed(
        "the requested learning unit is outside this run's authorized read scope",
        detail={"reason": ToolPolicyReason.OUTSIDE_READ_SCOPE.value},
    )


def require_authorized_thread(
    context: ToolContext,
    thread_id: str,
    *,
    revision: int | None = None,
) -> None:
    """Refuse a thread detail outside the run's frozen read scope."""

    if context.read_scope.allows_thread(thread_id, revision=revision):
        return
    raise ToolNotAllowed(
        "the requested study thread is outside this run's authorized read scope",
        detail={"reason": ToolPolicyReason.OUTSIDE_READ_SCOPE.value},
    )


def require_argument(arguments: Mapping[str, object], key: str) -> str:
    """A required, non-blank string argument.

    ``required`` and ``type`` are the declared schema's business and the execution
    gate enforces them (#484); this function stays for the one part no keyword can
    state — *non-blank*. ``minLength: 1`` accepts a string of spaces, and the gate
    has no ``pattern``, so ``" "`` would reach the domain as a real id. Refusing it
    here is not a second copy of the schema rule; it is the part of "required" the
    schema cannot express.
    """
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        raise refuse_argument(
            key,
            f"argument '{key}' is required and must not be blank",
            f"Pass a non-blank string as '{key}' and retry.",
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
        raise refuse_argument(
            key,
            f"argument '{key}' is required and must be a string",
            f"Pass '{key}' as a JSON string and retry.",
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
# The declared schema, enforced at execution time (#479)
# ---------------------------------------------------------------------------

#: The JSON Schema keywords this gate understands. A schema that declares
#: anything else would be a promise nothing keeps, so the set is exhaustive and
#: a test walks every spec's ``input_schema`` against it: adding a constraint to
#: a tool means teaching the gate the keyword first.
SCHEMA_KEYWORDS = frozenset({
    "additionalProperties",
    "anyOf",
    "enum",
    "items",
    "maxLength",
    "maximum",
    "maxItems",
    "minItems",
    "minLength",
    "minProperties",
    "minimum",
    "properties",
    "required",
    "type",
})

#: Documentation-only keywords: they describe a field to the model and gate
#: nothing, so the coverage test must not count them as unenforced constraints.
SCHEMA_ANNOTATIONS = frozenset({"default", "description", "title"})

#: The JSON types ``type`` may name. ``integer`` and ``number`` exclude ``bool``
#: because JSON's ``true`` is not a number, while Python's ``isinstance`` would
#: happily accept it.
SCHEMA_TYPES = frozenset({"array", "boolean", "integer", "null", "number", "object", "string"})


def _json_type(value: object) -> str:
    """The JSON type name of a Python value, for a message the model can act on."""

    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    return type(value).__name__


def _matches_type(value: object, declared: str) -> bool:
    if declared not in SCHEMA_TYPES:
        # A typo in a declaration is not a model error and must not be reported as
        # one: it fails loudly here, and the schema-coverage test keeps it from
        # reaching a run at all.
        raise ValueError(f"unsupported JSON Schema type {declared!r}")
    if declared == "null":
        return value is None
    return _json_type(value) == declared


@dataclass(frozen=True, slots=True)
class ArgumentRefusal:
    """One violated constraint: the field at fault, the rule, and the fix.

    The parts exist because the model has to be able to *correct* the call:
    ``field`` is the path it must change (``patch.title``), ``rule`` is the
    constraint it broke (``maxLength``) and ``fix`` is the edit. A refusal that
    only says "invalid arguments" makes the model guess, and guessing is how a
    stray key turns into a wrong diagnosis of the whole capability.

    ``rule`` is ``None`` for a handler's own refusal: *non-blank* and a calendar
    day are rules the declared schema cannot state, so naming a schema keyword
    there would claim the gate refused a call it never saw.
    """

    field: str
    message: str
    fix: str
    rule: str | None = None

    def detail(self) -> dict[str, object]:
        body: dict[str, object] = {
            "reason": "invalid_arguments",
            "field": self.field,
            "message": self.message,
            "fix": self.fix,
        }
        if self.rule is not None:
            body["rule"] = self.rule
        return body


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _known_keys(schema: Mapping[str, object]) -> str:
    properties = schema.get("properties")
    keys = sorted(str(key) for key in properties) if isinstance(properties, Mapping) else []
    return ", ".join(keys) if keys else "no arguments"


def _check_value(
    schema: Mapping[str, object], value: object, path: str
) -> ArgumentRefusal | None:
    """The first constraint ``value`` breaks, or ``None`` when it satisfies them.

    One violation is reported rather than all of them: the model fixes one field
    per retry either way, and a list of complaints reads as a different error.
    """

    field = path or "arguments"
    declared = schema.get("type")
    if isinstance(declared, str):
        if not _matches_type(value, declared):
            actual = _json_type(value)
            return ArgumentRefusal(
                field=field,
                rule="type",
                message=f"argument '{field}' must be a JSON {declared} (got {actual})",
                fix=f"Send '{field}' as a JSON {declared} and retry.",
            )

    branches = schema.get("anyOf")
    if isinstance(branches, (list, tuple)) and branches:
        first_failure: ArgumentRefusal | None = None
        for branch in branches:
            if not isinstance(branch, Mapping):
                continue
            failure = _check_value(branch, value, path)
            if failure is None:
                first_failure = None
                break
            if first_failure is None:
                first_failure = failure
        if first_failure is not None:
            return first_failure

    options = schema.get("enum")
    if isinstance(options, (list, tuple)) and options:
        allowed = [option for option in options]
        if not any(
            value == option and _json_type(value) == _json_type(option)
            for option in allowed
        ):
            rendered = ", ".join(str(option) for option in allowed)
            return ArgumentRefusal(
                field=field,
                rule="enum",
                message=f"argument '{field}' must be one of: {rendered} (got {value!r})",
                fix=f"Set '{field}' to one of: {rendered}, then retry.",
            )

    if isinstance(value, str):
        min_length = schema.get("minLength")
        max_length = schema.get("maxLength")
        if isinstance(min_length, int) and len(value) < min_length:
            return ArgumentRefusal(
                field=field,
                rule="minLength",
                message=(
                    f"argument '{field}' is {len(value)} character(s); "
                    f"at least {min_length} required"
                ),
                fix=f"Lengthen '{field}' to at least {min_length} character(s) and retry.",
            )
        if isinstance(max_length, int) and len(value) > max_length:
            return ArgumentRefusal(
                field=field,
                rule="maxLength",
                message=(
                    f"argument '{field}' is {len(value)} character(s); "
                    f"at most {max_length} allowed"
                ),
                fix=f"Shorten '{field}' to at most {max_length} character(s) and retry.",
            )

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            return ArgumentRefusal(
                field=field,
                rule="minimum",
                message=f"argument '{field}' must be at least {minimum} (got {value})",
                fix=f"Raise '{field}' to at least {minimum} and retry.",
            )
        if isinstance(maximum, (int, float)) and value > maximum:
            return ArgumentRefusal(
                field=field,
                rule="maximum",
                message=f"argument '{field}' must be at most {maximum} (got {value})",
                fix=f"Lower '{field}' to at most {maximum} and retry.",
            )

    if isinstance(value, (list, tuple)):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            return ArgumentRefusal(
                field=field,
                rule="minItems",
                message=(
                    f"argument '{field}' needs at least {min_items} item(s) "
                    f"(got {len(value)})"
                ),
                fix=f"Pass at least {min_items} item(s) in '{field}' and retry.",
            )
        max_items = schema.get("maxItems")
        if isinstance(max_items, int) and len(value) > max_items:
            return ArgumentRefusal(
                field=field,
                rule="maxItems",
                message=(
                    f"argument '{field}' allows at most {max_items} item(s) "
                    f"(got {len(value)})"
                ),
                fix=f"Pass at most {max_items} item(s) in '{field}' and retry.",
            )
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                nested = _check_value(items, item, f"{path}[{index}]" if path else f"[{index}]")
                if nested is not None:
                    return nested

    if isinstance(value, Mapping):
        required = schema.get("required")
        if isinstance(required, (list, tuple)):
            for key in required:
                if key not in value:
                    name = _join(path, str(key))
                    return ArgumentRefusal(
                        field=name,
                        rule="required",
                        message=f"argument '{name}' is required",
                        fix=f"Pass '{name}' and retry.",
                    )
        min_properties = schema.get("minProperties")
        if isinstance(min_properties, int) and len(value) < min_properties:
            return ArgumentRefusal(
                field=field,
                rule="minProperties",
                message=(
                    f"argument '{field}' needs at least {min_properties} key(s); "
                    f"accepted keys are {_known_keys(schema)}"
                ),
                fix=f"Set at least one of {_known_keys(schema)} in '{field}' and retry.",
            )
        properties = schema.get("properties")
        declared_properties = properties if isinstance(properties, Mapping) else {}
        for key in value:
            name = _join(path, str(key))
            nested_schema = declared_properties.get(key) if isinstance(key, str) else None
            if isinstance(nested_schema, Mapping):
                nested = _check_value(nested_schema, value[key], name)
                if nested is not None:
                    return nested
                continue
            if schema.get("additionalProperties") is False:
                return ArgumentRefusal(
                    field=name,
                    rule="additionalProperties",
                    message=(
                        f"argument '{name}' is not part of this tool's schema; "
                        f"accepted keys are {_known_keys(schema)}"
                    ),
                    fix=f"Remove '{name}' and retry: this tool accepts {_known_keys(schema)}.",
                )

    return None


def validate_tool_arguments(spec: ToolSpec, arguments: Mapping[str, object]) -> None:
    """Refuse ``arguments`` unless they match the tool's declared ``input_schema``.

    The declared schema is the tool list the model was shown, so it is also the
    gate: a value outside it used to travel to the domain (a 201-character title
    became a proposal), past the retriever's clamp (``topK=1000`` answered with
    fewer hits and no hint of truncation) or into an unrelated refusal branch (an
    extra key on a scoped read read as "outside your material").

    Called at the execution boundary, before the handler and before a one-shot
    grant is spent, and it raises the same ``ToolNotAllowed`` every other
    argument refusal raises — ``reason=invalid_arguments`` plus the field, the
    rule and the fix the model needs to correct the call. No new error code
    and no ``domainCode`` are invented: the frozen domain code set has no code for
    "the argument does not match the schema", and reusing ``NoteError``'s code
    here would claim a domain rule fired when none did.
    """

    violation = _check_value(spec.input_schema, arguments, "")
    if violation is None:
        return
    raise ToolNotAllowed(
        f"{spec.name}: {violation.message}", detail=violation.detail()
    )


# ---------------------------------------------------------------------------
# Domain refusals at the execution boundary (contracts §7.1 rule 5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DomainRefusal:
    """One domain error class, the reason it keeps on the wire, and the fix.

    Stated once here because every transport reports the same refusal: the frozen
    domain ``code`` and message travel untouched (§7.1 rule 5 — no new error code),
    and only the *outer* reason changes from ``internal_error`` to the domain's
    own name. ``fix`` is what makes the refusal actionable for the model: a
    rejection it can correct, rather than a tool it believes is broken.

    No ``field`` is reported: a domain refusal is about the value the domain
    judged, not about which argument carried it, and inventing a field name would
    send the model to edit an argument that was never the problem.
    """

    error_type: type[BaseException]
    reason: str
    fix: str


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
        "fix": refusal.fix,
    }
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        detail["domainCode"] = code
    return detail

