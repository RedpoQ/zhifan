"""Read-side projection and degradation facts for an explainer artifact.

Kept out of ``interactive_explainer_service`` so that module stays inside its
file-size budget (G11). Everything here is a pure function of a stored view:
which script bytes the trusted gate accepts, which fields the HTTP DTO fills,
and whether a stored or candidate row is a usable interactive explanation or
a degraded fallback. No function here writes a row, calls a model or imports the
service.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_contract import DEMO_SHAPE_STEPS, read_demo_fields
from app.services.explainer_demo_script import (
    EXECUTABLE_SCRIPT,
    EXECUTABLE_SCRIPT_SHA256,
)
from app.services.explainer_document import (
    COMPLEXITIES,
    COMPLEXITY_INTERACTIVE,
    COMPLEXITY_STATIC,
    MATERIAL_SCOPE_MATERIAL,
    MATERIAL_SCOPES,
    ExplainerHTMLParser,
    validate_interactive_html,
)
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT_SHA256

PROVENANCE_MODEL = "model"
PROVENANCE_FALLBACK = "deterministic_fallback"

#: Scripts written by earlier releases from the same trusted template. A cached
#: row whose script digest matches one of these can be *projected* to the current
#: script at the HTTP DTO boundary (read-only, the stored row is untouched).
TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256 = frozenset(
    {
        # 0f4a22e4: canonical-only ``zhifan:explainer-snapshot`` script.
        "c0de6c81e7944498621bdc8c0fe258c289dff05e5308100b62991742f0da949a",
        # Pre-#435 steps-only paging script (no mechanism branch, no shape key).
        # Its data nodes carry steps and no ``shape``, which the current script
        # still renders as the paging panel.
        "3e224cdb40877dea36e201d4721f5d01e3099f41b78457362aae51e88b01037f",
    }
)


def material_scope_of(document: Mapping[str, Any] | None) -> str:
    """The one place that decides whether an explainer used the user's material.

    A row written before this marker existed has no ``materialScope``; every such
    row was produced from a bound learning unit, so the default is ``material``.
    """
    scope = document.get("materialScope") if isinstance(document, Mapping) else None
    return scope if scope in MATERIAL_SCOPES else MATERIAL_SCOPE_MATERIAL


def is_usable_interactive(view: Mapping[str, Any]) -> bool:
    """A cached interactive explanation whose trusted HTML still renders."""
    document = view.get("document") if isinstance(view, Mapping) else None
    if not isinstance(document, Mapping):
        return False
    if document.get("complexity") != COMPLEXITY_INTERACTIVE:
        return False
    if read_demo_fields(document)["fallbackReason"] is not None:
        return False
    html = document.get("html")
    return isinstance(html, str) and bool(html.strip())


def is_degraded_interactive_candidate(
    complexity: str, demo_shape: str, demo_fallback_reason: str | None
) -> bool:
    """A model answer that asked for an interactive form but could not render it."""
    return (
        complexity == COMPLEXITY_INTERACTIVE
        and demo_shape == DEMO_SHAPE_STEPS
        and bool(demo_fallback_reason)
    )


def _step_texts(steps: Any) -> list[str]:
    """Readable text for an OpenUI ``steps`` block (strings or step objects)."""
    if not isinstance(steps, list):
        return []
    texts: list[str] = []
    for item in steps:
        if isinstance(item, str):
            text = item
        elif isinstance(item, Mapping):
            candidate = item.get("text")
            if not isinstance(candidate, str) or not candidate.strip():
                candidate = item.get("label")
            text = candidate if isinstance(candidate, str) else ""
        else:
            text = ""
        if text.strip():
            texts.append(text)
    return texts


def wire_fallback_blocks(blocks: Any) -> list[dict[str, Any]]:
    """Additive ``kind``/``text`` for the current consumer while keeping the
    stored OpenUI v2 blocks and their normalized step texts intact."""
    if not isinstance(blocks, list):
        return []
    wire_blocks: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, Mapping):
            continue
        props = block.get("props") if isinstance(block.get("props"), Mapping) else {}
        kind = block.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            component = block.get("component")
            kind = component if isinstance(component, str) and component else "markdown"
        raw_steps = props.get("steps")
        if not isinstance(raw_steps, list):
            raw_steps = block.get("steps")
        step_texts = _step_texts(raw_steps) if kind == "steps" else []
        text = block.get("text")
        if not isinstance(text, str) or not text:
            props_text = props.get("text")
            text = props_text if isinstance(props_text, str) else ""
        if not text and step_texts:
            text = "\n".join(step_texts)
        wire_block = dict(block)
        wire_block["kind"] = kind
        wire_block["text"] = text
        if kind == "steps" and step_texts:
            wire_block["steps"] = step_texts
        wire_blocks.append(wire_block)
    return wire_blocks


def project_known_script(html: str) -> str:
    """Project a cached iframe with a known legacy script to the current script,
    never rewriting the row; anything else degrades to ``""``."""
    if not html.strip():
        return ""
    parser = ExplainerHTMLParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # pragma: no cover - parser is tolerant by design
        return ""
    if parser.errors or len(parser.executable_scripts) != 1:
        return ""
    script = parser.executable_scripts[0]
    digest = hashlib.sha256(script.encode("utf-8")).hexdigest()
    if digest == GENERIC_EXECUTABLE_SCRIPT_SHA256:
        return html
    if digest == EXECUTABLE_SCRIPT_SHA256:
        return html
    if digest not in TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256:
        return ""
    candidate = html.replace(script, EXECUTABLE_SCRIPT, 1)
    try:
        validate_interactive_html(candidate)
    except ValueError:
        return ""
    return candidate


def wire_document(view: Mapping[str, Any]) -> dict[str, Any]:
    """The explainer document DTO: fills absent fields, adds readable block
    fields, projects a known legacy script, and never writes the row."""
    stored = view.get("document")
    document = dict(stored) if isinstance(stored, Mapping) else {}
    complexity = document.get("complexity")
    if complexity not in COMPLEXITIES:
        complexity = COMPLEXITY_STATIC
    provenance = document.get("provenance")
    if not isinstance(provenance, str) or not provenance:
        provenance = PROVENANCE_MODEL
    title = document.get("title")
    if not isinstance(title, str) or not title.strip():
        artifact_title = view.get("title")
        title = artifact_title if isinstance(artifact_title, str) else ""
    kind = document.get("kind")
    if not isinstance(kind, str) or not kind:
        kind = "interactive_html"
    summary_markdown = document.get("summaryMarkdown")
    if not isinstance(summary_markdown, str):
        summary_markdown = ""
    html = document.get("html")
    stored_html = html if isinstance(html, str) else ""
    html = project_known_script(stored_html)
    demo_fields = read_demo_fields(document)
    demo_shape = demo_fields["shape"] or DEMO_SHAPE_STEPS
    demo_family = demo_fields["family"]
    demo_fallback_reason = demo_fields["fallbackReason"]
    if complexity == COMPLEXITY_INTERACTIVE and not html.strip():
        # The stored interactive HTML was refused by the trusted-script gate (or
        # was already empty): never serve a DTO that still claims an operable demo.
        complexity = COMPLEXITY_STATIC
        demo_shape = DEMO_SHAPE_STEPS
        demo_family = None
        if stored_html.strip() and demo_fallback_reason is None:
            demo_fallback_reason = "html:untrusted"
    document.update(
        {
            "title": title, "kind": kind,
            "complexity": complexity, "materialScope": material_scope_of(document),
            "summaryMarkdown": summary_markdown,
            "html": html,
            "fallbackBlocks": wire_fallback_blocks(document.get("fallbackBlocks")),
            "provenance": provenance, "demoShape": demo_shape,
            "demoFamily": demo_family,
            "demoFallbackReason": demo_fallback_reason,
        }
    )
    return document


__all__ = [
    "PROVENANCE_FALLBACK",
    "PROVENANCE_MODEL",
    "TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256",
    "is_degraded_interactive_candidate",
    "is_usable_interactive",
    "material_scope_of",
    "project_known_script",
    "wire_document",
    "wire_fallback_blocks",
]
