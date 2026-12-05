"""Note tools: ``note.create`` / ``note.patch`` are wired; ``note.link`` is not.

In a Native run both note writes are **proposals only** (``native_proposal``):
the model call records a proposal and never runs the handler. The handler runs
when the live run executes the confirmed action, through the dispatch
transaction. ``proposal_plan`` is the one place that turns raw arguments into
the visible payload and target, so the preview and the execution cannot drift.

Both wired handlers call ``note_service`` and report what the service read back —
the stored id and revision, never the arguments (contracts §7.1 rule 3). When the
dispatcher supplies its open transaction the handler uses
``create_note_in_tx`` / ``update_note_in_tx``, so the note row commits together
with its receipt and event. The stop conditions live here because they are the
tool layer's own judgement calls:

* a non-empty ``goalIds`` is refused rather than dropped (§7.2): ``create_note``
  has no goal-link parameter, so creating the note anyway would let the caller
  believe the link exists. The schema does not offer ``goalIds`` at all — a knob
  only empty values survive is a trap the model walks into;
* ``patch`` is a whitelist, not a free-form object (§7.3): anything other than
  ``title`` / ``body`` addresses fields owned by another write path.

``note.link`` stays a declaration on purpose (§7.4): ``note_links`` are derived
from the body's ``[[wikilink]]`` by one writer, so registering a second one here
would fork the rule.
"""

from __future__ import annotations

from typing import Mapping

from app.services import note_service
from app.services.agent.learning_context import note_binding_from_context
from app.services.agent.tools.spec import (
    ProposalPlan,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    WriteTarget,
    dispatch_key,
    require_argument,
    string_argument,
    unwired,
)

#: The only keys ``note.patch`` may carry (contracts §7.3). A free-form patch
#: object would let the caller address fields the note service does not own
#: (revision, dedupe key, deletion), so the accepted set is stated once here and
#: any other key is refused by name instead of being dropped.
NOTE_PATCH_KEYS: tuple[str, ...] = ("title", "body")


def _note_result(write: Mapping[str, object]) -> ToolResult:
    """Report the note the service read back, not the arguments (contracts §7.1 rule 3)."""
    note = write.get("note")
    if not isinstance(note, Mapping) or not note.get("id"):
        # Unreachable through the two handlers below; refusing loudly beats
        # reporting a write without the id the client has to open.
        raise RuntimeError("note write returned no stored note")
    note_id = str(note["id"])
    return ToolResult(
        payload={"note": dict(note), "status": str(write.get("status", ""))},
        resource_ids=(note_id,),
        revisions={note_id: int(note["revision"])},
    )


def _reject_goal_ids(arguments: Mapping[str, object]) -> None:
    """Refuse a non-empty ``goalIds`` instead of silently dropping it (§7.2).

    ``create_note`` has no goal-link parameter, and goal links are a separate
    relation. Creating the note anyway would let the caller believe the link
    exists. The schema no longer offers ``goalIds`` (the model must not be shown
    a knob that only empty values survive), so this stays for an older caller
    and answers with the step that does work rather than a bare "cannot".
    """
    goal_ids = arguments.get("goalIds")
    if goal_ids is None:
        return
    if not isinstance(goal_ids, list):
        raise ToolNotAllowed(
            "argument 'goalIds' must be an array",
            detail={"reason": "invalid_arguments", "argument": "goalIds"},
        )
    if goal_ids:
        raise ToolNotAllowed(
            "note.create takes no goal links: create the note, then link it to goals",
            detail={"reason": "invalid_arguments", "argument": "goalIds"},
        )


def _note_create_plan(
    arguments: Mapping[str, object],
    run_context: Mapping[str, object] | None = None,
) -> ProposalPlan:
    """The one validated shape a create proposal shows and later executes.

    ``body`` is the model's Markdown and maps to the domain's ``body_markdown``;
    the note id is assigned by the service. Only ``title`` / ``body`` are carried:
    ``goalIds`` is not a create parameter, so a non-empty one is refused before
    anything is proposed (creating without the link would be a silent lie).
    ``run_context`` is unused: a create has no existing object to bind.
    """

    _ = run_context
    title = require_argument(arguments, "title")
    body = string_argument(arguments, "body")
    _reject_goal_ids(arguments)
    return ProposalPlan(payload={"title": title, "body": body})


def _note_patch_plan(
    arguments: Mapping[str, object],
    run_context: Mapping[str, object] | None = None,
) -> ProposalPlan:
    """The one validated shape a patch proposal shows and later executes.

    A whitelist, not a free-form object (§7.3): anything other than ``title`` /
    ``body`` addresses a field owned by another write path. The note id and the
    revision the user reviewed are both part of the plan, and the revision is
    also the proposal's target so the confirmation binds that exact version.

    When a run context is supplied (the Native proposal path), the pair must be
    exactly the server-verified binding that run was previewed with
    (``learningContext.stamp`` written after ``require_same_context``). A model
    that names some other note id or version is refused before anything is
    proposed; the model's own arguments never grant scope.
    """

    note_id = require_argument(arguments, "noteId").strip()
    expected = arguments.get("expectedRevision")
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
        raise ToolNotAllowed(
            "argument 'expectedRevision' must be a positive integer",
            detail={"reason": "invalid_arguments", "argument": "expectedRevision"},
        )
    if run_context is not None:
        binding = note_binding_from_context(run_context)
        if binding is None:
            raise ToolNotAllowed(
                "note.patch needs a study-thread note binding verified for this run",
                detail={"reason": "invalid_arguments", "argument": "noteId"},
            )
        if (note_id, expected) != binding:
            raise ToolNotAllowed(
                "note.patch may only edit the note and revision this run was previewed with",
                detail={
                    "reason": "invalid_arguments",
                    "argument": "noteId",
                    "boundNoteId": binding[0],
                    "boundRevision": binding[1],
                },
            )
    patch = arguments.get("patch")
    if not isinstance(patch, Mapping):
        raise ToolNotAllowed(
            "argument 'patch' must be an object",
            detail={"reason": "invalid_arguments", "argument": "patch"},
        )
    unknown = sorted(str(key) for key in patch if key not in NOTE_PATCH_KEYS)
    if unknown:
        raise ToolNotAllowed(
            "argument 'patch' has unsupported key(s): " + ", ".join(unknown),
            detail={"reason": "invalid_arguments", "argument": "patch", "keys": unknown},
        )
    title = patch.get("title")
    body = patch.get("body")
    for key, value in (("title", title), ("body", body)):
        if value is not None and not isinstance(value, str):
            raise ToolNotAllowed(
                f"argument 'patch.{key}' must be a string",
                detail={"reason": "invalid_arguments", "argument": f"patch.{key}"},
            )
    visible: dict[str, object] = {}
    if isinstance(title, str):
        visible["title"] = title
    if isinstance(body, str):
        visible["body"] = body
    return ProposalPlan(
        payload={
            "noteId": note_id,
            "expectedRevision": expected,
            "patch": visible,
        },
        target=WriteTarget(resource_id=note_id, expected_revision=expected),
    )


def _note_create(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Create one note at revision 1 (contracts §7.2).

    When the execution owner supplied its open transaction, the note row is
    written through it: the note, the dispatch receipt and its event then share
    one commit. The direct path keeps its own connection and its own dispatch key.
    """

    plan = _note_create_plan(arguments)
    title = str(plan.payload["title"])
    body = str(plan.payload["body"])
    if context.connection is not None:
        write = note_service.create_note_in_tx(
            context.connection, title=title, body_markdown=body
        )
    else:
        write = note_service.create_note(
            db_path=context.db_path,
            title=title,
            body_markdown=body,
            idempotency_key=dispatch_key(context, "note.create"),
        )
    return _note_result(write)


def _note_patch(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Append one note revision (contracts §7.3).

    A revision conflict is the domain's ``REVISION_CONFLICT`` and is propagated
    untouched — this layer neither rewrites nor swallows it. The in-transaction
    domain check is the authoritative one: the proposal's target only binds what
    the user reviewed, it does not replace ``update_note_in_tx``'s re-read.
    """

    plan = _note_patch_plan(arguments)
    patch = plan.payload["patch"]
    title = patch.get("title")
    body = patch.get("body")
    note_id = str(plan.payload["noteId"])
    expected = int(plan.payload["expectedRevision"])
    if context.connection is not None:
        write = note_service.update_note_in_tx(
            context.connection,
            note_id,
            expected_revision=expected,
            title=title if isinstance(title, str) else None,
            body_markdown=body if isinstance(body, str) else None,
        )
    else:
        write = note_service.update_note(
            note_id,
            expected_revision=expected,
            idempotency_key=dispatch_key(context, "note.patch"),
            db_path=context.db_path,
            title=title if isinstance(title, str) else None,
            body_markdown=body if isinstance(body, str) else None,
        )
    return _note_result(write)


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="note.create",
        group=ToolGroup.NOTE,
        risk=ToolRisk.WRITE,
        description=(
            "Create a note from an explicitly requested title and body. A note is "
            "not linked to goals here: create it, then link it to goals."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "body"],
            "properties": {
                "title": {"type": "string", "maxLength": 200},
                "body": {"type": "string"},
            },
        },
        handler=_note_create,
        requires_grant=True,
        joins_dispatch_transaction=True,
        native_proposal=True,
        proposal_plan=_note_create_plan,
    ),
    ToolSpec(
        name="note.patch",
        group=ToolGroup.NOTE,
        # A patch is a proposal, not a free write: it edits one existing
        # revision and the caller has to state which one.
        risk=ToolRisk.PROPOSE,
        description="Apply a targeted edit to one note revision.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["noteId", "expectedRevision", "patch"],
            "properties": {
                "noteId": {"type": "string"},
                "expectedRevision": {"type": "integer", "minimum": 1},
                # The patch is a whitelist, not a free-form object (contracts
                # §7.3): the same two fields ``_note_patch_plan`` accepts, with
                # the bounds the note service enforces. Declared here so the
                # model sees the whitelist instead of discovering it from a
                # refusal (#479).
                "patch": {
                    "type": "object",
                    "additionalProperties": False,
                    "minProperties": 1,
                    "properties": {
                        "title": {"type": "string", "maxLength": 200},
                        "body": {"type": "string"},
                    },
                },
            },
        },
        handler=_note_patch,
        requires_grant=True,
        joins_dispatch_transaction=True,
        native_proposal=True,
        proposal_plan=_note_patch_plan,
    ),
    ToolSpec(
        name="note.link",
        group=ToolGroup.NOTE,
        risk=ToolRisk.WRITE,
        description="Create a link between two notes.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["fromNoteId", "toNoteId"],
            "properties": {
                "fromNoteId": {"type": "string"},
                "toNoteId": {"type": "string"},
            },
        },
        requires_grant=True,
        **unwired("note.link", "W4-04"),
    ),
)

__all__ = ["NOTE_PATCH_KEYS", "SPECS"]
