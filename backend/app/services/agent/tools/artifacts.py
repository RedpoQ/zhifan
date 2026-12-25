"""``artifact.create``: the wired write that produces a view, and its event.

This module owns both halves of contracts §6.4 / §6.5: the handler that stores
the artifact and returns the id the store assigned, and the ``artifact_ready``
declaration that tells the client which artifact to open. They live together
because the event payload is built from the stored view — one owner, no second
copy of the field list.

Rule encoded here: the create entry validates every block's component and props
through the existing ``openui_catalog`` / ``artifact_revision_validation``
owners before a row is written. Unknown props, wrong types and invalid
references are refused with the field to fix; the frontend
``decodeOpenUIArtifact`` still owns rendering and legacy-document degradation.

The same boundary decides what a card may record as its **source** (#519, #531).
It stores the identity this call was handed - the approved learning unit at its
content revision, plus the run's study thread when the context carries one - and
no per-passage citation.
A citation also has to prove the card *shows* the quoted sentence, and which
props are drawn is a fact about the frontend catalog; the ``props`` here are
untyped JSON, so any "is this prop displayed?" test would be a second owner that
was wrong three reviews running (``bindSliderId``, then
``diagram.edges[].from``/``to``). Cards get their passages back when the catalog
declares it (#531, split out of #519).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from app.models.choice_criterion import choice_instrument
from app.models.question_delivery import LearnerTextContractError
from app.models.question_types import (
    MULTIPLE_CHOICE,
    OPEN_DISCUSSION,
    SINGLE_CHOICE,
    normalize_question_type,
)
from app.services import (
    artifact_service,
    artifact_sources,
    coach_question_service,
    intelligent_ui_service,
)
from app.services.agent.runtime_adapter import EventType
from app.services.agent.tools.spec import (
    CommittedEvent,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    refuse_argument,
    require_argument,
)
from app.services.artifact_revision_validation import validate_revision_document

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


def _contract_prop_name(message: str) -> str | None:
    """The prop the shared validator's message names, when it names one."""

    for pattern in (r"缺少必填属性「([^」]+)」", r"属性「([^」]+)」"):
        match = re.search(pattern, message)
        if match is not None:
            return match.group(1)
    return None


def _contract_block_index(blocks: list[object], message: str) -> int | None:
    """Locate the block a shared-validator message is about."""

    positional = re.search(r"第 (\d+) 个组件", message)
    if positional is not None:
        candidate = int(positional.group(1)) - 1
        if 0 <= candidate < len(blocks):
            return candidate
    for position, block in enumerate(blocks, start=1):
        if not isinstance(block, Mapping):
            continue
        identifier = block.get("id")
        label = (
            identifier
            if isinstance(identifier, str) and identifier.strip()
            else f"#{position}"
        )
        if f"组件 {label}" in message:
            return position - 1
    if "白名单" in message:
        for position, block in enumerate(blocks, start=1):
            if not isinstance(block, Mapping):
                continue
            component = block.get("component")
            if isinstance(component, str) and repr(component) in message:
                return position - 1
    if "id 重复" in message:
        duplicate = message.split("：", 1)[-1].strip()
        seen = 0
        for position, block in enumerate(blocks, start=1):
            if isinstance(block, Mapping) and block.get("id") == duplicate:
                seen += 1
                if seen == 2:
                    return position - 1
    return None


def _artifact_contract_field(blocks: list[object], message: str) -> str:
    """The argument path the model has to edit for one contract violation."""

    index = _contract_block_index(blocks, message)
    base = f"blocks[{index}]" if index is not None else "blocks"
    prop = _contract_prop_name(message)
    if prop is not None:
        return f"{base}.props.{prop}"
    if "白名单" in message:
        return f"{base}.component"
    if "props 必须是对象" in message or "属性组合不合法" in message:
        return f"{base}.props"
    if "缺少 id" in message or "id 重复" in message:
        return f"{base}.id"
    return base


def _validate_artifact_blocks(kind: str, blocks: list[object]) -> None:
    """Refuse blocks the shared OpenUI contract cannot store.

    The canonicalized view is what the frontend and the revision boundary both
    check, so a legacy field name is still accepted here while an unknown prop or
    wrong type is refused with the argument path to fix. The stored blocks are
    not rewritten by this check.
    """

    normalized = normalize_artifact_arguments({"blocks": blocks})["blocks"]
    normalized_blocks = list(normalized) if isinstance(normalized, list) else []
    try:
        validate_revision_document(kind, normalized_blocks)
    except ValueError as exc:
        message = str(exc)
        field = _artifact_contract_field(normalized_blocks, message)
        raise refuse_argument(
            field,
            f"artifact.create rejected the card contract in '{field}': {message}",
            f"Fix '{field}' so every block uses an OpenUI catalog v2 component "
            "with only its declared props, required values and valid references, "
            "then retry: nothing was written.",
        ) from exc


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
        raise refuse_argument(
            "questionId",
            "argument 'questionId' must be a non-empty string",
            "Pass the id of a stored practice question as 'questionId' and retry, "
            "or omit 'questionId' to write no binding.",
        )
    identifier = value.strip()
    if len(identifier) > artifact_service.MAX_IDENTIFIER_LENGTH:
        raise refuse_argument(
            "questionId",
            "argument 'questionId' is too long",
            "Pass a 'questionId' of at most "
            f"{artifact_service.MAX_IDENTIFIER_LENGTH} characters and retry.",
        )
    return identifier


#: Which submit component carries a coach-authored question's text. One entry per
#: question shape the tool may create: a closed-option question is answered by
#: picking options, an open discussion prompt by writing text.
_PRACTICE_SUBMIT_COMPONENT: Mapping[str, str] = {
    SINGLE_CHOICE: "choice",
    MULTIPLE_CHOICE: "choice",
    OPEN_DISCUSSION: "shortAnswer",
}


_PRACTICE_QUESTION_FIX: Mapping[str, str] = {
    "type": (
        "Set 'practiceQuestion.type' to single_choice, multiple_choice or "
        "open_discussion and retry."
    ),
    "stem": (
        "Rewrite 'practiceQuestion.stem' as a self-contained question: drop option "
        "language (选择 / 哪一项 / 下列 / 选项) and dangling openers (它 / 该 / 上述), "
        "put the choices in 'practiceQuestion.options' instead, then retry."
    ),
    "referencePoints": (
        "Pass 'practiceQuestion.referencePoints' with the reference answer for the "
        "open discussion prompt and retry."
    ),
    "options": (
        "Pass at least two 'practiceQuestion.options' whose text differs from one "
        "another, each text being the answer itself (not a bare 'A', 'true' or a "
        "chunk id), then retry."
    ),
    "correctKeys": (
        "Make every 'practiceQuestion.correctKeys' entry name a key declared in "
        "'practiceQuestion.options' and retry."
    ),
}


def _practice_question_refusal(
    practice_question: Mapping[str, object], exc: BaseException
) -> tuple[str, str]:
    """The argument path this refusal is about, and the edit that fixes it.

    ``_PRACTICE_QUESTION_FIX`` is keyed by the argument *inside*
    ``practiceQuestion`` that a refusal is about, and states the edit that makes
    the call legal once for both refusal sources - the write owner (naming the
    argument it refused) and the learner-text contract (naming the part of the row
    it refused) - because neither of them knows the path the model actually sent.
    A refusal that names no argument is a call the model can only retry unchanged
    (#762).

    The ``answer`` part is the one that needs resolving: it is the option text of
    a choice question and the reference answer of an open discussion prompt, so it
    maps to whichever of those arguments carries it.
    """

    part = getattr(exc, "field", None)
    if part == "answer":
        open_discussion = (
            normalize_question_type(str(practice_question.get("type") or ""))
            == OPEN_DISCUSSION
        )
        part = "referencePoints" if open_discussion else "options"
    if not isinstance(part, str) or part not in _PRACTICE_QUESTION_FIX:
        return (
            "practiceQuestion",
            "Simplify 'practiceQuestion' to a single choice or open discussion "
            "question with a declared answer, then retry.",
        )
    return f"practiceQuestion.{part}", _PRACTICE_QUESTION_FIX[part]


def _write_practice_question(
    context: ToolContext, practice_question: Mapping[str, object]
):
    """Store the question this card asks, through the one question write owner.

    The row is written by
    :func:`coach_question_service.create_coach_question_in_connection`
    in the dispatch transaction, so the question and the card either both exist or
    neither does. Nothing about admission, freezing or the learner-visible text
    contract is repeated here (§5); this handler only maps a refusal into the tool
    code the model can act on.

    When the run has authorized material the question is bound to that unit: a
    question stored against a unit this run was not approved for would be usable
    outside its scope. A run with no material is the other case, and not a
    refusal -- a thread can be started from a topic alone (#724), and a coach that
    cannot write one there hands the learner a thread it cannot practise in. That
    question is stored unbound (``learning_unit_id IS NULL``), the same shape an
    objective-backed pack item writes, so it points at no unit rather than at one
    the run never saw.
    """
    material = context.authorized_material
    unit_id = material.learning_unit_id if material is not None else None
    revision_id = material.content_revision_id if material is not None else None
    try:
        return coach_question_service.create_coach_question_in_connection(
            context.connection,
            question_type=str(practice_question.get("type") or ""),
            stem=str(practice_question.get("stem") or ""),
            learning_unit_id=unit_id,
            content_revision_id=revision_id,
            options=list(practice_question.get("options") or []),
            correct_keys=list(practice_question.get("correctKeys") or []),
            reference_points=str(practice_question.get("referencePoints") or ""),
            explanation=str(practice_question.get("explanation") or ""),
        )
    except (LearnerTextContractError, ValueError) as exc:
        field, fix = _practice_question_refusal(practice_question, exc)
        raise refuse_argument(
            field, f"artifact.create refused '{field}': {exc}", fix
        ) from exc


def _bind_practice_component(
    blocks: list[object], question_row: object
) -> list[object]:
    """Point the card's submit component at the question's own text.

    The question row is the single copy of the text (#518): the stored stem and
    the stored option set are the ones that will be judged, so the card renders
    them instead of a second, hand-written copy the model could let drift. A card
    that does not contain exactly one submit component for its question shape is
    refused - "which of these prompts was answered" has no answer.

    Display blocks are left exactly as the model wrote them; this only rewrites
    the one component the learner answers in.
    """
    question_type = normalize_question_type(str(question_row["type"]))
    component = _PRACTICE_SUBMIT_COMPONENT.get(question_type)
    if component is None:  # pragma: no cover - the write above refuses other types
        raise refuse_argument(
            "practiceQuestion.type",
            f"a card cannot present a '{question_type}' question",
            "Use a single_choice, multiple_choice or open_discussion "
            "question and retry.",
        )
    matches = [
        index
        for index, entry in enumerate(blocks)
        if isinstance(entry, Mapping) and entry.get("component") == component
    ]
    if len(matches) != 1:
        raise refuse_argument(
            "blocks",
            f"a card for this question needs exactly one '{component}' block "
            f"(got {len(matches)})",
            f"Put exactly one '{component}' block in 'blocks' (the question owns "
            f"its prompt and options) and retry.",
        )

    props: dict[str, object] = {"prompt": str(question_row["stem"] or "").strip()}
    if component == "choice":
        instrument = choice_instrument(question_row)
        if instrument is None:  # pragma: no cover - the write above refuses these
            raise refuse_argument(
                "practiceQuestion.options",
                "this question has no closed option set to present",
                "Pass at least two 'practiceQuestion.options' with distinct text and "
                "the keys of the correct ones in 'correctKeys', then retry.",
            )
        props["options"] = [option.text for option in instrument.options]

    bound: list[object] = []
    for index, entry in enumerate(blocks):
        if index in matches and isinstance(entry, Mapping):
            kept = dict(entry.get("props") or {})
            # The question owns the prompt and the option list; anything else the
            # model put on this component (a hint, a placeholder) is kept.
            kept.update(props)
            bound.append({**dict(entry), "props": kept})
        else:
            bound.append(entry)
    return bound


def _artifact_create(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    """Persist one teaching artifact and return the id the store assigned.

    ``document`` is the model's ``blocks`` array untouched and ``raw`` is that
    same array as JSON text (contracts §6.4). The shape of ``blocks`` / ``kind`` /
    ``sources`` / ``ephemeral`` is the declared ``input_schema``, enforced by the
    execution gate before this handler runs (#479, #484); the rules are stated
    there once, not here a second time (§5).

    ``sources`` is stored as the identity this card was made in, never as what the
    model says it quoted: this layer cannot tell a displayed prop from a prop that
    references another element, so a passage it recorded could name text the
    reader will not find - a false citation (#519, #531). The model's claims stay
    accepted and are not read; per-passage sources return when the frontend
    catalog exposes the display/reference distinction.

    ``practiceQuestion`` is the one shape that writes a second row (#518): the
    question the card asks. It goes through
    :func:`app.services.coach_question_service.create_coach_question_in_connection`,
    so
    the question is admitted and frozen by the same owner as every other
    question, in this same dispatch transaction - the card and its question exist
    together or not at all. The card then renders the question's own text, which
    is why a card that creates its question carries no copy of the stem or the
    options: there is exactly one place they can be edited into disagreement with
    what gets judged.
    """
    title = require_argument(arguments, "title")
    sources = _identity_sources(context)
    if intelligent_ui_service.is_presentation_request(arguments):
        try:
            view = intelligent_ui_service.create_presentation_artifact(
                context=context,
                arguments=arguments,
                title=title,
                sources=sources,
                openui_catalog_version=ARTIFACT_CATALOG_VERSION,
                openui_schema_version=ARTIFACT_SCHEMA_VERSION,
            )
        except intelligent_ui_service.PresentationRefused as exc:
            raise ToolNotAllowed(str(exc), detail=exc.detail) from exc
        return _stored_view_result(view)
    blocks = list(arguments.get("blocks") or [])
    kind = arguments.get("kind", _DEFAULT_ARTIFACT_KIND)
    practice_question_id = _artifact_practice_question(arguments)
    practice_question = arguments.get("practiceQuestion")
    if practice_question is not None:
        if practice_question_id is not None:
            # A card either creates the question it asks or binds one that exists.
            # Both at once would leave "which text was judged" ambiguous, and the
            # two arguments cannot be made mutually exclusive in the schema.
            raise refuse_argument(
                "practiceQuestion",
                "pass either 'practiceQuestion' or 'questionId', not both",
                "Pass 'practiceQuestion' to write a new question, or 'questionId' "
                "to bind a stored one - never both - then retry.",
            )
        stored_question = _write_practice_question(
            context, practice_question if isinstance(practice_question, Mapping) else {}
        )
        blocks = _bind_practice_component(
            normalize_artifact_arguments({"blocks": blocks})["blocks"],
            stored_question,
        )
        practice_question_id = str(stored_question["id"])
    if isinstance(kind, str) and kind in _TOOL_ARTIFACT_KINDS:
        _validate_artifact_blocks(kind, blocks)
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
        raise refuse_argument(
            "arguments",
            f"artifact.create rejected the arguments: {exc}",
            "Fix 'title' (non-blank), 'blocks' (an array) and, if sent, 'kind' and "
            "'ephemeral' so the card can be stored, then retry: nothing was written.",
        ) from exc

    return _stored_view_result(view)


def _identity_sources(context: ToolContext) -> list[dict[str, object]]:
    """The stored source list: the identity this call was handed.

    The chapter and the thread come from the run's frozen policy, never from the
    model's arguments: the model does not supply the thread it is in, and a
    chapter it was not given cannot be named. A run with neither has nothing to
    point at, so its artifact records an empty list - the honest "no source" the
    field already means, not a failure.

    No passage is recorded here; the reason is in this module's docstring.
    """
    material = context.authorized_material
    return artifact_sources.identity_sources(
        thread_id=context.authorized_thread_id,
        learning_unit_id=material.learning_unit_id if material is not None else None,
        document_id=material.document_id if material is not None else None,
        content_revision_id=(
            material.content_revision_id if material is not None else None
        ),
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
                **intelligent_ui_service.ready_presentation_payload(view),
            },
        ),
    )


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="artifact.create",
        group=ToolGroup.ARTIFACT,
        risk=ToolRisk.WRITE,
        description=(
            "Create a teaching presentation opened in a new central view. Pass "
            "learningIntent and recommendedMedium (or visualization) with blocks, "
            "steps, svg or readable text so the system selects a registered text, "
            "steps, OpenUI or static SVG renderer and degrades to readable text "
            "with a reason on invalid payload. Pass practiceQuestion to also store "
            "the question it asks, so the answer can be judged and reviewed."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["title"],
            "anyOf": intelligent_ui_service.ARTIFACT_CREATE_ANY_OF,
            "properties": {
                "title": {"type": "string"},
                "blocks": {"type": "array", "items": {"type": "object"}},
                **intelligent_ui_service.PRESENTATION_ARGUMENT_PROPERTIES,
                "kind": {
                    "type": "string",
                    "enum": list(_TOOL_ARTIFACT_KINDS),
                    "default": _DEFAULT_ARTIFACT_KIND,
                },
                "sources": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "Accepted and not read: a card stores the learning unit "
                        "it was made in and no per-passage citation. "
                        "Which props are displayed is owned by the frontend "
                        "catalog, so a claim the backend cannot check is a source "
                        "the reader may not find (#531)."
                    ),
                },
                "questionId": {
                    "type": "string",
                    "description": (
                        "Bind this card to one stored practice question so an "
                        "answer or a used hint can be recorded as weakness evidence."
                    ),
                },
                "practiceQuestion": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["type", "stem"],
                    "description": (
                        "Ask a question the coach writes now: the question row and "
                        "the card are written together, and the card shows the "
                        "question's own text (do not repeat the stem or the options "
                        "in blocks). A single/multiple choice question is judged from "
                        "its option set and scheduled for review; an open_discussion "
                        "prompt has no criterion, so it is explicitly never judged and "
                        "never scheduled. The card must contain exactly one 'choice' "
                        "block (choice) or exactly one 'shortAnswer' block "
                        "(open_discussion)."
                    ),
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": [
                                SINGLE_CHOICE,
                                MULTIPLE_CHOICE,
                                OPEN_DISCUSSION,
                            ],
                        },
                        "stem": {"type": "string"},
                        "options": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 8,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["key", "text"],
                                "properties": {
                                    "key": {"type": "string"},
                                    "text": {"type": "string"},
                                },
                            },
                        },
                        "correctKeys": {
                            "type": "array",
                            "minItems": 1,
                            "items": {"type": "string"},
                        },
                        "referencePoints": {
                            "type": "string",
                            "description": (
                                "open_discussion only: stored as the question's "
                                "reference answer. Nothing compares the learner's "
                                "answer with it, and it is not a verdict."
                            ),
                        },
                        "explanation": {"type": "string"},
                    },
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
