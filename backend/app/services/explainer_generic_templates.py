"""Trusted HTML shells for the generic interactive explainer (#132, #886).

The process and trace shells, their SVG geometry and the escaping rules live
here; relation shells live in
:mod:`app.services.explainer_generic_relation_templates` and vector shells in
:mod:`app.services.explainer_generic_vector_templates`. Every byte of the generic
iframe except the frozen runtime script is assembled from validated declarative
scene data: the model never writes markup, model text reaches the document only
as escaped text/attribute nodes, and the ``explainer-data`` JSON node escapes
``<``/``>``/``&`` so it cannot close its element.

The style block is the same frozen bytes the legacy templates use
(:func:`app.services.explainer_demo_templates.trusted_style`), so one
``style-src`` hash still covers every explainer iframe, and the CSP meta is the
same deny-by-default policy: no network of any kind.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_templates import (
    SNAPSHOT_TEMPLATE,
    TRUSTED_STYLE_SHA256,
)
from app.services.explainer_generic_contract import (
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_RELATION,
    GENERIC_KIND_TRACE,
    GENERIC_KIND_TREE,
    GENERIC_KIND_VECTOR,
    parse_generic_scene,
    trace_step_arrays,
)
from app.services.explainer_generic_formula import format_coordinate
from app.services.explainer_generic_relation_templates import render_relation_html
from app.services.explainer_generic_template_support import (
    data_payload as _data_payload,
    fill_shell as _fill_shell,
    generic_trusted_style as _generic_trusted_style,
    text_attr as _text,
)
from app.services.explainer_generic_tree import render_tree_html, tree_fallback_points
from app.services.explainer_generic_vector_templates import render_vector_html

GENERIC_TRUSTED_STYLE_SHA256 = TRUSTED_STYLE_SHA256
generic_trusted_style = _generic_trusted_style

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
__MODE_CONTROLS__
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
    if "modes" in scene:
        mode_groups: list[tuple[int | None, list[dict[str, Any]]]] = [
            (index, mode["steps"]) for index, mode in enumerate(scene["modes"])
        ]
    else:
        mode_groups = [(None, scene["steps"])]
    max_steps = max(len(steps) for _index, steps in mode_groups)
    count = len(entities)
    margin = _PROCESS_MARGIN_WIDE if count > 4 else _PROCESS_MARGIN
    lanes = [_lane_x(index, count, margin) for index in range(count)]
    by_id = {entity["id"]: index for index, entity in enumerate(entities)}
    span = _PROCESS_WIDTH - 2 * margin
    gap = span // (count - 1) if count > 1 else span
    header_width = min(124, max(56, gap - 8))
    height = _PROCESS_LIFELINE_TOP + _PROCESS_ROW * max_steps + 18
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
    for mode_index, steps in mode_groups:
        prefix = "msg-" if mode_index is None else f"mode-{mode_index}-msg-"
        for index, step in enumerate(steps, start=1):
            y = _PROCESS_LIFELINE_TOP + _PROCESS_ROW * (index - 1) + _PROCESS_ROW // 2
            from_x = lanes[by_id[step["from"]]]
            to_x = lanes[by_id[step["to"]]]
            parts.append(
                f'<g id="{prefix}{index}" data-after="{index}" visibility="hidden">'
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


def _process_modes(scene: Mapping[str, Any]) -> str:
    modes = scene.get("modes")
    if not modes:
        return ""
    buttons = "".join(
        f'<button type="button" class="step-btn mode-btn" id="mode-{index}" '
        f'aria-pressed="{"true" if index == 0 else "false"}">'
        f'{_text(mode["label"])}</button>'
        for index, mode in enumerate(modes)
    )
    return (
        '<div class="controls" id="mode-controls" role="group" '
        'aria-label="模式切换"><div class="btn-group">'
        f"{buttons}</div></div>"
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
    if "modes" in validated:
        first_steps = validated["modes"][0]["steps"]
    else:
        first_steps = validated["steps"]
    replacements = {
        "__MODE_CONTROLS__": _process_modes(validated),
        "__MAX__": str(len(first_steps)),
        "__HEIGHT__": str(height),
        "__SVG__": svg,
        "__STATES__": _process_states(validated),
        "__PANEL_TITLE__": "起点",
        "__PANEL_TEXT__": _PROCESS_INITIAL_TEXT,
        "__STEP_LABEL__": f"0 / {len(first_steps)}",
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
    initial_array = trace_step_arrays(scene)[0]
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
    for index in range(len(elements)):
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
            f'{_text(initial_array[index])}</text>'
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
    initial_array = trace_step_arrays(scene)[0]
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
                f'（{_text(initial_array[position])}）</span>'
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


def generic_fallback_points(generic: Mapping[str, Any] | None) -> list[str]:
    """Visible text points for a generic scene, including every process mode."""
    if not isinstance(generic, Mapping):
        return []
    if generic.get("kind") == GENERIC_KIND_TREE:
        return tree_fallback_points(generic)
    modes = generic.get("modes")
    if isinstance(modes, list):
        points: list[str] = []
        for mode in modes:
            if not isinstance(mode, Mapping):
                continue
            label = mode.get("label")
            if label:
                points.append(label)
            for step in mode.get("steps", []):
                if not isinstance(step, Mapping):
                    continue
                parts = [
                    part for part in (step.get("label"), step.get("note")) if part
                ]
                if parts:
                    points.append("：".join(parts))
        return points
    return [
        part
        for step in generic.get("steps", generic.get("readouts", []))
        for part in (step.get("note") or step.get("label"),) if part
    ]


def render_generic_html(
    *,
    title: str,
    summary: str,
    scene: Mapping[str, Any],
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    """Render the trusted generic HTML for any of the four forms."""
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
    if kind == GENERIC_KIND_TREE:
        return render_tree_html(
            title=title,
            summary=summary,
            scene=scene,
            snapshot_template=snapshot_template,
        )
    if kind == GENERIC_KIND_VECTOR:
        return render_vector_html(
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
