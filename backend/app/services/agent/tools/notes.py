"""Note tools: ``note.create`` / ``note.patch`` are wired; ``note.link`` is not.

Both wired handlers call ``note_service`` and report what the service read back —
the stored id and revision, never the arguments (contracts §7.1 rule 3). The
stop conditions live here because they are the tool layer's own judgement calls:

* a non-empty ``goalIds`` is refused rather than dropped (§7.2): ``create_note``
  has no goal-link parameter, so creating the note anyway would let the caller
  believe the link exists;
* ``patch`` is a whitelist, not a free-form object (§7.3): anything other than
  ``title`` / ``body`` addresses fields owned by another write path.

``note.link`` stays a declaration on purpose (§7.4): ``note_links`` are derived
from the body's ``[[wikilink]]`` by one writer, so registering a second one here
would fork the rule.
"""

from __future__ import annotations

from typing import Mapping

from app.services import note_service
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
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
    exists.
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
            "note.create cannot link goals: create the note, then link it explicitly",
            detail={"reason": "invalid_arguments", "argument": "goalIds"},
        )


def _note_create(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Create one note at revision 1 (contracts §7.2).

    ``body`` is the model's Markdown and maps to the domain's ``body_markdown``;
    the note id is assigned by the service, so nothing here invents one.
    """
    title = require_argument(arguments, "title")
    body = string_argument(arguments, "body")
    _reject_goal_ids(arguments)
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
    untouched — this layer neither rewrites nor swallows it.
    """
    note_id = require_argument(arguments, "noteId")
    expected = arguments.get("expectedRevision")
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
        raise ToolNotAllowed(
            "argument 'expectedRevision' must be a positive integer",
            detail={"reason": "invalid_arguments", "argument": "expectedRevision"},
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
        description="Create a note from an explicitly requested title and body.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "body"],
            "properties": {
                "title": {"type": "string", "maxLength": 200},
                "body": {"type": "string"},
                "goalIds": {"type": "array", "items": {"type": "string"}},
            },
        },
        handler=_note_create,
        requires_grant=True,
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
                "patch": {"type": "object"},
            },
        },
        handler=_note_patch,
        requires_grant=True,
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
