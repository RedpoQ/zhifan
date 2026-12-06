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

from app.services import artifact_service, artifact_sources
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


_ARTIFACT_ENVELOPE_KEYS = frozenset({"id", "component", "props"})

#: Slider defaults for a missing/invalid ``step``. The catalog requires a
#: positive step; 100 divisions of the range is a predictable, readable default
#: that stays inside the catalog's own bounds.
_SLIDER_DEFAULT_DIVISIONS = 100
_SLIDER_MIN_STEP = 0.001
_SLIDER_MAX_STEP = 1_000_000.0


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _adopt_legacy_field(
    props: dict[str, object], canonical: str, legacy: str
) -> None:
    """Move a legacy prop to its canonical name; canonical always wins.

    When both names are present the canonical value is kept and the legacy key
    is removed, so the frontend validator never sees an unknown prop alias.
    """

    if canonical in props and props[canonical] is not None:
        props.pop(legacy, None)
        return
    if legacy in props:
        props[canonical] = props.pop(legacy)
    else:
        props.pop(legacy, None)


def _default_slider_step(minimum: object, maximum: object) -> float:
    if _is_number(minimum) and _is_number(maximum):
        span = float(maximum) - float(minimum)
        if span > 0:
            return min(_SLIDER_MAX_STEP, max(_SLIDER_MIN_STEP, span / _SLIDER_DEFAULT_DIVISIONS))
    return 1.0


def _canonical_component_props(
    component: str, props: Mapping[str, object]
) -> dict[str, object]:
    """Translate the legacy prompt field names into the v1 catalog contract."""

    canonical = dict(props)
    if component == "comparison":
        _adopt_legacy_field(canonical, "leftLabel", "leftTitle")
        _adopt_legacy_field(canonical, "rightLabel", "rightTitle")
    elif component == "hint":
        _adopt_legacy_field(canonical, "summary", "title")
        _adopt_legacy_field(canonical, "body", "text")
    elif component == "slider":
        _adopt_legacy_field(canonical, "value", "initialValue")
        # ``title`` was a legacy stand-in for the required label: canonical
        # ``label`` wins, and ``title`` is only used when no label was sent.
        _adopt_legacy_field(canonical, "label", "title")
        step = canonical.get("step")
        if not (_is_number(step) and float(step) > 0):
            canonical["step"] = _default_slider_step(
                canonical.get("min"), canonical.get("max")
            )
    return canonical


def normalize_artifact_arguments(arguments: Mapping[str, object]) -> dict[str, object]:
    """Ensure ``blocks`` items carry ``id``/``props`` and v1 catalog fields.

    Older prompts told the model to use ``leftTitle``/``rightTitle``, a hint's
    ``title``/``text`` and a slider's ``initialValue`` with an optional ``step``.
    The runtime keeps those runs usable by translating them, preferring the
    canonical field when both are present.
    """

    normalized = dict(arguments)
    raw_blocks = normalized.get("blocks")
    if not isinstance(raw_blocks, list):
        return normalized
    blocks: list[object] = []
    for index, entry in enumerate(raw_blocks, start=1):
        if not isinstance(entry, Mapping):
            blocks.append(entry)
            continue
        item = dict(entry)
        if not isinstance(item.get("id"), str) or not str(item.get("id")).strip():
            item["id"] = f"el_{index}"
        raw_props = item.get("props")
        if isinstance(raw_props, Mapping):
            props = dict(raw_props)
        else:
            props = {
                key: value
                for key, value in item.items()
                if key not in _ARTIFACT_ENVELOPE_KEYS
            }
        component = item.get("component")
        if isinstance(component, str):
            props = _canonical_component_props(component, props)
        item = {
            "id": item["id"],
            "component": component,
            "props": props,
        }
        blocks.append(item)
    normalized["blocks"] = blocks
    return normalized


def _artifact_practice_question(arguments: Mapping[str, object]) -> str | None:
    """The optional practice binding (``questionId``).

    A bound card is the only shape whose submission can become weakness
    evidence, because a WeaknessItem needs a real question and learning unit.
    The id is stored, not verified here: the annotation is a reference the
    submission path resolves through the answer service, and an id that no
    longer exists degrades to "未自动判定" instead of claiming a blind spot.

    This is the one check in this handler the gate cannot make: the rule is
    "non-blank after trimming", and the schema has no ``pattern`` to express it.
    A ``maxLength`` would bound the untrimmed string instead of the stored id, so
    stating it there would be a different rule wearing the same name.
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
    same array as JSON text (contracts §6.4). The shape of ``blocks`` / ``kind`` /
    ``sources`` / ``ephemeral`` is the declared ``input_schema``, enforced by the
    execution gate before this handler runs (#479, #484); the rules are stated
    there once, not here a second time (§5).

    ``sources`` is what the model *claims* it quoted, not what is stored: the
    claim is verified against this run's approved material by the sources owner
    (``artifact_sources``) and must be text this card actually shows, and a claim
    that fails either check is dropped. Storing the claim unchecked would make an
    invented quote read as a citation to the user's own material (#519).
    """
    title = require_argument(arguments, "title")
    blocks = list(arguments["blocks"])
    kind = arguments.get("kind", _DEFAULT_ARTIFACT_KIND)
    sources = _verified_sources(context, arguments.get("sources"), blocks)
    practice_question_id = _artifact_practice_question(arguments)
    ephemeral = bool(arguments.get("ephemeral", False))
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


def _verified_sources(
    context: ToolContext, claims: object, blocks: list[object]
) -> list[dict[str, object]]:
    """The stored source list: claims that locate the material and the card shows.

    Both halves are required: the claim must locate a chunk of this run's approved
    material at its current revision, and the card's own text must contain the
    quote. A run without approved material has nothing to verify against, so its
    artifact records an empty list - the honest "no verifiable source" the field
    already means, not a failure.
    """
    material = context.authorized_material
    if material is None:
        return []
    return artifact_sources.verified_passages(
        claims,
        document_id=material.document_id,
        learning_unit_id=material.learning_unit_id,
        content_revision_id=material.content_revision_id,
        rendered=artifact_sources.blocks_rendered_text(blocks),
        db_path=context.db_path,
        conn=context.connection,
    )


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
                "sources": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "Material passages this card quotes: {chunkId, excerpt}, "
                        "with excerpt copied verbatim from that chunk and appearing "
                        "verbatim in the card's own text. Each claim is checked "
                        "against the material of this run and this card; an "
                        "unchecked claim is dropped instead of stored."
                    ),
                },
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
