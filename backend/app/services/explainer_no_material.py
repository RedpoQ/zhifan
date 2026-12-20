"""No-material explanation anchor guard (#1017/#1026).

The no-material prompt forbids ``[原文 p.N]`` anchors; this deterministic guard
keeps a disobedient model from putting a fabricated page reference next to the
"not from your material" notice. It owns the regex and the SVG degradation
policy so the explainer service stays below its file-size ceiling.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.services import explainer_svg_visualization
from app.services.explainer_demo_contract import DEMO_SHAPE_STEPS

logger = logging.getLogger(__name__)
_MATERIAL_ANCHOR_RE = re.compile(r"\s*\[原文\s*p\.\d+\]")


def strip_material_anchors(data: dict[str, Any]) -> dict[str, Any]:
    title = data.get("title")
    if isinstance(title, str):
        stripped_title = _MATERIAL_ANCHOR_RE.sub("", title).strip()
        data["title"] = stripped_title or "讲解"
    summary = data.get("summaryMarkdown")
    if isinstance(summary, str):
        data["summaryMarkdown"] = _MATERIAL_ANCHOR_RE.sub("", summary).strip()
    steps = data.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                step["page"] = None
    generic = data.get("generic")
    if isinstance(generic, dict):
        data["generic"] = json.loads(
            _MATERIAL_ANCHOR_RE.sub("", json.dumps(generic, ensure_ascii=False))
        )
    svg = data.get("svg")
    if isinstance(svg, str):
        try:
            data["svg"] = explainer_svg_visualization.strip_material_anchors(
                svg, _MATERIAL_ANCHOR_RE
            )
        except ValueError:
            logger.warning(
                "no-material explainer SVG contained material anchors; degrading to text"
            )
            data.pop("svg", None)
            data.pop("visualization", None)
            data["steps"] = []
            data["demo"] = None
            data["demoShape"] = DEMO_SHAPE_STEPS
            data["demoFallbackReason"] = "svg:rejected"
    return data


__all__ = ["strip_material_anchors"]
