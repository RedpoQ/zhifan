"""Trusted HTML shells for the generic interactive explainer (#132).

Every byte of the generic iframe except the frozen runtime script is assembled
here from validated declarative scene data: the three shells (one per
visualization form), the SVG geometry, the fixed style block and the escaping
rules. The model never writes markup; model text reaches the document only as
escaped text/attribute nodes, and the ``explainer-data`` JSON node escapes
``<``/``>``/``&`` so it cannot close its element.

The style block is the same frozen bytes the legacy templates use
(:func:`app.services.explainer_demo_templates.trusted_style`), so one
``style-src`` hash still covers every explainer iframe, and the CSP meta is the
same deny-by-default policy: no network of any kind.

The three forms render genuinely different visualizations rather than one
template with a different title: ``process`` draws a participant lifeline
diagram, ``trace`` draws an array with an interval band and pointer markers,
``relation`` draws a function plot with variable sliders and deterministic
readout rows computed by :mod:`app.services.explainer_generic_formula`.
"""
from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    SNAPSHOT_TEMPLATE,
    TRUSTED_STYLE_SHA256,
    trusted_style,
)
from app.services.explainer_generic_contract import (
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_RELATION,
    GENERIC_KIND_TRACE,
    GENERIC_RUNTIME_MARKER,
    GENERIC_RUNTIME_VERSION,
    parse_generic_scene,
    validate_generic_data,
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
)
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT

GENERIC_TRUSTED_STYLE_SHA256 = TRUSTED_STYLE_SHA256

_INK = "#18181b"
_MUTED = "#71717a"
_ACCENT = "#1d4ed8"
_SOFT = "#eff6ff"
_BAND = "#dbeafe"
_BAND_STROKE = "#93c5fd"
_BORDER = "#e4e2dd"
_AXIS = "#94a3b8"
_PAPER = "#ffffff"
_TRACE_POINTER_COLORS = ("#1d4ed8", "#b45309", "#15803d", "#7c3aed")
_PROCESS_INITIAL_TEXT = "初始状态：点击「下一步」或拖动进度条逐步查看状态演进。"
_PROCESS_SVG_LABEL_LENGTH = 14


def generic_trusted_style() -> str:
    return trusted_style()


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _js_literal(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _compact_number(value: Any) -> str:
    return f"{float(value):.12g}"


def _fill_shell(
    shell: str, *, replacements: Mapping[str, str], data: Mapping[str, Any]
) -> str:
    values = dict(replacements)
    values.update(
        {
            "__CSP__": CONTENT_SECURITY_POLICY,
            "__STYLE__": generic_trusted_style(),
            "__EXECUTABLE_SCRIPT__": GENERIC_EXECUTABLE_SCRIPT,
            "__DATA__": _js_literal(data),
        }
    )
    return re.sub(
        r"__[A-Z_]+__", lambda match: values[match.group(0)], shell
    )


def _data_payload(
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


PROCESS_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer density-compact">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="controls">
<div class="btn-group">
<button type="button" class="step-btn" id="step-prev" disabled>上一步</button>
<button type="button" class="step-btn" id="step-next">下一步</button>
<button type="button" class="step-btn" id="step-reset" disabled>重置</button>
</div>
<input type="range" id="step" min="0" max="__MAX__" step="1"
value="0" aria-label="步骤进度">
<span class="step-label" id="step-label">__STEP_LABEL__</span>
</div>
<div class="panel" aria-live="polite">
<h2 id="panel-title">__PANEL_TITLE__</h2>
<p id="panel-text">__PANEL_TEXT__</p>
<ul class="states">
__STATES__
</ul>
</div>
<svg class="flow" viewBox="0 0 720 __HEIGHT__" width="720"
height="__HEIGHT__" role="img" aria-label="角色交互与状态演进">
__SVG__
</svg>
<div class="actions">
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""

TRACE_SHELL = """<!DOCTYPE html>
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
<div class="controls">
<div class="btn-group">
<button type="button" class="step-btn" id="step-prev" disabled>上一步</button>
<button type="button" class="step-btn" id="step-next">下一步</button>
<button type="button" class="step-btn" id="step-reset" disabled>重置</button>
</div>
<input type="range" id="step" min="1" max="__MAX__" step="1"
value="1" aria-label="执行步骤">
<span class="step-label" id="step-label">__STEP_LABEL__</span>
</div>
<svg class="flow" viewBox="0 0 720 188" width="720" height="188"
role="img" aria-label="算法执行过程与指针区间">
__SVG__
</svg>
<div class="panel" aria-live="polite">
<h2 id="panel-title">__PANEL_TITLE__</h2>
<p id="panel-text">__PANEL_TEXT__</p>
<div class="trace-pointers" id="trace-pointers" aria-label="当前活跃指针">
__POINTER_BADGES__
</div>
</div>
<div class="actions">
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""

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

_PROCESS_WIDTH = 720
_PROCESS_MARGIN = 84
_PROCESS_MARGIN_WIDE = 70
_PROCESS_HEADER_TOP = 6
_PROCESS_HEADER_HEIGHT = 34
_PROCESS_LIFELINE_TOP = 64
_PROCESS_ROW = 54
_TRACE_WIDTH = 720
_TRACE_MARGIN = 36
_TRACE_CELL_TOP = 98
_TRACE_CELL_HEIGHT = 46
_TRACE_INTERVAL_Y = 94
_TRACE_INDEX_Y = 160
_TRACE_POINTER_BASE_Y = 72
_TRACE_POINTER_TIER_STEP = 22


def _lane_x(index: int, count: int, margin: int) -> int:
    if count <= 1:
        return _PROCESS_WIDTH // 2
    span = _PROCESS_WIDTH - 2 * margin
    return margin + round(span * index / (count - 1))


def _process_arrow(from_x: int, to_x: int, y: int) -> str:
    if from_x == to_x:
        return (
            f'<path d="M {from_x} {y - 10} C {from_x + 58} {y - 10} '
            f'{from_x + 58} {y - 34} {from_x + 4} {y - 34}" '
            f'fill="none" stroke="{_ACCENT}" stroke-width="1.5"></path>'
            f'<polygon points="{from_x + 2},{y - 34} {from_x + 16},{y - 40} '
            f'{from_x + 16},{y - 28}" fill="{_ACCENT}"></polygon>'
        )
    direction = 1 if to_x > from_x else -1
    body_end = to_x - direction * 10
    return (
        f'<line x1="{from_x}" y1="{y}" x2="{body_end}" y2="{y}" '
        f'stroke="{_ACCENT}" stroke-width="1.5"></line>'
        f'<polygon points="{to_x},{y} {body_end},{y - 5} {body_end},{y + 5}" '
        f'fill="{_ACCENT}"></polygon>'
    )


def _process_svg_label(value: str) -> str:
    text = str(value)
    if len(text) <= _PROCESS_SVG_LABEL_LENGTH:
        return _text(text)
    return _text(text[: _PROCESS_SVG_LABEL_LENGTH - 1] + "…")


def _process_svg(scene: Mapping[str, Any]) -> tuple[str, int]:
    entities = scene["entities"]
    steps = scene["steps"]
    count = len(entities)
    margin = _PROCESS_MARGIN_WIDE if count > 4 else _PROCESS_MARGIN
    lanes = [_lane_x(index, count, margin) for index in range(count)]
    by_id = {entity["id"]: index for index, entity in enumerate(entities)}
    span = _PROCESS_WIDTH - 2 * margin
    gap = span // (count - 1) if count > 1 else span
    header_width = min(124, max(56, gap - 8))
    height = _PROCESS_LIFELINE_TOP + _PROCESS_ROW * len(steps) + 18
    parts: list[str] = []
    for index, entity in enumerate(entities):
        x = lanes[index]
        left = x - header_width // 2
        parts.append(
            f'<rect x="{left}" y="{_PROCESS_HEADER_TOP}" width="{header_width}" '
            f'height="{_PROCESS_HEADER_HEIGHT}" rx="8" fill="{_SOFT}" '
            f'stroke="{_BORDER}"></rect>'
            f'<text x="{x}" y="{_PROCESS_HEADER_TOP + 15}" font-size="13" '
            f'font-weight="600" fill="{_INK}" text-anchor="middle">'
            f'{_text(entity["name"])}</text>'
        )
        sub = entity.get("sub")
        if sub:
            parts.append(
                f'<text x="{x}" y="{_PROCESS_HEADER_TOP + 29}" font-size="10" '
                f'fill="{_MUTED}" text-anchor="middle">{_text(sub)}</text>'
            )
        parts.append(
            f'<line x1="{x}" y1="{_PROCESS_LIFELINE_TOP}" x2="{x}" y2="{height}" '
            f'stroke="{_BORDER}" stroke-width="1" stroke-dasharray="4 4"></line>'
        )
    for index, step in enumerate(steps, start=1):
        y = _PROCESS_LIFELINE_TOP + _PROCESS_ROW * (index - 1) + _PROCESS_ROW // 2
        from_x = lanes[by_id[step["from"]]]
        to_x = lanes[by_id[step["to"]]]
        parts.append(
            f'<g id="msg-{index}" data-after="{index}" visibility="hidden">'
        )
        parts.append(_process_arrow(from_x, to_x, y))
        if from_x == to_x:
            label_x = from_x + 68
            anchor = "start"
        else:
            label_x = (from_x + to_x) // 2
            anchor = "middle"
        parts.append(
            f'<text x="{label_x}" y="{y - 10}" font-size="12" fill="{_INK}" '
            f'text-anchor="{anchor}">{_process_svg_label(step["label"])}</text>'
        )
        parts.append("</g>")
    return "\n".join(parts), height


def _process_states(scene: Mapping[str, Any]) -> str:
    return "\n".join(
        f'<li><strong>{_text(entity["name"])}</strong>'
        f'<span id="state-{_text(entity["id"])}">—</span></li>'
        for entity in scene["entities"]
    )


def render_process_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    validated = parse_generic_scene(GENERIC_KIND_PROCESS, scene)
    data = _data_payload(
        kind=GENERIC_KIND_PROCESS,
        title=title,
        summary=summary,
        snapshot_template=snapshot_template,
        scene=validated,
    )
    svg, height = _process_svg(validated)
    replacements = {
        "__MAX__": str(len(validated["steps"])),
        "__HEIGHT__": str(height),
        "__SVG__": svg,
        "__STATES__": _process_states(validated),
        "__PANEL_TITLE__": "起点",
        "__PANEL_TEXT__": _PROCESS_INITIAL_TEXT,
        "__STEP_LABEL__": f"0 / {len(validated['steps'])}",
    }
    return _fill_shell(PROCESS_SHELL, replacements=replacements, data=data)


def _trace_cell_geometry(count: int) -> float:
    return (_TRACE_WIDTH - 2 * _TRACE_MARGIN) / count


def _trace_pointer_offset(tier: int) -> int:
    return max(6, _TRACE_POINTER_BASE_Y - tier * _TRACE_POINTER_TIER_STEP)


def _trace_svg(scene: Mapping[str, Any]) -> str:
    elements = scene["elements"]
    pointers = scene["pointers"]
    first = scene["steps"][0]
    count = len(elements)
    slot = _trace_cell_geometry(count)
    interval = first.get("interval")
    highlight = set(first.get("highlight", []))
    parts: list[str] = []
    if interval:
        low, high = interval
        parts.append(
            f'<g id="trace-interval-group" visibility="visible">'
            f'<rect id="trace-interval" '
            f'x="{format_coordinate(_TRACE_MARGIN + low * slot + 1)}" '
            f'y="{_TRACE_INTERVAL_Y}" '
            f'width="{format_coordinate((high - low + 1) * slot - 2)}" '
            f'height="54" rx="8" fill="{_BAND}" stroke="{_BAND_STROKE}">'
            f"</rect></g>"
        )
    else:
        parts.append(
            f'<g id="trace-interval-group" visibility="hidden">'
            f'<rect id="trace-interval" x="0" y="{_TRACE_INTERVAL_Y}" '
            f'width="0" height="54" rx="8" fill="{_BAND}" '
            f'stroke="{_BAND_STROKE}"></rect></g>'
        )
    for index, element in enumerate(elements):
        center = _TRACE_MARGIN + (index + 0.5) * slot
        active = index in highlight
        rect_fill = _ACCENT if active else _SOFT
        text_fill = _PAPER if active else _INK
        parts.append(
            f'<rect id="trace-cell-{index}" '
            f'x="{format_coordinate(_TRACE_MARGIN + index * slot + 1)}" '
            f'y="{_TRACE_CELL_TOP}" width="{format_coordinate(slot - 2)}" '
            f'height="{_TRACE_CELL_HEIGHT}" rx="6" fill="{rect_fill}" '
            f'stroke="{_BORDER}"></rect>'
            f'<text id="trace-value-{index}" x="{format_coordinate(center)}" '
            f'y="{_TRACE_CELL_TOP + 29}" font-size="13" font-weight="600" '
            f'fill="{text_fill}" text-anchor="middle">'
            f'{_text(element["label"])}</text>'
            f'<text x="{format_coordinate(center)}" y="{_TRACE_INDEX_Y}" '
            f'font-size="10" fill="{_MUTED}" text-anchor="middle">'
            f'{index}</text>'
        )
    pointer_values = first.get("pointers", {})
    tiers: dict[int, int] = {}
    for index, pointer in enumerate(pointers):
        color = _TRACE_POINTER_COLORS[index % len(_TRACE_POINTER_COLORS)]
        position = pointer_values.get(pointer["id"])
        if position is None:
            transform = f"translate(0,{_TRACE_POINTER_BASE_Y})"
            visibility = "hidden"
        else:
            tier = tiers.get(position, 0)
            tiers[position] = tier + 1
            center = _TRACE_MARGIN + (position + 0.5) * slot
            transform = (
                f"translate({format_coordinate(center - 7)},"
                f"{_trace_pointer_offset(tier)})"
            )
            visibility = "visible"
        parts.append(
            f'<g id="trace-pointer-{_text(pointer["id"])}" '
            f'visibility="{visibility}" transform="{transform}">'
            f'<polygon points="3,14 7,20 11,14" fill="{color}"></polygon>'
            f'<text x="7" y="11" font-size="11" font-weight="600" '
            f'fill="{color}" text-anchor="middle">'
            f'{_text(pointer["label"])}</text>'
            f"</g>"
        )
    return "\n".join(parts)


def _trace_pointer_badges(scene: Mapping[str, Any]) -> str:
    elements = scene["elements"]
    pointer_values = scene["steps"][0].get("pointers", {})
    badges: list[str] = []
    for pointer in scene["pointers"]:
        pointer_id = _text(pointer["id"])
        label = _text(pointer["label"])
        position = pointer_values.get(pointer["id"])
        if position is None:
            badges.append(
                f'<span class="trace-badge" id="trace-badge-{pointer_id}" '
                f'data-active="false">{label} = —</span>'
            )
        else:
            badges.append(
                f'<span class="trace-badge" id="trace-badge-{pointer_id}" '
                f'data-active="true">{label} = {position}'
                f'（{_text(elements[position]["label"])}）</span>'
            )
    return "\n".join(badges)


def render_trace_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    validated = parse_generic_scene(GENERIC_KIND_TRACE, scene)
    data = _data_payload(
        kind=GENERIC_KIND_TRACE,
        title=title,
        summary=summary,
        snapshot_template=snapshot_template,
        scene=validated,
    )
    first = validated["steps"][0]
    replacements = {
        "__MAX__": str(len(validated["steps"])),
        "__SVG__": _trace_svg(validated),
        "__PANEL_TITLE__": _text(first["label"]),
        "__PANEL_TEXT__": _text(first.get("note", "")),
        "__POINTER_BADGES__": _trace_pointer_badges(validated),
        "__STEP_LABEL__": f"1 / {len(validated['steps'])}",
    }
    return _fill_shell(TRACE_SHELL, replacements=replacements, data=data)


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


def _relation_svg(scene: Mapping[str, Any], values: Mapping[str, float]) -> str:
    domain = scene["domain"]
    plot = scene["plot"]
    curve = relation_curve_path(
        plot["expression"], plot["xVariable"], values, domain
    )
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
    parts.append(
        f'<path id="relation-curve" d="{_text(curve)}" fill="none" '
        f'stroke="{_ACCENT}" stroke-width="2"></path>'
    )
    x_label = _text(plot.get("xLabel") or plot["xVariable"])
    y_label = _text(plot.get("yLabel") or "y")
    parts.append(
        f'<text x="{RELATION_PAD}" y="{RELATION_PAD - 12}" font-size="12" '
        f'font-weight="600" fill="{_INK}">{y_label}</text>'
        f'<text x="{right}" y="{bottom + 34}" font-size="12" '
        f'font-weight="600" fill="{_INK}" text-anchor="end">{x_label}</text>'
    )
    return "\n".join(parts)


def _relation_sliders(scene: Mapping[str, Any]) -> str:
    rows: list[str] = []
    for variable in scene["variables"]:
        variable_id = _text(variable["id"])
        label = _text(variable["label"])
        unit = variable.get("unit")
        unit_suffix = f" {_text(unit)}" if unit else ""
        min_text = format_formula_number(variable["min"])
        max_text = format_formula_number(variable["max"])
        default_text = format_formula_number(variable["value"])
        rows.append(
            '<div class="controls">'
            f'<span class="step-label">{label}</span>'
            f'<input type="range" id="var-{variable_id}" '
            f'min="{_compact_number(variable["min"])}" '
            f'max="{_compact_number(variable["max"])}" '
            f'step="{_compact_number(variable["step"])}" '
            f'value="{_compact_number(variable["value"])}" '
            f'aria-label="参数 {label}">'
            f'<span class="step-label" id="var-value-{variable_id}">'
            f'{default_text}{unit_suffix}</span>'
            f'<span class="range-hint" id="var-range-{variable_id}">'
            f'范围 [{min_text} .. {max_text}]{unit_suffix} · '
            f'默认 {default_text}{unit_suffix}</span>'
            "</div>"
        )
    return "\n".join(rows)


def _relation_readouts(
    scene: Mapping[str, Any], values: Mapping[str, float]
) -> str:
    variable_ids = set(values)
    rows: list[str] = []
    for readout in scene["readouts"]:
        initial = _relation_readout_text(readout, variable_ids, values)
        unit = readout.get("unit")
        unit_suffix = f" {_text(unit)}" if unit and initial != "—" else ""
        rows.append(
            f'<li><strong>{_text(readout["label"])}</strong>'
            f'<span id="readout-{_text(readout["id"])}">'
            f'{initial}{unit_suffix}</span></li>'
        )
    return "\n".join(rows)


def render_relation_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    validated = parse_generic_scene(GENERIC_KIND_RELATION, scene)
    data = _data_payload(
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
        "__SLIDERS__": _relation_sliders(validated),
        "__READOUTS__": _relation_readouts(validated, values),
    }
    return _fill_shell(RELATION_SHELL, replacements=replacements, data=data)


def render_generic_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    """Render the trusted generic HTML for any of the three forms."""
    kind = scene.get("kind") if isinstance(scene, Mapping) else None
    if kind == GENERIC_KIND_PROCESS:
        return render_process_html(
            title=title,
            summary=summary,
            scene=scene,
            snapshot_template=snapshot_template,
        )
    if kind == GENERIC_KIND_TRACE:
        return render_trace_html(
            title=title,
            summary=summary,
            scene=scene,
            snapshot_template=snapshot_template,
        )
    if kind == GENERIC_KIND_RELATION:
        return render_relation_html(
            title=title,
            summary=summary,
            scene=scene,
            snapshot_template=snapshot_template,
        )
    raise ValueError("未知的通用图解形态。")


def build_generic_document(
    *,
    title: str,
    summary: str,
    summary_markdown: str,
    scene: Mapping[str, Any],
    fallback_blocks: list[dict[str, Any]] | None = None,
    snapshot_template: str = SNAPSHOT_TEMPLATE,
    material_scope: str | None = None,
) -> dict[str, Any]:
    """The interactive_html ``document`` a generic scene becomes."""
    html_text = render_generic_html(
        title=title,
        summary=summary,
        scene=scene,
        snapshot_template=snapshot_template,
    )
    document: dict[str, Any] = {
        "complexity": "interactive",
        "summaryMarkdown": summary_markdown,
        "html": html_text,
        "fallbackBlocks": list(fallback_blocks) if fallback_blocks else [],
        "stateSnapshotTemplate": snapshot_template,
    }
    if material_scope is not None:
        document["materialScope"] = material_scope
    return document
