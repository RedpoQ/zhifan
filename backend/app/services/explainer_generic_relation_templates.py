"""Trusted relation shell and plot geometry for the generic explainer (#132, #886).

A relation declares one primary y=f(x) curve plus optional labelled series and
keypoints; intersections are computed by
:mod:`app.services.explainer_generic_formula`, never supplied by the model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_templates import SNAPSHOT_TEMPLATE
from app.services.explainer_generic_contract import (
    GENERIC_KIND_RELATION,
    parse_generic_scene,
)
from app.services.explainer_generic_formula import (
    RELATION_HEIGHT,
    RELATION_PAD,
    RELATION_WIDTH,
    FormulaError,
    format_coordinate,
    format_formula_number,
    parse_formula,
    relation_axis_ticks,
    relation_curve_path,
    relation_intersections,
)
from app.services.explainer_generic_template_support import (
    AXIS as _AXIS,
    BORDER as _BORDER,
    INK as _INK,
    MUTED as _MUTED,
    PAPER as _PAPER,
    data_payload,
    fill_shell,
    text_attr,
    variable_sliders,
)

_RELATION_CURVE_COLORS = ("#1d4ed8", "#b45309", "#15803d", "#7c3aed")
_KEYPOINT_COLOR = "#dc2626"
_KEYPOINT_MARKERS = 4


RELATION_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<svg class="flow" viewBox="0 0 __WIDTH__ __HEIGHT__" width="__WIDTH__"
height="__HEIGHT__" role="img" aria-label="变量关系与函数图像">
__SVG__
</svg>
__SLIDERS__
<div class="panel" aria-live="polite">
<h2>读数</h2>
<ul class="states">
__READOUTS__
</ul>
</div>
<div class="actions">
<button type="button" id="reset-vars">恢复默认</button>
<button type="button" id="snapshot">记录当前参数到笔记</button>
</div>
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""

def _relation_initial_values(scene: Mapping[str, Any]) -> dict[str, float]:
    return {entry["id"]: float(entry["value"]) for entry in scene["variables"]}


def _relation_readout_text(
    readout: Mapping[str, Any],
    variable_ids: set[str],
    values: Mapping[str, float],
) -> str:
    try:
        formula = parse_formula(readout["expression"], variable_ids)
        return format_formula_number(formula.evaluate(values))
    except FormulaError:
        return "—"


def _relation_curves(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    plot = scene["plot"]
    primary_id = plot.get("id", "main")
    curves = [
        {
            "id": primary_id,
            "label": plot.get("label", "主曲线"),
            "expression": plot["expression"],
            "color": _RELATION_CURVE_COLORS[0],
        }
    ]
    for index, series in enumerate(scene.get("series", []), start=1):
        curves.append(
            {
                "id": series["id"],
                "label": series["label"],
                "expression": series["expression"],
                "color": _RELATION_CURVE_COLORS[index % len(_RELATION_CURVE_COLORS)],
            }
        )
    return curves


def _relation_curve_expressions(scene: Mapping[str, Any]) -> dict[str, str]:
    return {entry["id"]: entry["expression"] for entry in _relation_curves(scene)}


def _relation_keypoint_points(
    keypoint: Mapping[str, Any],
    expressions: Mapping[str, str],
    x_variable: str,
    values: Mapping[str, float],
    domain: Mapping[str, float],
) -> list[tuple[float, float]]:
    left, right = keypoint["curves"]
    expression_left = expressions.get(left)
    expression_right = expressions.get(right)
    if expression_left is None or expression_right is None:
        return []
    return relation_intersections(
        expression_left, expression_right, x_variable, values, domain
    )


def _relation_keypoint_text(points: list[tuple[float, float]]) -> str:
    if not points:
        return "无交点"
    return "；".join(
        f"x = {format_formula_number(x)}, y = {format_formula_number(y)}"
        for x, y in points
    )


def _relation_svg(scene: Mapping[str, Any], values: Mapping[str, float]) -> str:
    domain = scene["domain"]
    plot = scene["plot"]
    curves = _relation_curves(scene)
    plot_width = RELATION_WIDTH - RELATION_PAD * 2
    plot_height = RELATION_HEIGHT - RELATION_PAD * 2
    x_min, x_max = domain["xMin"], domain["xMax"]
    y_min, y_max = domain["yMin"], domain["yMax"]
    bottom = RELATION_PAD + plot_height
    right = RELATION_PAD + plot_width

    def pixel_x(value: float) -> float:
        return RELATION_PAD + (value - x_min) / (x_max - x_min) * plot_width

    def pixel_y(value: float) -> float:
        return RELATION_PAD + (y_max - value) / (y_max - y_min) * plot_height

    parts = [
        f'<rect x="{RELATION_PAD}" y="{RELATION_PAD}" width="{plot_width}" '
        f'height="{plot_height}" rx="8" fill="{_PAPER}" '
        f'stroke="{_BORDER}"></rect>'
    ]
    for tick in relation_axis_ticks(x_min, x_max):
        x = format_coordinate(pixel_x(tick))
        zero = abs(tick) < 1e-9
        stroke = _AXIS if zero else _BORDER
        width = "1.5" if zero else "1"
        dash = "" if zero else ' stroke-dasharray="3 3"'
        parts.append(
            f'<line x1="{x}" y1="{RELATION_PAD}" x2="{x}" y2="{bottom}" '
            f'stroke="{stroke}" stroke-width="{width}"{dash}></line>'
            f'<text x="{x}" y="{bottom + 16}" font-size="11" fill="{_MUTED}" '
            f'text-anchor="middle">{format_formula_number(tick)}</text>'
        )
    for tick in relation_axis_ticks(y_min, y_max):
        y = format_coordinate(pixel_y(tick))
        zero = abs(tick) < 1e-9
        stroke = _AXIS if zero else _BORDER
        width = "1.5" if zero else "1"
        dash = "" if zero else ' stroke-dasharray="3 3"'
        parts.append(
            f'<line x1="{RELATION_PAD}" y1="{y}" x2="{right}" y2="{y}" '
            f'stroke="{stroke}" stroke-width="{width}"{dash}></line>'
            f'<text x="{RELATION_PAD - 8}" y="{format_coordinate(pixel_y(tick) + 4)}" '
            f'font-size="11" fill="{_MUTED}" text-anchor="end">'
            f'{format_formula_number(tick)}</text>'
        )
    for index, curve in enumerate(curves):
        curve_id = "relation-curve" if index == 0 else f"relation-curve-{curve['id']}"
        path = relation_curve_path(
            curve["expression"], plot["xVariable"], values, domain
        )
        stroke_width = 2 if index == 0 else 1.5
        parts.append(
            f'<path id="{text_attr(curve_id)}" d="{text_attr(path)}" fill="none" '
            f'stroke="{curve["color"]}" stroke-width="{stroke_width}"></path>'
        )
    if len(curves) > 1:
        entries = [
            (
                curve["color"],
                curve["label"],
                18 + len(curve["label"]) * 12 + 16,
            )
            for curve in curves
        ]
        available_width = right - (RELATION_PAD + 80)
        rows: list[list[tuple[str, str, int]]] = []
        current_row: list[tuple[str, str, int]] = []
        current_width = 0
        for entry in entries:
            if current_row and current_width + entry[2] > available_width:
                rows.append(current_row)
                current_row = []
                current_width = 0
            current_row.append(entry)
            current_width += entry[2]
        if current_row:
            rows.append(current_row)
        baseline = 28 - 14 * (len(rows) - 1)
        parts.append('<g id="relation-legend">')
        for row in rows:
            row_width = sum(entry[2] for entry in row)
            legend_x = max(RELATION_PAD + 80, right - row_width)
            for color, label, width in row:
                parts.append(
                    f'<line x1="{legend_x}" y1="{baseline - 4}" '
                    f'x2="{legend_x + 14}" y2="{baseline - 4}" '
                    f'stroke="{color}" stroke-width="2"></line>'
                    f'<text x="{legend_x + 18}" y="{baseline}" font-size="11" '
                    f'fill="{_INK}">{text_attr(label)}</text>'
                )
                legend_x += width
            baseline += 14
        parts.append("</g>")
    expressions = _relation_curve_expressions(scene)
    for keypoint in scene.get("keypoints", []):
        keypoint_id = text_attr(keypoint["id"])
        points = _relation_keypoint_points(
            keypoint,
            expressions,
            plot["xVariable"],
            values,
            domain,
        )
        for marker_index in range(_KEYPOINT_MARKERS):
            visible = marker_index < len(points)
            if visible:
                point_x, point_y = points[marker_index]
                px = pixel_x(point_x)
                py = pixel_y(point_y)
            else:
                px = 0.0
                py = 0.0
            points_attr = (
                f"{format_coordinate(px)},{format_coordinate(py - 5)} "
                f"{format_coordinate(px + 5)},{format_coordinate(py)} "
                f"{format_coordinate(px)},{format_coordinate(py + 5)} "
                f"{format_coordinate(px - 5)},{format_coordinate(py)}"
            )
            parts.append(
                f'<g id="relation-keypoint-{keypoint_id}-{marker_index}" '
                f'visibility="{"visible" if visible else "hidden"}">'
                f'<polygon id="relation-keypoint-dot-{keypoint_id}-{marker_index}" '
                f'points="{points_attr}" fill="{_KEYPOINT_COLOR}"></polygon>'
                f'<text id="relation-keypoint-text-{keypoint_id}-{marker_index}" '
                f'x="{format_coordinate(px + 8)}" '
                f'y="{format_coordinate(py - 6)}" font-size="10" '
                f'font-weight="600" fill="{_KEYPOINT_COLOR}">'
                f'{text_attr(keypoint["label"])}</text></g>'
            )
    x_label = text_attr(plot.get("xLabel") or plot["xVariable"])
    y_label = text_attr(plot.get("yLabel") or "y")
    parts.append(
        f'<text x="{RELATION_PAD}" y="{RELATION_PAD - 12}" font-size="12" '
        f'font-weight="600" fill="{_INK}">{y_label}</text>'
        f'<text x="{right}" y="{bottom + 34}" font-size="12" '
        f'font-weight="600" fill="{_INK}" text-anchor="end">{x_label}</text>'
    )
    return "\n".join(parts)


def _relation_keypoint_rows(
    scene: Mapping[str, Any], values: Mapping[str, float]
) -> list[str]:
    expressions = _relation_curve_expressions(scene)
    rows: list[str] = []
    for keypoint in scene.get("keypoints", []):
        points = _relation_keypoint_points(
            keypoint,
            expressions,
            scene["plot"]["xVariable"],
            values,
            scene["domain"],
        )
        rows.append(
            f'<li><strong>{text_attr(keypoint["label"])}</strong>'
            f'<span id="relation-keypoint-value-{text_attr(keypoint["id"])}">'
            f'{_relation_keypoint_text(points)}</span></li>'
        )
    return rows


def _relation_readouts(
    scene: Mapping[str, Any], values: Mapping[str, float]
) -> str:
    variable_ids = set(values)
    rows: list[str] = []
    for readout in scene["readouts"]:
        initial = _relation_readout_text(readout, variable_ids, values)
        unit = readout.get("unit")
        unit_suffix = f" {text_attr(unit)}" if unit and initial != "—" else ""
        rows.append(
            f'<li><strong>{text_attr(readout["label"])}</strong>'
            f'<span id="readout-{text_attr(readout["id"])}">'
            f'{initial}{unit_suffix}</span></li>'
        )
    rows.extend(_relation_keypoint_rows(scene, values))
    return "\n".join(rows)


def render_relation_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    validated = parse_generic_scene(GENERIC_KIND_RELATION, scene)
    data = data_payload(
        kind=GENERIC_KIND_RELATION,
        title=title,
        summary=summary,
        snapshot_template=snapshot_template,
        scene=validated,
    )
    values = _relation_initial_values(validated)
    replacements = {
        "__WIDTH__": str(RELATION_WIDTH),
        "__HEIGHT__": str(RELATION_HEIGHT),
        "__SVG__": _relation_svg(validated, values),
        "__SLIDERS__": variable_sliders(validated),
        "__READOUTS__": _relation_readouts(validated, values),
    }
    return fill_shell(RELATION_SHELL, replacements=replacements, data=data)


