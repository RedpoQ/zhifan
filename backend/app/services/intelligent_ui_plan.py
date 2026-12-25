"""Thread-bound selection plan for controlled Learning UI presentations.

This pure-service layer owns the closed first-phase capabilities, the model
intent/medium normalization, the single call into ``learning_ui_selection`` and
the auditable selection record attached to a presentation artifact. It does not
render HTML, call a model or write storage.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.services.learning_ui_contract import TEXT_FALLBACK_ID
from app.services.visual_capability_routing import DEFAULT_REGISTRY

if TYPE_CHECKING:
    from app.services import learning_ui_selection

INTELLIGENT_UI_VERSION = "intelligent_ui_presentation_v1"
INTELLIGENT_UI_KEYS: tuple[str, ...] = (
    "learningIntent",
    "recommendedMedium",
    "visualization",
    "svg",
    "steps",
    "summaryMarkdown",
    "textAlternative",
)
_OPENUI_CAPABILITIES = frozenset(
    capability.id
    for capability in DEFAULT_REGISTRY
    if capability.family == "openui_component"
)
SUPPORTED_CAPABILITIES = _OPENUI_CAPABILITIES | frozenset(
    {"explainer.steps", "explainer.static_svg", TEXT_FALLBACK_ID}
)
_MEDIUM_KINDS: Mapping[str, str] = {
    "openui": "openui",
    "explainer.steps": "steps",
    "steps": "steps",
    "explainer.static_svg": "svg",
    "static_svg": "svg",
    "svg": "svg",
    "inline_svg": "svg",
    "text": "text",
    "markdown": "text",
    TEXT_FALLBACK_ID: "text",
}
_PAYLOAD_RENDERERS: Mapping[str, str] = {
    "openui": "openui",
    "steps": "controlled_html",
    "svg": "static_svg",
}
ARTIFACT_CREATE_ANY_OF: tuple[dict[str, list[str]], ...] = tuple(
    {"required": [key]} for key in ("blocks", *INTELLIGENT_UI_KEYS)
)
VISUALIZATION_KEYS = frozenset(
    {"needed", "type", "medium", "genre", "rationale", "learningIntent"}
)
STEP_KEYS = frozenset({"label", "text", "page"})
MAX_SUMMARY_LENGTH = 4000
MAX_STEP_TEXT_LENGTH = 400
MAX_STEP_LABEL_LENGTH = 80
MAX_STEPS = 8
MAX_TEXT_ALTERNATIVE_LENGTH = 4000
MAX_VISUALIZATION_TEXT_LENGTH = 400
DEFAULT_VISUALIZATION_GENRE = "静态图解"
DEFAULT_VISUALIZATION_RATIONALE = "模型请求的受控呈现方式"
PRESENTATION_ARGUMENT_PROPERTIES: Mapping[str, object] = {
    "learningIntent": {
        "type": "string",
        "description": (
            "Closed learning intent for the thread selection entry, for example "
            "plain_explanation, stepwise_explanation, structural_relation or "
            "text_fallback. The system maps the intent to a registered renderer."
        ),
    },
    "recommendedMedium": {
        "type": "string",
        "description": (
            "Recommended medium from the model: openui, explainer.steps, "
            "explainer.static_svg or text mode. The system validates it "
            "against the payload and registered capabilities."
        ),
    },
    "visualization": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "needed": {"type": "boolean"},
            "type": {"type": "string"},
            "medium": {"type": "string"},
            "genre": {"type": "string"},
            "rationale": {"type": "string"},
            "learningIntent": {"type": "string"},
        },
        "description": (
            "Whether a visual is needed, its medium/type, genre, rationale and "
            "the learning intent it serves. Required to carry needed=true for SVG."
        ),
    },
    "svg": {
        "type": "string",
        "description": (
            "One static self-contained inline SVG with a viewBox. Scripts, "
            "external resources, event handlers, style attributes and links are "
            "rejected; the system wraps it in the trusted frozen shell."
        ),
    },
    "steps": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["label", "text"],
            "properties": {
                "label": {"type": "string"},
                "text": {"type": "string"},
                "page": {"type": "integer", "minimum": 0},
            },
        },
        "description": "1..8 declarative steps rendered by the trusted steps template.",
    },
    "summaryMarkdown": {
        "type": "string",
        "description": (
            "Readable explanation shown above any presentation and "
            "used as text fallback."
        ),
    },
    "textAlternative": {
        "type": "string",
        "description": (
            "Plain readable text kept when a visual payload must degrade to text."
        ),
    },
}


class IntelligentUIPresentationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class PresentationRefused(IntelligentUIPresentationError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)
        self.detail: dict[str, object] = {
            "reason": "selection_rejected",
            "code": code,
            "message": message,
        }


class PayloadRejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PresentationPlan:
    selection: learning_ui_selection.LearningUISelectionRecord
    requested_intent: str | None
    requested_medium: str | None
    payload_kind: str
    fallback_reason: str | None
    degraded: bool

    def selection_document(
        self, *, artifact_kind: str, revision: int
    ) -> dict[str, Any]:
        record = self.selection.document()
        reason_codes = list(self.selection.reason_codes)
        if self.fallback_reason and self.fallback_reason not in reason_codes:
            reason_codes.append(self.fallback_reason)
        fallback_chain = list(self.selection.fallback_chain)
        if (
            self.fallback_reason
            and not fallback_chain
            and self.selection.selected_capability
        ):
            fallback_chain = [self.selection.selected_capability]
        return {
            **record,
            "uiVersion": INTELLIGENT_UI_VERSION,
            "rendererVersion": INTELLIGENT_UI_VERSION,
            "renderer": self.selection.renderer,
            "rendererMount": self.selection.renderer_mount,
            "mount": self.selection.renderer_mount,
            "fallbackChain": fallback_chain,
            "reasonCodes": reason_codes,
            "fallbackUsed": self.selection.fallback_used or bool(self.fallback_reason),
            "fallbackReason": self.fallback_reason,
            "degraded": self.degraded,
            "requestedIntent": self.requested_intent,
            "requestedMedium": self.requested_medium,
            "payloadKind": self.payload_kind,
            "artifactKind": artifact_kind,
            "artifactRevision": revision,
        }


@dataclass(frozen=True, slots=True)
class PresentationPayload:
    kind: str
    title: str
    document: dict[str, Any]
    raw: str
    renderer: str | None
    capability: str | None
    fallback_reason: str | None
    degraded: bool
    selection_document: dict[str, Any]
    ui_identity: dict[str, Any]
    plan: PresentationPlan


def is_presentation_request(arguments: Mapping[str, object]) -> bool:
    return any(key in arguments for key in INTELLIGENT_UI_KEYS)


def clean_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def resolve_payload_kind(arguments: Mapping[str, object]) -> str:
    present: list[str] = []
    if arguments.get("blocks") is not None:
        present.append("openui")
    if arguments.get("steps") is not None:
        present.append("steps")
    if arguments.get("svg") is not None:
        present.append("svg")
    if len(present) > 1:
        return "ambiguous"
    return present[0] if present else "text"


def _selection_module() -> Any:
    from app.services import learning_ui_selection as module

    return module


def _normalize_intent(
    raw_intent: object,
    raw_medium: object,
    payload_kind: str,
) -> tuple[str, str | None, bool, str | None]:
    selection = _selection_module()
    intent_text = clean_text(raw_intent)
    medium_text = clean_text(raw_medium)
    medium_kind = _MEDIUM_KINDS.get(medium_text.lower()) if medium_text else None
    if medium_text and medium_kind is None:
        return (
            selection.EXPRESSION_TEXT_FALLBACK,
            "selection:unknown_medium",
            True,
            None,
        )
    if payload_kind == "ambiguous":
        return (
            selection.EXPRESSION_TEXT_FALLBACK,
            "payload:ambiguous",
            True,
            medium_kind,
        )
    if medium_kind and payload_kind != "text" and medium_kind != payload_kind:
        return (
            selection.EXPRESSION_TEXT_FALLBACK,
            "selection:payload_mismatch",
            True,
            medium_kind,
        )
    aliases = {
        "openui": selection.EXPRESSION_PLAIN,
        "openui.steps": selection.EXPRESSION_STEPS,
        "explainer.steps": selection.EXPRESSION_STEPS,
        "explainer.static_svg": selection.EXPRESSION_STRUCTURE,
        "static_svg": selection.EXPRESSION_STRUCTURE,
        "text": selection.EXPRESSION_TEXT_FALLBACK,
        "markdown": selection.EXPRESSION_TEXT_FALLBACK,
        TEXT_FALLBACK_ID: selection.EXPRESSION_TEXT_FALLBACK,
    }
    medium_intents = {
        "openui": selection.EXPRESSION_PLAIN,
        "steps": selection.EXPRESSION_STEPS,
        "svg": selection.EXPRESSION_STRUCTURE,
        "text": selection.EXPRESSION_TEXT_FALLBACK,
    }
    if intent_text:
        if intent_text in selection.SELECTION_INTENTS:
            intent = intent_text
        elif intent_text in aliases:
            intent = aliases[intent_text]
        else:
            return (
                selection.EXPRESSION_TEXT_FALLBACK,
                "selection:invalid_intent",
                True,
                medium_kind,
            )
    elif medium_kind:
        intent = medium_intents[medium_kind]
    else:
        intent = medium_intents.get(payload_kind, selection.EXPRESSION_TEXT_FALLBACK)
        if payload_kind == "text":
            return intent, "selection:model_no_choice", False, None
    if payload_kind == "text" and intent not in (
        selection.EXPRESSION_PLAIN,
        selection.EXPRESSION_TEXT_FALLBACK,
    ):
        return intent, "payload:missing", True, medium_kind
    return intent, None, False, medium_kind


def _available_for(payload_kind: str) -> frozenset[str]:
    if payload_kind == "openui":
        return _OPENUI_CAPABILITIES | frozenset({TEXT_FALLBACK_ID})
    if payload_kind == "steps":
        return frozenset({"explainer.steps", TEXT_FALLBACK_ID})
    if payload_kind == "svg":
        return frozenset({"explainer.static_svg", "explainer.steps", TEXT_FALLBACK_ID})
    return frozenset({TEXT_FALLBACK_ID})


def _select_record(
    *,
    thread_id: str,
    db_path: Path | str,
    intent: str,
    available: frozenset[str],
    expected_revision: int | None,
    objective_version_id: str | None,
    activity_id: str | None,
    source_revision_id: str | None,
) -> learning_ui_selection.LearningUISelectionRecord:
    selection = _selection_module()
    return selection.select_learning_ui_for_thread(
        thread_id,
        intent,
        db_path=db_path,
        activity_id=activity_id,
        objective_version_id=objective_version_id,
        expected_revision=expected_revision,
        source_revision_id=source_revision_id,
        available=available,
    )


def select_presentation_for_thread(
    *,
    thread_id: str,
    db_path: Path | str,
    intent: object = None,
    recommended_medium: object = None,
    payload_kind: str | None = None,
    expected_revision: int | None = None,
    objective_version_id: str | None = None,
    activity_id: str | None = None,
    source_revision_id: str | None = None,
    forced_reason: str | None = None,
) -> PresentationPlan:
    from app.services.study_thread_common import StudyThreadError

    selection = _selection_module()
    resolved_payload = payload_kind or "text"
    requested_intent = clean_text(intent) or None
    requested_medium = clean_text(recommended_medium) or None
    normalized, reason, force_text, _medium = _normalize_intent(
        requested_intent, requested_medium, resolved_payload
    )
    if forced_reason:
        reason = forced_reason
        force_text = True
    available = (
        frozenset({TEXT_FALLBACK_ID})
        if force_text
        else _available_for(resolved_payload)
    )
    try:
        record = _select_record(
            thread_id=thread_id,
            db_path=db_path,
            intent=normalized,
            available=available,
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
    except selection.LearningUISelectionError as exc:
        if exc.code != selection.ERROR_INVALID_INTENT:
            raise PresentationRefused(exc.code, str(exc)) from exc
        normalized = selection.EXPRESSION_TEXT_FALLBACK
        reason = reason or "selection:invalid_intent"
        record = _select_record(
            thread_id=thread_id,
            db_path=db_path,
            intent=normalized,
            available=frozenset({TEXT_FALLBACK_ID}),
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
    except StudyThreadError as exc:
        raise PresentationRefused(exc.code, str(exc)) from exc
    if record.selected_capability is None or record.renderer is None:
        record = _select_record(
            thread_id=thread_id,
            db_path=db_path,
            intent=normalized,
            available=frozenset({TEXT_FALLBACK_ID}),
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
        reason = reason or "selection:text_fallback"
        force_text = True
    if record.selected_capability not in SUPPORTED_CAPABILITIES:
        record = _select_record(
            thread_id=thread_id,
            db_path=db_path,
            intent=normalized,
            available=frozenset({TEXT_FALLBACK_ID}),
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
        reason = reason or "capability:not_in_phase_1"
        force_text = True
    expected_renderer = _PAYLOAD_RENDERERS.get(resolved_payload)
    if (
        not force_text
        and expected_renderer is not None
        and record.renderer != expected_renderer
    ):
        record = _select_record(
            thread_id=thread_id,
            db_path=db_path,
            intent=normalized,
            available=frozenset({TEXT_FALLBACK_ID}),
            expected_revision=expected_revision,
            objective_version_id=objective_version_id,
            activity_id=activity_id,
            source_revision_id=source_revision_id,
        )
        reason = reason or "selection:renderer_payload_mismatch"
        force_text = True
    if record.renderer == "text" and resolved_payload != "text" and reason is None:
        reason = "selection:text_fallback"
    return PresentationPlan(
        selection=record,
        requested_intent=requested_intent,
        requested_medium=requested_medium,
        payload_kind=resolved_payload,
        fallback_reason=reason,
        degraded=reason is not None,
    )


def ui_identity(
    selection: learning_ui_selection.LearningUISelectionRecord,
    *,
    artifact_revision: int = 1,
) -> dict[str, Any]:
    return {
        "threadId": selection.projection.workspace_id,
        "objectiveVersionId": selection.objective.objective_version_id,
        "workspaceRevision": selection.projection.revision,
        "stamp": selection.projection.stamp,
        "sourceRevisionIds": list(selection.source_revision_ids),
        "artifactRevision": artifact_revision,
    }


def verify_artifact_binding(
    document: object,
    *,
    thread_id: str,
    objective_version_id: str | None = None,
    workspace_revision: int | None = None,
    artifact_revision: int | None = None,
) -> dict[str, Any]:
    identity = document.get("uiIdentity") if isinstance(document, Mapping) else None
    if not isinstance(identity, Mapping):
        raise IntelligentUIPresentationError(
            "ARTIFACT_BINDING_MISSING",
            "artifact has no thread/objective/revision binding",
        )
    checks = (
        ("threadId", thread_id),
        ("objectiveVersionId", objective_version_id),
        ("workspaceRevision", workspace_revision),
        ("artifactRevision", artifact_revision),
    )
    for key, expected in checks:
        if expected is not None and identity.get(key) != expected:
            raise IntelligentUIPresentationError(
                "ARTIFACT_BINDING_MISMATCH",
                f"artifact {key} does not match the requested binding",
            )
    return dict(identity)


def ready_presentation_payload(view: Mapping[str, object]) -> dict[str, object]:
    document = view.get("document")
    selection = document.get("uiSelection") if isinstance(document, Mapping) else None
    if not isinstance(selection, Mapping):
        return {}
    return {
        "presentation": {
            "renderer": selection.get("renderer"),
            "mount": selection.get("mount"),
            "capabilityId": selection.get("selectedCapability"),
            "fallbackReason": selection.get("fallbackReason"),
            "degraded": selection.get("degraded") is True,
        }
    }


__all__ = [
    "ARTIFACT_CREATE_ANY_OF",
    "DEFAULT_VISUALIZATION_GENRE",
    "DEFAULT_VISUALIZATION_RATIONALE",
    "INTELLIGENT_UI_KEYS",
    "INTELLIGENT_UI_VERSION",
    "MAX_STEP_LABEL_LENGTH",
    "MAX_STEPS",
    "MAX_STEP_TEXT_LENGTH",
    "MAX_SUMMARY_LENGTH",
    "MAX_TEXT_ALTERNATIVE_LENGTH",
    "MAX_VISUALIZATION_TEXT_LENGTH",
    "STEP_KEYS",
    "VISUALIZATION_KEYS",
    "IntelligentUIPresentationError",
    "PRESENTATION_ARGUMENT_PROPERTIES",
    "PayloadRejected",
    "PresentationPayload",
    "PresentationPlan",
    "PresentationRefused",
    "SUPPORTED_CAPABILITIES",
    "is_presentation_request",
    "ready_presentation_payload",
    "select_presentation_for_thread",
    "clean_text",
    "resolve_payload_kind",
    "ui_identity",
    "verify_artifact_binding",
]
