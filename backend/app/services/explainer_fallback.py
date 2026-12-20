"""Text-alternative contract, fallback block projection and completeness gate (#1066).

The model supplies a short plain-text alternative with every new explanation so
a degraded or non-rendered visual still carries its key concepts. Legacy
responses without the field stay readable; their completeness is reported as
unknown/missing instead of turning them into invalid responses.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from app.services.explainer_demo_contract import DEMO_HTML_SHAPES

logger = logging.getLogger(__name__)

MAX_TEXT_ALTERNATIVE_LENGTH = 400
FALLBACK_COMPLETENESS_THRESHOLD = 0.9
_CONCEPT_SPLIT_RE = re.compile(r"[，。；、：:,.!?！？;；\n\r]+")


def parse_text_alternative(value: Any) -> str | None:
    """Accept the model's plain-text alternative; absent or blank means missing."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("textAlternative 必须是字符串。")
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > MAX_TEXT_ALTERNATIVE_LENGTH:
        raise ValueError(
            f"textAlternative 超过 {MAX_TEXT_ALTERNATIVE_LENGTH} 字符。"
        )
    return stripped


def has_visual_payload(answer: Mapping[str, Any]) -> bool:
    return bool(
        answer.get("svg")
        or answer.get("generic") is not None
        or answer.get("demo") is not None
    )


def is_degraded_answer(answer: Mapping[str, Any]) -> bool:
    return not has_visual_payload(answer)


def _answer_fallback_text(answer: Mapping[str, Any]) -> str:
    summary = answer.get("summaryMarkdown")
    parts = [summary if isinstance(summary, str) else ""]
    steps = answer.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, Mapping) and isinstance(step.get("text"), str):
                parts.append(step["text"])
    demo = answer.get("demo")
    if isinstance(demo, Mapping) and isinstance(demo.get("messages"), list):
        for message in demo["messages"]:
            if isinstance(message, Mapping):
                for key in ("label", "note"):
                    if isinstance(message.get(key), str):
                        parts.append(message[key])
    generic = answer.get("generic")
    if isinstance(generic, Mapping):
        from app.services.explainer_generic_templates import generic_fallback_points
        parts.extend(generic_fallback_points(generic))
    return "\n".join(part for part in parts if part)


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def extract_concepts(text: str) -> list[str]:
    """Split a text alternative into ordered, deduplicated concept fragments."""
    normalized = unicodedata.normalize("NFKC", text)
    fragments = [part.strip() for part in _CONCEPT_SPLIT_RE.split(normalized)]
    concepts: list[str] = []
    for fragment in fragments:
        if fragment and fragment not in concepts:
            concepts.append(fragment)
    return concepts


def assess_fallback_completeness(
    fallback_text: str,
    *,
    text_alternative: str | None = None,
    required_concepts: Sequence[str] | None = None,
    threshold: float = FALLBACK_COMPLETENESS_THRESHOLD,
) -> dict[str, Any]:
    """Score concept recall against the >=0.9 gate with missing-concept diagnostics."""
    if required_concepts is None:
        if text_alternative is None:
            return {
                "complete": False,
                "recall": 0.0,
                "threshold": threshold,
                "requiredConcepts": [],
                "matchedConcepts": [],
                "missingConcepts": [],
                "diagnostic": "text_alternative:missing",
            }
        stripped = text_alternative.strip()
        if not stripped:
            return {
                "complete": False,
                "recall": 0.0,
                "threshold": threshold,
                "requiredConcepts": [],
                "matchedConcepts": [],
                "missingConcepts": [],
                "diagnostic": "text_alternative:empty",
            }
        concepts = extract_concepts(stripped)
    else:
        concepts = []
        for raw in required_concepts:
            concept = str(raw).strip()
            if concept and concept not in concepts:
                concepts.append(concept)
    if not concepts:
        return {
            "complete": False,
            "recall": 0.0,
            "threshold": threshold,
            "requiredConcepts": [],
            "matchedConcepts": [],
            "missingConcepts": [],
            "diagnostic": "concepts:missing",
        }
    haystack = _normalized(fallback_text)
    matched = [concept for concept in concepts if _normalized(concept) in haystack]
    missing = [concept for concept in concepts if concept not in matched]
    recall = round(len(matched) / len(concepts), 4)
    complete = recall >= threshold
    return {
        "complete": complete,
        "recall": recall,
        "threshold": threshold,
        "requiredConcepts": concepts,
        "matchedConcepts": matched,
        "missingConcepts": missing,
        "diagnostic": "complete" if complete else "fallback:incomplete",
    }


def build_fallback_blocks(
    summary_markdown: str,
    points: list[str],
    *,
    text_alternative: str | None = None,
) -> list[dict[str, Any]]:
    """OpenUI v2 static blocks: safe to consume even without the iframe."""
    blocks: list[dict[str, Any]] = [
        {
            "id": "el_summary",
            "component": "markdown",
            "props": {"text": summary_markdown},
        },
    ]
    if text_alternative:
        blocks.append(
            {
                "id": "el_text_alternative",
                "component": "markdown",
                "props": {"text": text_alternative},
            }
        )
    if points:
        blocks.append(
            {
                "id": "el_steps",
                "component": "steps",
                "props": {"title": "要点", "steps": points[:12]},
            }
        )
    return blocks


def apply_fallback_fields(
    answer: dict[str, Any],
    *,
    text_alternative: str | None,
    visualization: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Attach text-alternative completeness diagnostics to a parsed answer."""
    answer["textAlternative"] = text_alternative
    steps = answer.get("steps")
    points = [
        step.get("text", "")
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, Mapping) and isinstance(step.get("text"), str)
    ]
    summary = answer.get("summaryMarkdown")
    summary_text = summary if isinstance(summary, str) else ""
    needed = bool(isinstance(visualization, Mapping) and visualization.get("needed"))
    has_visual = bool(
        has_visual_payload(answer)
        or answer.get("demoFallbackReason")
        or answer.get("demoShape") in DEMO_HTML_SHAPES
    )
    if not needed and not has_visual:
        complete = bool(summary_text.strip() and (points or text_alternative))
        report = {
            "complete": complete,
            "recall": 1.0 if complete else 0.0,
            "threshold": FALLBACK_COMPLETENESS_THRESHOLD,
            "requiredConcepts": [],
            "matchedConcepts": [],
            "missingConcepts": [],
            "diagnostic": "complete" if complete else "fallback:text_missing",
        }
    else:
        report = assess_fallback_completeness(
            _answer_fallback_text(answer), text_alternative=text_alternative
        )
    answer["fallbackComplete"] = report["complete"]
    answer["fallbackRecall"] = report["recall"]
    answer["fallbackMissingConcepts"] = report["missingConcepts"]
    answer["fallbackDiagnostic"] = report["diagnostic"]
    if report["diagnostic"] == "fallback:incomplete":
        logger.warning(
            "explainer fallback incomplete (recall=%s missing=%s)",
            report["recall"],
            report["missingConcepts"],
        )
    return answer


__all__ = [
    "FALLBACK_COMPLETENESS_THRESHOLD",
    "MAX_TEXT_ALTERNATIVE_LENGTH",
    "apply_fallback_fields",
    "assess_fallback_completeness",
    "build_fallback_blocks",
    "extract_concepts",
    "has_visual_payload",
    "is_degraded_answer",
    "parse_text_alternative",
]
