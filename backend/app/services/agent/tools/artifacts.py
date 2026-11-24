"""``artifact.create``: the wired write that produces a view, and its event.

This module owns both halves of contracts §6.4 / §6.5: the handler that stores
the artifact and returns the id the store assigned, and the ``artifact_ready``
declaration that tells the client which artifact to open. They live together
because the event payload is built from the stored view — one owner, no second
copy of the field list.

Rule encoded here: this layer does not decompose the component tree. Validity,
whitelisting and degradation belong to the frontend ``decodeOpenUIArtifact``,
and claiming otherwise would be a false "verified" label on data nothing here
checked.
"""

from __future__ import annotations

import json
from typing import Mapping

from app.services import artifact_service
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools.spec import (
    CommittedEvent,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    require_argument,
)

#: The artifact envelope versions this slice writes (contracts §6.2). Exactly one
#: value of each exists today, and the frontend decoder decides from these two
#: numbers whether it can render the document — so they are stated once here
#: instead of being repeated at each call site.
#:
#: `ARTIFACT_CATALOG_VERSION` tracks the frontend component catalog (#131: v2 adds
#: `diagram` / `codeTrace` / `plot` and `bindSliderId`). New rows are written as v2;
#: the frontend decodes v1 rows with the same whitelist because v1 is a strict
#: subset. This layer still does **not** interpret components: it stores the
#: model's blocks verbatim, and it neither generates nor parses SVG/HTML.
ARTIFACT_SCHEMA_VERSION = 1
ARTIFACT_CATALOG_VERSION = 2

#: Used when the model omits ``kind``. The table also accepts ``lesson``; the
#: renderer this slice ships is the OpenUI one, so that is the default.
_DEFAULT_ARTIFACT_KIND = "openui"

#: The kinds the *model* may ask ``artifact.create`` to write. ``interactive_html``
#: is deliberately excluded: it is produced deterministically by
#: ``interactive_explainer_service`` (the POST explainer route), not from model
#: script, and its document shape is a mapping (complexity / summaryMarkdown /
#: html / fallbackBlocks / stateSnapshotTemplate), not an OpenUI ``blocks`` array.
_TOOL_ARTIFACT_KINDS = ("openui", "lesson")


def _artifact_blocks(arguments: Mapping[str, object]) -> list[object]:
    blocks = arguments.get("blocks")
    if not isinstance(blocks, list) or any(
        not isinstance(block, Mapping) for block in blocks
    ):
        raise ToolNotAllowed(
            "argument 'blocks' must be an array of objects",
            detail={"reason": "invalid_arguments", "argument": "blocks"},
        )
    return list(blocks)


def _artifact_sources(arguments: Mapping[str, object]) -> list[object]:
    sources = arguments.get("sources", [])
    if not isinstance(sources, list):
        raise ToolNotAllowed(
            "argument 'sources' must be an array",
            detail={"reason": "invalid_arguments", "argument": "sources"},
        )
    return list(sources)


def _artifact_practice_question(arguments: Mapping[str, object]) -> str | None:
    """The optional practice binding (``questionId``).

    A bound card is the only shape whose submission can become weakness
    evidence, because a WeaknessItem needs a real question and learning unit.
    The id is stored, not verified here: the annotation is a reference the
    submission path resolves through the answer service, and an id that no
    longer exists degrades to "未自动判定" instead of claiming a blind spot.
    """
    value = arguments.get("questionId")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ToolNotAllowed(
            "argument 'questionId' must be a non-empty string",
            detail={"reason": "invalid_arguments", "argument": "questionId"},
        )
    identifier = value.strip()
    if len(identifier) > artifact_service.MAX_IDENTIFIER_LENGTH:
        raise ToolNotAllowed(
            "argument 'questionId' is too long",
            detail={"reason": "invalid_arguments", "argument": "questionId"},
        )
    return identifier


def _artifact_create(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    """Persist one teaching artifact and return the id the store assigned.

    ``document`` is the model's ``blocks`` array untouched and ``raw`` is that
    same array as JSON text (contracts §6.4).
    """
    title = require_argument(arguments, "title")
    blocks = _artifact_blocks(arguments)
    kind = arguments.get("kind", _DEFAULT_ARTIFACT_KIND)
    if not isinstance(kind, str) or kind not in _TOOL_ARTIFACT_KINDS:
        raise ToolNotAllowed(
            "argument 'kind' must be one of "
            + "/".join(_TOOL_ARTIFACT_KINDS),
            detail={"reason": "invalid_arguments", "argument": "kind"},
        )
    sources = _artifact_sources(arguments)
    practice_question_id = _artifact_practice_question(arguments)
    ephemeral = arguments.get("ephemeral", False)
    if not isinstance(ephemeral, bool):
        raise ToolNotAllowed(
            "argument 'ephemeral' must be a boolean",
            detail={"reason": "invalid_arguments", "argument": "ephemeral"},
        )
    try:
        view = artifact_service.create_artifact(
            kind=kind,
            title=title,
            document=blocks,
            raw=json.dumps(blocks, ensure_ascii=False),
            sources=sources,
            catalog_version=ARTIFACT_CATALOG_VERSION,
            schema_version=ARTIFACT_SCHEMA_VERSION,
            run_id=context.run_id,
            ephemeral=ephemeral,
            practice_question_id=practice_question_id,
            db_path=context.db_path,
            # The dispatcher's transaction: the row commits with its receipt and
            # its event, or not at all.
            conn=context.connection,
        )
    except ValueError as exc:
        # The service refuses a document that cannot be stored. That is still the
        # model's argument being unusable, not a new domain failure: the frozen
        # code set has no "bad payload" code, so the existing tool code is used.
        raise ToolNotAllowed(
            f"artifact.create rejected the arguments: {exc}",
            detail={"reason": "invalid_arguments", "tool": "artifact.create"},
        ) from exc

    return _stored_view_result(view)


def _stored_view_result(view: Mapping[str, object]) -> ToolResult:
    """The tool result for one stored artifact: the only place its shape is built."""

    artifact_id = str(view["artifactId"])
    revision = int(view["revision"])  # type: ignore[arg-type]
    return ToolResult(
        payload={"artifact": dict(view)},
        resource_ids=(artifact_id,),
        revisions={artifact_id: revision},
    )


def committed_result(context: ToolContext, artifact_id: str) -> ToolResult:
    """The result of a write that is already committed (a replayed call).

    A replay must answer the model exactly like the call that wrote, and the
    receipt persists ids rather than a copy of the card. The view is therefore
    read back through the same read path a client uses: what the retry reports
    is the stored artifact, never a re-serialisation of the retry's arguments.
    """

    return _stored_view_result(
        artifact_service.get_artifact(artifact_id, db_path=context.db_path)
    )


def _artifact_ready(result: ToolResult) -> tuple[CommittedEvent, ...]:
    """The single event ``artifact.create`` announces (contracts §6.5).

    Built from the stored view rather than from the arguments, so the id and the
    revision in the event are the ones the client can read back over HTTP.
    """
    view = result.payload.get("artifact")
    if not isinstance(view, Mapping) or not view.get("artifactId"):
        # Unreachable through ``_artifact_create``; refusing loudly beats
        # announcing an artifact the client cannot open.
        raise RuntimeError("artifact.create returned no artifact view")
    return (
        CommittedEvent(
            event_type=EventType.ARTIFACT_READY,
            payload={
                "artifactId": view["artifactId"],
                "kind": view["kind"],
                "rendererKind": view["rendererKind"],
                "title": view["title"],
                "revision": view["revision"],
            },
        ),
    )


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="artifact.create",
        group=ToolGroup.ARTIFACT,
        risk=ToolRisk.WRITE,
        description="Create a teaching artifact opened in a new central view.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "blocks"],
            "properties": {
                "title": {"type": "string"},
                "blocks": {"type": "array", "items": {"type": "object"}},
                "kind": {
                    "type": "string",
                    "enum": list(_TOOL_ARTIFACT_KINDS),
                    "default": _DEFAULT_ARTIFACT_KIND,
                },
                "sources": {"type": "array", "items": {"type": "object"}},
                "questionId": {
                    "type": "string",
                    "description": (
                        "Bind this card to one stored practice question so an "
                        "answer or a used hint can be recorded as weakness evidence."
                    ),
                },
                "ephemeral": {"type": "boolean", "default": False},
            },
        },
        handler=_artifact_create,
        requires_grant=False,
        # This handler writes through the dispatch transaction
        # (``ToolContext.connection``), so the card's row, the ``applied`` receipt
        # and the single ``artifact_ready`` event are one commit.
        joins_dispatch_transaction=True,
        # The dependency slice already landed, so neither ``dependsOn`` nor
        # ``unavailableReason`` is reported: the model must not be told to wait
        # for a slice that is here.
        on_commit=_artifact_ready,
    ),
)

__all__ = [
    "ARTIFACT_CATALOG_VERSION",
    "ARTIFACT_SCHEMA_VERSION",
    "SPECS",
    "committed_result",
]
