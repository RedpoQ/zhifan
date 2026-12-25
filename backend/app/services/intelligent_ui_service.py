"""Controlled presentation building and the single production entry.

The model's controlled payload (OpenUI blocks, steps, inline SVG or text) is
validated against the existing renderer contracts here. Invalid payloads never
become executable HTML: they degrade to a readable text artifact whose selection
record names the final renderer, mount, fallback chain and reason code.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services.artifact_revision_validation import validate_revision_document
from app.services.explainer_demo_contract import (
    DEMO_CAPABILITY_VERSION,
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_SVG,
)
from app.services.explainer_demo_templates import SNAPSHOT_TEMPLATE, render_steps_html
from app.services.explainer_document import (
    COMPLEXITY_INTERACTIVE,
    COMPLEXITY_STATIC,
    MATERIAL_SCOPE_MATERIAL,
    MATERIAL_SCOPE_NONE,
)
from app.services.explainer_fallback import build_fallback_blocks
from app.services.explainer_projection import PROVENANCE_MODEL
from app.services.explainer_svg_visualization import (
    render_svg_visualization_html,
    validate_inline_svg,
)
from app.services.explainer_visualization_plan import parse_visualization_plan
from app.services.intelligent_ui_plan import (
    ARTIFACT_CREATE_ANY_OF,
    DEFAULT_VISUALIZATION_GENRE,
    DEFAULT_VISUALIZATION_RATIONALE,
    INTELLIGENT_UI_KEYS,
    INTELLIGENT_UI_VERSION,
    MAX_STEP_LABEL_LENGTH,
    MAX_STEP_TEXT_LENGTH,
    MAX_STEPS,
    MAX_SUMMARY_LENGTH,
    MAX_TEXT_ALTERNATIVE_LENGTH,
    MAX_VISUALIZATION_TEXT_LENGTH,
    PRESENTATION_ARGUMENT_PROPERTIES,
    STEP_KEYS,
    VISUALIZATION_KEYS,
    IntelligentUIPresentationError,
    PayloadRejected,
    PresentationPayload,
    PresentationPlan,
    PresentationRefused,
    clean_text,
    is_presentation_request,
    ready_presentation_payload,
    resolve_payload_kind,
    select_presentation_for_thread,
    ui_identity,
    verify_artifact_binding,
)


def _summary(arguments: Mapping[str, object], title: str) -> str:
    summary = clean_text(arguments.get("summaryMarkdown"))
    if summary:
        return summary[:MAX_SUMMARY_LENGTH]
    alternative = clean_text(arguments.get("textAlternative"))
    if alternative:
        return alternative[:MAX_SUMMARY_LENGTH]
    return title[:MAX_SUMMARY_LENGTH]


def _text_alternative(arguments: Mapping[str, object]) -> str | None:
    value = clean_text(arguments.get("textAlternative"))
    return value[:MAX_TEXT_ALTERNATIVE_LENGTH] if value else None


def _visualization_plan(
    arguments: Mapping[str, object],
    *,
    needed_required: bool,
    title: str,
    learning_intent: str | None,
) -> dict[str, Any] | None:
    raw = arguments.get("visualization")
    if raw is None:
        if not needed_required:
            return None
        return parse_visualization_plan(
            {
                "needed": True,
                "type": "inline_svg",
                "medium": "inline_svg",
                "genre": DEFAULT_VISUALIZATION_GENRE,
                "rationale": DEFAULT_VISUALIZATION_RATIONALE,
                "learningIntent": (learning_intent or title)[
                    :MAX_VISUALIZATION_TEXT_LENGTH
                ],
            }
        )
    if not isinstance(raw, Mapping):
        raise PayloadRejected("visualization:rejected")
    unknown = sorted(set(raw) - VISUALIZATION_KEYS)
    if unknown:
        raise PayloadRejected("visualization:unknown_field")
    candidate: dict[str, Any] = {}
    needed = raw.get("needed")
    if needed is not None and not isinstance(needed, bool):
        raise PayloadRejected("visualization:rejected")
    if isinstance(needed, bool):
        candidate["needed"] = needed
    if needed_required:
        if needed is False:
            raise PayloadRejected("visualization:payload_mismatch")
        candidate["needed"] = True
    for field in ("type", "medium", "genre", "rationale", "learningIntent"):
        value = raw.get(field)
        if isinstance(value, str) and value.strip():
            candidate[field] = value.strip()
    if not candidate.get("type") and not candidate.get("medium"):
        candidate["type"] = "inline_svg" if needed_required else "text"
        candidate["medium"] = candidate["type"]
    candidate.setdefault("needed", False)
    candidate.setdefault("genre", DEFAULT_VISUALIZATION_GENRE)
    candidate.setdefault("rationale", DEFAULT_VISUALIZATION_RATIONALE)
    candidate.setdefault(
        "learningIntent",
        (learning_intent or title)[:MAX_VISUALIZATION_TEXT_LENGTH],
    )
    try:
        return parse_visualization_plan(candidate)
    except ValueError as exc:
        raise PayloadRejected("visualization:rejected") from exc


def _parse_steps(arguments: Mapping[str, object]) -> list[dict[str, Any]]:
    raw_steps = arguments.get("steps")
    if not isinstance(raw_steps, list) or not (1 <= len(raw_steps) <= MAX_STEPS):
        raise PayloadRejected("steps:rejected")
    cleaned: list[dict[str, Any]] = []
    for entry in raw_steps:
        if not isinstance(entry, Mapping):
            raise PayloadRejected("steps:rejected")
        if set(entry) - STEP_KEYS:
            raise PayloadRejected("steps:unknown_field")
        label = clean_text(entry.get("label"))
        text = clean_text(entry.get("text"))
        page = entry.get("page")
        if not label or not text:
            raise PayloadRejected("steps:rejected")
        if page is not None and (
            isinstance(page, bool) or not isinstance(page, int) or page < 0
        ):
            raise PayloadRejected("steps:rejected")
        cleaned.append(
            {
                "label": label[:MAX_STEP_LABEL_LENGTH],
                "text": text[:MAX_STEP_TEXT_LENGTH],
                "page": page,
            }
        )
    return cleaned


def _openui_document(
    plan: PresentationPlan,
    *,
    title: str,
    arguments: Mapping[str, object],
) -> PresentationPayload:
    blocks = arguments.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise PayloadRejected("openui:missing")
    try:
        validate_revision_document("openui", blocks)
    except ValueError as exc:
        reason = (
            "openui:unknown_component" if "白名单" in str(exc) else "openui:rejected"
        )
        raise PayloadRejected(reason) from exc
    selection_document = plan.selection_document(artifact_kind="openui", revision=1)
    identity = ui_identity(plan.selection)
    document = {
        "components": blocks,
        "uiSelection": selection_document,
        "uiIdentity": identity,
    }
    return PresentationPayload(
        kind="openui",
        title=title,
        document=document,
        raw=json.dumps(blocks, ensure_ascii=False),
        renderer=plan.selection.renderer,
        capability=plan.selection.selected_capability,
        fallback_reason=plan.fallback_reason,
        degraded=plan.degraded,
        selection_document=selection_document,
        ui_identity=identity,
        plan=plan,
    )


def _interactive_document(
    plan: PresentationPlan,
    *,
    title: str,
    arguments: Mapping[str, object],
    material_scope: str,
) -> dict[str, Any]:
    summary = _summary(arguments, title)
    text_alt = _text_alternative(arguments)
    visualization = _visualization_plan(
        arguments,
        needed_required=plan.selection.renderer == "static_svg",
        title=title,
        learning_intent=plan.selection.objective.content_text
        or plan.selection.objective.action_text,
    )
    selection_document = plan.selection_document(
        artifact_kind="interactive_html", revision=1
    )
    identity = ui_identity(plan.selection)
    base: dict[str, Any] = {
        "title": title,
        "kind": "interactive_html",
        "materialScope": material_scope,
        "summaryMarkdown": summary,
        "textAlternative": text_alt,
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": PROVENANCE_MODEL,
        "visualization": visualization,
        "uiSelection": selection_document,
        "uiIdentity": identity,
    }
    if plan.selection.renderer == "static_svg":
        raw_svg = arguments.get("svg")
        if not isinstance(raw_svg, str) or not raw_svg.strip():
            raise PayloadRejected("svg:missing")
        try:
            canonical = validate_inline_svg(raw_svg)
        except ValueError as exc:
            raise PayloadRejected("svg:rejected") from exc
        html = render_svg_visualization_html(
            title=title,
            summary=summary,
            svg=canonical,
            snapshot_template=SNAPSHOT_TEMPLATE,
        )
        base.update(
            {
                "complexity": COMPLEXITY_INTERACTIVE,
                "html": html,
                "fallbackBlocks": build_fallback_blocks(
                    summary, [], text_alternative=text_alt
                ),
                "demoShape": DEMO_SHAPE_SVG,
                "demoShapeVersion": DEMO_CAPABILITY_VERSION,
            }
        )
    else:
        steps = _parse_steps(arguments)
        html = render_steps_html(
            title=title,
            summary=summary,
            steps=steps,
            snapshot_template=SNAPSHOT_TEMPLATE,
        )
        base.update(
            {
                "complexity": COMPLEXITY_INTERACTIVE,
                "html": html,
                "fallbackBlocks": build_fallback_blocks(
                    summary,
                    [step["text"] for step in steps],
                    text_alternative=text_alt,
                ),
                "demoShape": DEMO_SHAPE_STEPS,
                "demoShapeVersion": DEMO_CAPABILITY_VERSION,
            }
        )
    try:
        validate_revision_document("interactive_html", base)
    except ValueError as exc:
        reason = (
            "svg:rejected"
            if plan.selection.renderer == "static_svg"
            else "steps:rejected"
        )
        raise PayloadRejected(reason) from exc
    return base


def _text_document(
    plan: PresentationPlan,
    *,
    title: str,
    arguments: Mapping[str, object],
    material_scope: str,
) -> dict[str, Any]:
    summary = _summary(arguments, title)
    text_alt = _text_alternative(arguments)
    reason = plan.fallback_reason
    selection_document = plan.selection_document(
        artifact_kind="interactive_html", revision=1
    )
    identity = ui_identity(plan.selection)
    try:
        visualization = _visualization_plan(
            arguments,
            needed_required=False,
            title=title,
            learning_intent=plan.selection.objective.content_text
            or plan.selection.objective.action_text,
        )
    except PayloadRejected:
        if not reason:
            raise
        visualization = None
    document: dict[str, Any] = {
        "title": title,
        "kind": "interactive_html",
        "complexity": COMPLEXITY_STATIC,
        "materialScope": material_scope,
        "summaryMarkdown": summary,
        "html": "",
        "fallbackBlocks": [],
        "textAlternative": text_alt,
        "stateSnapshotTemplate": SNAPSHOT_TEMPLATE,
        "provenance": PROVENANCE_MODEL,
        "demoShape": DEMO_SHAPE_STEPS,
        "demoShapeVersion": DEMO_CAPABILITY_VERSION,
        "degraded": bool(reason),
        "visualization": visualization,
        "uiSelection": selection_document,
        "uiIdentity": identity,
    }
    if reason:
        document["reason"] = reason
        document["demoFallbackReason"] = reason
    try:
        validate_revision_document("interactive_html", document)
    except ValueError as exc:
        raise PayloadRejected("text:rejected") from exc
    return document


def build_presentation(
    plan: PresentationPlan,
    *,
    title: str,
    arguments: Mapping[str, object],
    material_scope: str = MATERIAL_SCOPE_NONE,
) -> PresentationPayload:
    if plan.fallback_reason or plan.degraded or plan.selection.renderer == "text":
        document = _text_document(
            plan, title=title, arguments=arguments, material_scope=material_scope
        )
        return PresentationPayload(
            kind="interactive_html",
            title=title,
            document=document,
            raw=_summary(arguments, title),
            renderer=plan.selection.renderer,
            capability=plan.selection.selected_capability,
            fallback_reason=plan.fallback_reason,
            degraded=plan.degraded,
            selection_document=document["uiSelection"],
            ui_identity=document["uiIdentity"],
            plan=plan,
        )
    if plan.selection.renderer == "openui":
        return _openui_document(plan, title=title, arguments=arguments)
    if plan.selection.renderer in ("controlled_html", "static_svg"):
        document = _interactive_document(
            plan, title=title, arguments=arguments, material_scope=material_scope
        )
        return PresentationPayload(
            kind="interactive_html",
            title=title,
            document=document,
            raw=_summary(arguments, title),
            renderer=plan.selection.renderer,
            capability=plan.selection.selected_capability,
            fallback_reason=plan.fallback_reason,
            degraded=plan.degraded,
            selection_document=document["uiSelection"],
            ui_identity=document["uiIdentity"],
            plan=plan,
        )
    raise PayloadRejected("renderer:unsupported")


def prepare_presentation(
    *,
    thread_id: str,
    db_path: Path | str,
    arguments: Mapping[str, object],
    title: str,
    expected_revision: int | None = None,
    objective_version_id: str | None = None,
    activity_id: str | None = None,
    source_revision_id: str | None = None,
    material_scope: str = MATERIAL_SCOPE_NONE,
) -> PresentationPayload:
    from app.services import learning_ui_selection

    payload_kind = resolve_payload_kind(arguments)
    intent = arguments.get("learningIntent")
    medium = arguments.get("recommendedMedium")
    try:
        plan = select_presentation_for_thread(
            thread_id=thread_id,
            db_path=db_path,
            intent=intent,
            recommended_medium=medium,
            payload_kind=payload_kind,
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
    except learning_ui_selection.LearningUISelectionError as exc:
        raise PresentationRefused(exc.code, str(exc)) from exc
    try:
        return build_presentation(
            plan, title=title, arguments=arguments, material_scope=material_scope
        )
    except PayloadRejected as exc:
        fallback_plan = select_presentation_for_thread(
            thread_id=thread_id,
            db_path=db_path,
            intent=intent,
            recommended_medium=medium,
            payload_kind=payload_kind,
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
            forced_reason=exc.reason,
        )
        return build_presentation(
            fallback_plan,
            title=title,
            arguments=arguments,
            material_scope=material_scope,
        )


def create_presentation_artifact(
    *,
    context: Any,
    arguments: Mapping[str, object],
    title: str,
    sources: list[dict[str, object]],
    openui_catalog_version: int,
    openui_schema_version: int,
) -> Mapping[str, Any]:
    thread_id = getattr(context, "authorized_thread_id", None)
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise PresentationRefused(
            "missing_thread",
            "artifact.create presentation selection requires an authorized "
            "study thread",
        )
    if (
        arguments.get("practiceQuestion") is not None
        or arguments.get("questionId") is not None
    ):
        raise PresentationRefused(
            "practice_binding_unsupported",
            "presentation selection cannot create or bind practice questions",
        )
    material = getattr(context, "authorized_material", None)
    presentation = prepare_presentation(
        thread_id=thread_id.strip(),
        db_path=context.db_path,
        arguments=arguments,
        title=title,
        expected_revision=getattr(context, "authorized_thread_revision", None),
        material_scope=(
            MATERIAL_SCOPE_MATERIAL if material is not None else MATERIAL_SCOPE_NONE
        ),
    )
    from app.services import artifact_service
    from app.services.interactive_explainer_service import (
        EXPLAINER_CATALOG_VERSION,
        EXPLAINER_SCHEMA_VERSION,
    )

    openui = presentation.kind == "openui"
    try:
        return artifact_service.create_artifact(
            kind=presentation.kind,
            title=presentation.title,
            document=presentation.document,
            raw=presentation.raw,
            sources=sources,
            catalog_version=(
                openui_catalog_version if openui else EXPLAINER_CATALOG_VERSION
            ),
            schema_version=(
                openui_schema_version if openui else EXPLAINER_SCHEMA_VERSION
            ),
            run_id=getattr(context, "run_id", None),
            ephemeral=bool(arguments.get("ephemeral", False)),
            practice_question_id=None,
            db_path=context.db_path,
            conn=getattr(context, "connection", None),
        )
    except ValueError as exc:
        raise PresentationRefused("artifact_rejected", str(exc)) from exc


__all__ = [
    "ARTIFACT_CREATE_ANY_OF",
    "INTELLIGENT_UI_KEYS",
    "INTELLIGENT_UI_VERSION",
    "IntelligentUIPresentationError",
    "MATERIAL_SCOPE_MATERIAL",
    "MATERIAL_SCOPE_NONE",
    "PRESENTATION_ARGUMENT_PROPERTIES",
    "PayloadRejected",
    "PresentationPayload",
    "PresentationPlan",
    "PresentationRefused",
    "build_presentation",
    "create_presentation_artifact",
    "is_presentation_request",
    "prepare_presentation",
    "ready_presentation_payload",
    "select_presentation_for_thread",
    "verify_artifact_binding",
]
