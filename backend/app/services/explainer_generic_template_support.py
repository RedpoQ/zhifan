"""Shared escaping, shell filling and payload validation for generic templates."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    TRUSTED_STYLE_SHA256,
    trusted_style,
)
from app.services.explainer_generic_contract import (
    GENERIC_RUNTIME_MARKER,
    GENERIC_RUNTIME_VERSION,
    validate_generic_data,
)
from app.services.explainer_generic_formula import format_formula_number
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT

GENERIC_TRUSTED_STYLE_SHA256 = TRUSTED_STYLE_SHA256

INK = "#18181b"
MUTED = "#71717a"
ACCENT = "#1d4ed8"
BORDER = "#e4e2dd"
AXIS = "#94a3b8"
PAPER = "#ffffff"


def generic_trusted_style() -> str:
    return trusted_style()


def text_attr(value: Any) -> str:
    return html.escape(str(value), quote=True)


def js_literal(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def compact_number(value: Any) -> str:
    return f"{float(value):.12g}"


def fill_shell(
    shell: str, *, replacements: Mapping[str, str], data: Mapping[str, Any]
) -> str:
    values = dict(replacements)
    values.update(
        {
            "__CSP__": CONTENT_SECURITY_POLICY,
            "__STYLE__": generic_trusted_style(),
            "__EXECUTABLE_SCRIPT__": GENERIC_EXECUTABLE_SCRIPT,
            "__DATA__": js_literal(data),
        }
    )
    return re.sub(
        r"__[A-Z_]+__", lambda match: values[match.group(0)], shell
    )


def data_payload(
    *,
    kind: str,
    title: str,
    summary: str,
    snapshot_template: str,
    scene: Mapping[str, Any],
) -> dict[str, Any]:
    data = {
        "runtime": GENERIC_RUNTIME_MARKER,
        "runtimeVersion": GENERIC_RUNTIME_VERSION,
        "kind": kind,
        "title": title,
        "summary": summary,
        "snapshotTemplate": snapshot_template,
        "scene": dict(scene),
    }
    validate_generic_data(data)
    return data


def variable_sliders(scene: Mapping[str, Any]) -> str:
    rows: list[str] = []
    for variable in scene["variables"]:
        variable_id = text_attr(variable["id"])
        label = text_attr(variable["label"])
        unit = variable.get("unit")
        unit_suffix = f" {text_attr(unit)}" if unit else ""
        min_text = format_formula_number(variable["min"])
        max_text = format_formula_number(variable["max"])
        default_text = format_formula_number(variable["value"])
        rows.append(
            '<div class="controls">'
            f'<span class="step-label">{label}</span>'
            f'<input type="range" id="var-{variable_id}" '
            f'min="{compact_number(variable["min"])}" '
            f'max="{compact_number(variable["max"])}" '
            f'step="{compact_number(variable["step"])}" '
            f'value="{compact_number(variable["value"])}" '
            f'aria-label="参数 {label}">'
            f'<span class="step-label" id="var-value-{variable_id}">'
            f'{default_text}{unit_suffix}</span>'
            f'<span class="range-hint" id="var-range-{variable_id}">'
            f'范围 [{min_text} .. {max_text}]{unit_suffix} · '
            f'默认 {default_text}{unit_suffix}</span>'
            "</div>"
        )
    return "\n".join(rows)
