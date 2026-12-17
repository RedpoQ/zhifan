"""Trusted vector shell and 2D geometry for the generic explainer (#886).

A vector scene declares two component variables and a domain containing the
origin; magnitude and atan2 angle readouts are computed by both runtimes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_templates import SNAPSHOT_TEMPLATE
from app.services.explainer_generic_contract import (
    GENERIC_KIND_VECTOR,
    parse_generic_scene,
)
from app.services.explainer_generic_formula import (
    RELATION_HEIGHT,
    RELATION_PAD,
    RELATION_WIDTH,
    format_coordinate,
    format_formula_number,
    relation_axis_ticks,
    vector_readings,
)
from app.services.explainer_generic_template_support import (
    ACCENT as _ACCENT,
    AXIS as _AXIS,
    BORDER as _BORDER,
    INK as _INK,
    MUTED as _MUTED,
    PAPER as _PAPER,
    data_payload,
    fill_shell,
    variable_sliders,
)

_VECTOR_COMPONENT_X_COLOR = "#b45309"
_VECTOR_COMPONENT_Y_COLOR = "#15803d"
_VECTOR_ARROW_LENGTH = 10.0
_VECTOR_ARROW_HALF_WIDTH = 5.0


VECTOR_SHELL = """<!DOCTYPE html>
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
height="__HEIGHT__" role="img" aria-label="平面向量与二维坐标">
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

def _vector_readout_text(
    x_value: float, y_value: float, angle_unit: str
) -> tuple[str, str]:
    magnitude, angle = vector_readings(x_value, y_value, angle_unit)
    suffix = "°" if angle_unit == "deg" else " rad"
    return format_formula_number(magnitude), f"{format_formula_number(angle)}{suffix}"


def _vector_arrow_points(
    origin_x: float, origin_y: float, tip_x: float, tip_y: float
) -> str:
    delta_x = tip_x - origin_x
    delta_y = tip_y - origin_y
    length = (delta_x * delta_x + delta_y * delta_y) ** 0.5
    if length <= 1e-9:
        unit_x, unit_y = 1.0, 0.0
    else:
        unit_x, unit_y = delta_x / length, delta_y / length
    perp_x, perp_y = -unit_y, unit_x
    base_x = tip_x - unit_x * _VECTOR_ARROW_LENGTH
    base_y = tip_y - unit_y * _VECTOR_ARROW_LENGTH
    left_x = base_x + perp_x * _VECTOR_ARROW_HALF_WIDTH
    left_y = base_y + perp_y * _VECTOR_ARROW_HALF_WIDTH
    right_x = base_x - perp_x * _VECTOR_ARROW_HALF_WIDTH
    right_y = base_y - perp_y * _VECTOR_ARROW_HALF_WIDTH
    return (
        f"{format_coordinate(tip_x)},{format_coordinate(tip_y)} "
        f"{format_coordinate(left_x)},{format_coordinate(left_y)} "
        f"{format_coordinate(right_x)},{format_coordinate(right_y)}"
    )


def _vector_svg(
    scene: Mapping[str, Any], x_value: float, y_value: float
) -> str:
    domain = scene["domain"]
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
    origin_x = pixel_x(0.0)
    origin_y = pixel_y(0.0)
    tip_x = pixel_x(x_value)
    tip_y = pixel_y(y_value)
    parts.append(
        f'<line id="vector-comp-x" x1="{format_coordinate(origin_x)}" '
        f'y1="{format_coordinate(origin_y)}" x2="{format_coordinate(tip_x)}" '
        f'y2="{format_coordinate(origin_y)}" stroke="{_VECTOR_COMPONENT_X_COLOR}" '
        f'stroke-width="1.5" stroke-dasharray="4 4"></line>'
        f'<line id="vector-comp-y" x1="{format_coordinate(tip_x)}" '
        f'y1="{format_coordinate(origin_y)}" x2="{format_coordinate(tip_x)}" '
        f'y2="{format_coordinate(tip_y)}" stroke="{_VECTOR_COMPONENT_Y_COLOR}" '
        f'stroke-width="1.5" stroke-dasharray="4 4"></line>'
        f'<line id="vector-arrow-line" x1="{format_coordinate(origin_x)}" '
        f'y1="{format_coordinate(origin_y)}" x2="{format_coordinate(tip_x)}" '
        f'y2="{format_coordinate(tip_y)}" stroke="{_ACCENT}" '
        f'stroke-width="2"></line>'
        f'<polygon id="vector-arrow-head" '
        f'points="{_vector_arrow_points(origin_x, origin_y, tip_x, tip_y)}" '
        f'fill="{_ACCENT}"></polygon>'
    )
    parts.append(
        f'<text x="{right - 10}" y="{bottom + 34}" font-size="12" '
        f'font-weight="600" fill="{_INK}" text-anchor="end">x</text>'
        f'<text x="{RELATION_PAD + 6}" y="{RELATION_PAD - 12}" font-size="12" '
        f'font-weight="600" fill="{_INK}">y</text>'
    )
    return "\n".join(parts)


def _vector_readouts(
    scene: Mapping[str, Any], x_value: float, y_value: float
) -> str:
    angle_unit = scene["vector"]["angleUnit"]
    magnitude_text, angle_text = _vector_readout_text(x_value, y_value, angle_unit)
    return (
        f'<li><strong>模长 |v|</strong><span id="vector-magnitude">'
        f'{magnitude_text}</span></li>\n'
        f'<li><strong>与 x 轴夹角 θ</strong><span id="vector-angle">'
        f'{angle_text}</span></li>'
    )


def render_vector_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    validated = parse_generic_scene(GENERIC_KIND_VECTOR, scene)
    data = data_payload(
        kind=GENERIC_KIND_VECTOR,
        title=title,
        summary=summary,
        snapshot_template=snapshot_template,
        scene=validated,
    )
    variable_values = {
        entry["id"]: float(entry["value"]) for entry in validated["variables"]
    }
    vector = validated["vector"]
    x_value = variable_values[vector["xVariable"]]
    y_value = variable_values[vector["yVariable"]]
    replacements = {
        "__WIDTH__": str(RELATION_WIDTH),
        "__HEIGHT__": str(RELATION_HEIGHT),
        "__SVG__": _vector_svg(validated, x_value, y_value),
        "__SLIDERS__": variable_sliders(validated),
        "__READOUTS__": _vector_readouts(validated, x_value, y_value),
    }
    return fill_shell(VECTOR_SHELL, replacements=replacements, data=data)




