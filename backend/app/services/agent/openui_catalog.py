"""The interactive-card catalog as a document the model loads on demand (#758).

The card writers' full component spec used to be appended to the run's system
prompt on every run, whether or not that run produced a card. That made the
prefix — the one part every turn of every session shares — the largest variable
part of a run, and it grew the prompt a learner paid for before saying anything.

So the spec is a *document*, not a prefix. A run that can write cards publishes
it into the run's skill directory, and the per-turn prompt directory names it;
the body arrives as a tool result when the model loads it with the ``skill``
tool, before it writes a card. A run that never writes a card never pays for it,
and the prefix stays byte-identical across turns
(``test_coach_prefix_stability.py``).

What must not drift: this table is what the frontend catalog accepts, and
``test_openui_catalog_consistency.py`` parses ``frontend/.../catalog.ts`` and
compares names, props and capability here, so changing one side alone fails.

``OPENUI_CATALOG_V2_SPEC`` is the structured source: the rendered prop table in
the document and the backend props validator both derive from it. The revision
and submission boundary (``artifact_revision_validation``) calls the validator
so a write cannot introduce a prop the frontend whitelist would reject.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.agent.run_credential_delivery import write_private_text

OPENUI_CATALOG_V2_VERSION = 2
OPENUI_MAX_COMPONENTS = 32
OPENUI_MAX_TEXT_LENGTH = 4000
OPENUI_RESULT_STATUSES = ("correct", "partial", "wrong", "unknown")

SKILL_ID = "openui-card-catalog"

SKILL_SUMMARY = "投放中央交互卡前要读的组件白名单与属性规格（v2）。"

@dataclass(frozen=True, slots=True)
class OpenUIRecordFieldSpec:
    kind: str
    required: bool = True
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    integer: bool = False
    reference: str | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class OpenUIPropSpec:
    kind: str
    required: bool = True
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    integer: bool = False
    values: tuple[str, ...] = ()
    min_items: int | None = None
    max_items: int | None = None
    fields: tuple[tuple[str, OpenUIRecordFieldSpec], ...] = ()
    unique: bool = False
    reference: str | None = None
    relation: str = ""
    annotation: str = ""
    display_suffix: str = ""


@dataclass(frozen=True, slots=True)
class OpenUIComponentSpec:
    capability: str
    props: Mapping[str, OpenUIPropSpec]


def _text_prop(
    max_length: int,
    required: bool = True,
    *,
    reference: str | None = None,
    annotation: str = "",
) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="text",
        required=required,
        max_length=max_length,
        reference=reference,
        annotation=annotation,
    )


def _number_prop(
    minimum: float,
    maximum: float,
    required: bool = True,
    integer: bool = False,
    relation: str = "",
) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="number",
        required=required,
        minimum=minimum,
        maximum=maximum,
        integer=integer,
        relation=relation,
    )


def _text_list_prop(
    min_items: int, max_items: int, max_length: int, *, unique: bool = False
) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="text_list",
        min_items=min_items,
        max_items=max_items,
        max_length=max_length,
        unique=unique,
    )


def _pairs_prop(min_items: int, max_items: int, max_length: int) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="pairs", min_items=min_items, max_items=max_items, max_length=max_length
    )


def _examples_prop(
    max_items: int, max_length: int, *, required: bool = True
) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="examples", required=required, max_items=max_items, max_length=max_length
    )


def _enum_prop(values: tuple[str, ...], *, required: bool = False) -> OpenUIPropSpec:
    return OpenUIPropSpec(kind="enum", required=required, values=values)


def _status_prop(values: tuple[str, ...]) -> OpenUIPropSpec:
    return OpenUIPropSpec(kind="status", required=True, values=values)


def _records_prop(
    min_items: int,
    max_items: int,
    fields: Mapping[str, OpenUIRecordFieldSpec],
    *,
    required: bool = True,
    display_suffix: str = "",
) -> OpenUIPropSpec:
    return OpenUIPropSpec(
        kind="records",
        required=required,
        min_items=min_items,
        max_items=max_items,
        fields=tuple(fields.items()),
        display_suffix=display_suffix,
    )


def _record_text(
    max_length: int, required: bool = True, *, reference: str | None = None
) -> OpenUIRecordFieldSpec:
    return OpenUIRecordFieldSpec(
        kind="text", required=required, max_length=max_length, reference=reference
    )


def _record_number(
    minimum: float,
    maximum: float,
    required: bool = True,
    integer: bool = False,
    note: str = "",
) -> OpenUIRecordFieldSpec:
    return OpenUIRecordFieldSpec(
        kind="number",
        required=required,
        minimum=minimum,
        maximum=maximum,
        integer=integer,
        note=note,
    )


OPENUI_CATALOG_V2_SPEC: dict[str, OpenUIComponentSpec] = {
    "markdown": OpenUIComponentSpec(
        "display", {"text": _text_prop(OPENUI_MAX_TEXT_LENGTH)}
    ),
    "steps": OpenUIComponentSpec(
        "display",
        {
            "title": _text_prop(200, False),
            "steps": _text_list_prop(1, 12, 800),
        },
    ),
    "comparison": OpenUIComponentSpec(
        "display",
        {
            "title": _text_prop(200, False),
            "leftLabel": _text_prop(120),
            "rightLabel": _text_prop(120),
            "rows": _pairs_prop(1, 12, 300),
        },
    ),
    "slider": OpenUIComponentSpec(
        "local",
        {
            "label": _text_prop(120),
            "min": _number_prop(-1_000_000, 1_000_000),
            "max": _number_prop(-1_000_000, 1_000_000, relation=">min"),
            "step": _number_prop(0.001, 1_000_000, relation=">0"),
            "value": _number_prop(
                -1_000_000, 1_000_000, False, relation=" min..max"
            ),
            "unit": _text_prop(16, False),
            "examples": _examples_prop(6, 60, required=False),
        },
    ),
    "hint": OpenUIComponentSpec(
        "local",
        {
            "summary": _text_prop(200),
            "body": _text_prop(OPENUI_MAX_TEXT_LENGTH),
        },
    ),
    "shortAnswer": OpenUIComponentSpec(
        "submit",
        {
            "prompt": _text_prop(1000),
            "placeholder": _text_prop(200, False),
            "maxLength": _number_prop(1, OPENUI_MAX_TEXT_LENGTH, False, True),
            "submitLabel": _text_prop(60, False),
            "hint": _text_prop(500, False),
        },
    ),
    "choice": OpenUIComponentSpec(
        "submit",
        {
            "prompt": _text_prop(1000),
            "options": _text_list_prop(2, 8, 200, unique=True),
            "submitLabel": _text_prop(60, False),
            "hint": _text_prop(500, False),
        },
    ),
    "result": OpenUIComponentSpec(
        "display",
        {
            "status": _status_prop(OPENUI_RESULT_STATUSES),
            "title": _text_prop(200),
            "detail": _text_prop(2000, False),
        },
    ),
    "diagram": OpenUIComponentSpec(
        "display",
        {
            "title": _text_prop(200, False),
            "layout": _enum_prop(("flow", "tree")),
            "nodes": _records_prop(
                2,
                12,
                {
                    "id": _record_text(32),
                    "label": _record_text(80),
                    "group": _record_text(24, False),
                },
            ),
            "edges": _records_prop(
                0,
                24,
                {
                    "from": _record_text(32, reference="nodes"),
                    "to": _record_text(32, reference="nodes"),
                    "label": _record_text(40, False),
                },
                required=False,
            ),
        },
    ),
    "codeTrace": OpenUIComponentSpec(
        "display",
        {
            "title": _text_prop(200, False),
            "language": _text_prop(24, False),
            "code": _text_prop(2000),
            "steps": _records_prop(
                1,
                12,
                {
                    "line": _record_number(1, 400, True, True, note=" 代码行号"),
                    "note": _record_text(300),
                },
            ),
            "bindSliderId": _text_prop(64, False, reference="slider"),
        },
    ),
    "plot": OpenUIComponentSpec(
        "display",
        {
            "title": _text_prop(200, False),
            "xLabel": _text_prop(60, False),
            "yLabel": _text_prop(60, False),
            "xMin": _number_prop(-1_000_000, 1_000_000),
            "xMax": _number_prop(-1_000_000, 1_000_000, relation=">xMin"),
            "yMin": _number_prop(-1_000_000, 1_000_000),
            "yMax": _number_prop(-1_000_000, 1_000_000, relation=">yMin"),
            "seriesLabel": _text_prop(60, False),
            "points": _records_prop(
                1,
                120,
                {
                    "x": _record_number(-1_000_000, 1_000_000),
                    "y": _record_number(-1_000_000, 1_000_000),
                },
                display_suffix=" 在坐标范围内",
            ),
            "bindSliderId": _text_prop(
                64,
                False,
                reference="slider",
                annotation="（波形就是 x 为时间的退化情形）",
            ),
        },
    ),
}


def _format_bound(value: float) -> str:
    if isinstance(value, int):
        return str(value)
    if float(value).is_integer():
        return str(int(value))
    return str(value)


def _record_field_display(name: str, field: OpenUIRecordFieldSpec) -> str:
    optional = "" if field.required else "?"
    if field.kind == "text":
        value = "node-id" if field.reference == "nodes" else f"string{field.max_length}"
    else:
        if field.integer and field.minimum is not None and field.maximum is not None:
            value = (
                f"int {_format_bound(field.minimum)}..{_format_bound(field.maximum)}"
            )
        else:
            value = "number"
        value += field.note
    return f"{name}{optional}:{value}"


def _prop_display(spec: OpenUIPropSpec) -> str:
    if spec.kind == "text":
        if spec.reference == "slider":
            return "同卡片 slider 的 id" + spec.annotation
        return f"string<={spec.max_length}"
    if spec.kind == "number":
        if spec.integer and spec.minimum is not None and spec.maximum is not None:
            return (
                f"int {_format_bound(spec.minimum)}..{_format_bound(spec.maximum)}"
            )
        return "number" + spec.relation
    if spec.kind in ("enum", "status"):
        return "|".join(spec.values)
    if spec.kind == "text_list":
        base = f"string[] {spec.min_items}..{spec.max_items} <={spec.max_length}"
        return base + (" (unique)" if spec.unique else "")
    if spec.kind == "pairs":
        return (
            f"{{label?,left,right}}[] {spec.min_items}..{spec.max_items} "
            f"<={spec.max_length}"
        )
    if spec.kind == "examples":
        return f"{{label,value}}[] <={spec.max_items}"
    if spec.kind == "records":
        rendered = ",".join(
            _record_field_display(name, field) for name, field in spec.fields
        )
        return (
            f"records {spec.min_items}..{spec.max_items} "
            f"{{{rendered}{spec.display_suffix}}}"
        )
    raise ValueError(f"unsupported OpenUI prop kind: {spec.kind}")


OPENUI_CATALOG_V2_COMPONENTS: dict[str, dict[str, object]] = {
    name: {
        "capability": spec.capability,
        "props": {
            f"{prop_name}{'' if prop_spec.required else '?'}": _prop_display(prop_spec)
            for prop_name, prop_spec in spec.props.items()
        },
    }
    for name, spec in OPENUI_CATALOG_V2_SPEC.items()
}


def _prop_error(prefix: str, key: str, message: str) -> ValueError:
    return ValueError(f"{prefix}的属性「{key}」不合法：{message}")


def _parse_text(
    value: Any, spec: OpenUIPropSpec | OpenUIRecordFieldSpec, message: str
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{message}必须是文本。")
    if spec.required and not value.strip():
        raise ValueError(f"{message}不能为空。")
    if spec.max_length is not None and len(value) > spec.max_length:
        raise ValueError(f"{message}超过长度上限 {spec.max_length}。")
    return value


def _parse_number(
    value: Any, spec: OpenUIPropSpec | OpenUIRecordFieldSpec, message: str
) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        raise ValueError(f"{message}必须是有限数字。")
    if spec.integer and not float(value).is_integer():
        raise ValueError(f"{message}必须是整数。")
    if spec.minimum is not None and value < spec.minimum:
        raise ValueError(
            f"{message}必须在 {_format_bound(spec.minimum)} 与 "
            f"{_format_bound(spec.maximum)} 之间。"
        )
    if spec.maximum is not None and value > spec.maximum:
        raise ValueError(
            f"{message}必须在 {_format_bound(spec.minimum)} 与 "
            f"{_format_bound(spec.maximum)} 之间。"
        )
    return value


def _parse_records(
    value: Any, spec: OpenUIPropSpec, message: str
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{message}必须是对象数组。")
    if spec.min_items is not None and len(value) < spec.min_items:
        raise ValueError(
            f"{message}记录数量必须在 {spec.min_items} 与 {spec.max_items} 之间。"
        )
    if spec.max_items is not None and len(value) > spec.max_items:
        raise ValueError(
            f"{message}记录数量必须在 {spec.min_items} 与 {spec.max_items} 之间。"
        )
    parsed: list[dict[str, Any]] = []
    for index, entry in enumerate(value, start=1):
        if not isinstance(entry, Mapping):
            raise ValueError(f"{message}第 {index} 条记录必须是对象。")
        record: dict[str, Any] = {}
        for field_name, field_spec in spec.fields:
            field_message = f"{message}第 {index} 条记录的「{field_name}」"
            if field_name not in entry:
                if field_spec.required:
                    raise ValueError(
                        f"{message}第 {index} 条记录需要「{field_name}」。"
                    )
                continue
            raw = entry[field_name]
            if field_spec.kind == "text":
                record[field_name] = _parse_text(raw, field_spec, field_message)
            else:
                record[field_name] = _parse_number(raw, field_spec, field_message)
        parsed.append(record)
    return parsed


def _parse_prop(spec: OpenUIPropSpec, value: Any, prefix: str, key: str) -> Any:
    if spec.kind == "text":
        try:
            return _parse_text(value, spec, "")
        except ValueError as exc:
            raise _prop_error(prefix, key, str(exc)) from exc
    if spec.kind == "number":
        try:
            return _parse_number(value, spec, "")
        except ValueError as exc:
            raise _prop_error(prefix, key, str(exc)) from exc
    if spec.kind in ("enum", "status"):
        if not isinstance(value, str) or value not in spec.values:
            raise _prop_error(
                prefix, key, f"必须是 {' / '.join(spec.values)} 之一。"
            )
        return value
    if spec.kind == "text_list":
        if not isinstance(value, list):
            raise _prop_error(prefix, key, "必须是文本数组。")
        if len(value) < spec.min_items or len(value) > spec.max_items:
            raise _prop_error(
                prefix,
                key,
                f"条目数量必须在 {spec.min_items} 与 {spec.max_items} 之间。",
            )
        items: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise _prop_error(prefix, key, "每一项都必须是文本。")
            if not item.strip():
                raise _prop_error(prefix, key, "条目不能为空。")
            if len(item) > spec.max_length:
                raise _prop_error(
                    prefix, key, f"单项超过长度上限 {spec.max_length}。"
                )
            items.append(item)
        return items
    if spec.kind == "pairs":
        if not isinstance(value, list):
            raise _prop_error(prefix, key, "必须是行数组。")
        if len(value) < spec.min_items or len(value) > spec.max_items:
            raise _prop_error(
                prefix,
                key,
                f"行数量必须在 {spec.min_items} 与 {spec.max_items} 之间。",
            )
        rows: list[dict[str, Any]] = []
        for row in value:
            if not isinstance(row, Mapping):
                raise _prop_error(prefix, key, "每一行都必须是对象。")
            left = row.get("left")
            right = row.get("right")
            label = row.get("label")
            if not isinstance(left, str) or not left.strip():
                raise _prop_error(prefix, key, "每行都需要非空的 left。")
            if not isinstance(right, str) or not right.strip():
                raise _prop_error(prefix, key, "每行都需要非空的 right。")
            if "label" in row and not isinstance(label, str):
                raise _prop_error(prefix, key, "label 必须是文本。")
            if (
                len(left) > spec.max_length
                or len(right) > spec.max_length
                or (isinstance(label, str) and len(label) > spec.max_length)
            ):
                raise _prop_error(
                    prefix, key, f"单元格超过长度上限 {spec.max_length}。"
                )
            rows.append(
                {
                    **({"label": label} if isinstance(label, str) else {}),
                    "left": left,
                    "right": right,
                }
            )
        return rows
    if spec.kind == "examples":
        if not isinstance(value, list):
            raise _prop_error(prefix, key, "必须是示例数组。")
        if len(value) > spec.max_items:
            raise _prop_error(
                prefix, key, f"示例数量不能超过 {spec.max_items}。"
            )
        examples: list[dict[str, Any]] = []
        for example in value:
            if not isinstance(example, Mapping):
                raise _prop_error(prefix, key, "每个示例都必须是对象。")
            label = example.get("label")
            example_value = example.get("value")
            if not isinstance(label, str) or not label.strip():
                raise _prop_error(prefix, key, "示例需要非空 label。")
            if len(label) > spec.max_length:
                raise _prop_error(prefix, key, "示例 label 过长。")
            if (
                isinstance(example_value, bool)
                or not isinstance(example_value, (int, float))
                or not math.isfinite(float(example_value))
            ):
                raise _prop_error(prefix, key, "示例 value 必须是有限数字。")
            examples.append({"label": label, "value": example_value})
        return examples
    if spec.kind == "records":
        try:
            return _parse_records(value, spec, "")
        except ValueError as exc:
            raise _prop_error(prefix, key, str(exc)) from exc
    raise ValueError(f"unsupported OpenUI prop kind: {spec.kind}")


def _check_cross_fields(component: str, parsed: Mapping[str, Any], prefix: str) -> None:
    if component == "slider":
        min_value = parsed["min"]
        max_value = parsed["max"]
        step_value = parsed["step"]
        if not max_value > min_value:
            raise ValueError(f"{prefix}的属性组合不合法：max 必须大于 min。")
        if not step_value > 0:
            raise ValueError(f"{prefix}的属性组合不合法：step 必须大于 0。")
        value = parsed.get("value")
        if value is not None and (value < min_value or value > max_value):
            raise ValueError(
                f"{prefix}的属性组合不合法：value 必须在 min 与 max 之间。"
            )
        for example in parsed.get("examples") or ():
            example_value = example["value"]
            if example_value < min_value or example_value > max_value:
                raise ValueError(
                    f"{prefix}的属性组合不合法：示例 value 必须在 min 与 max 之间。"
                )
        return
    if component == "choice":
        seen: set[str] = set()
        for option in parsed["options"]:
            key = option.strip()
            if key in seen:
                raise _prop_error(prefix, "options", "选项不能重复。")
            seen.add(key)
        return
    if component == "plot":
        if not parsed["xMax"] > parsed["xMin"]:
            raise ValueError(f"{prefix}的属性组合不合法：xMax 必须大于 xMin。")
        if not parsed["yMax"] > parsed["yMin"]:
            raise ValueError(f"{prefix}的属性组合不合法：yMax 必须大于 yMin。")
        x_min, x_max = parsed["xMin"], parsed["xMax"]
        y_min, y_max = parsed["yMin"], parsed["yMax"]
        for index, point in enumerate(parsed["points"], start=1):
            if not x_min <= point["x"] <= x_max:
                raise _prop_error(
                    prefix,
                    "points",
                    f"第 {index} 条记录的 x 必须在 {_format_bound(x_min)} 与 "
                    f"{_format_bound(x_max)} 之间。",
                )
            if not y_min <= point["y"] <= y_max:
                raise _prop_error(
                    prefix,
                    "points",
                    f"第 {index} 条记录的 y 必须在 {_format_bound(y_min)} 与 "
                    f"{_format_bound(y_max)} 之间。",
                )
        return
    if component == "diagram":
        seen_nodes: set[str] = set()
        for node in parsed["nodes"]:
            node_id = node["id"]
            if node_id in seen_nodes:
                raise _prop_error(prefix, "nodes", "节点 id 不能重复。")
            seen_nodes.add(node_id)
        for index, edge in enumerate(parsed.get("edges") or (), start=1):
            for endpoint in ("from", "to"):
                target = edge.get(endpoint)
                if target is not None and target not in seen_nodes:
                    raise _prop_error(
                        prefix,
                        "edges",
                        f"第 {index} 条记录的 {endpoint} 引用了不存在的节点："
                        f"{target}。",
                    )
        return
    if component == "codeTrace":
        line_count = len(re.split(r"\r?\n", parsed["code"]))
        for index, step in enumerate(parsed["steps"], start=1):
            if step["line"] > line_count:
                raise _prop_error(
                    prefix,
                    "steps",
                    f"第 {index} 条记录的 line 不能超过代码的 {line_count} 行。",
                )


def validate_openui_component_props(
    component: str, props: Any, *, component_id: str = ""
) -> None:
    spec = OPENUI_CATALOG_V2_SPEC.get(component)
    if spec is None:
        raise ValueError(f"组件不在 OpenUI v2 白名单内：{component!r}")
    prefix = (
        f"组件 {component_id}（{component}）"
        if component_id
        else f"组件（{component}）"
    )
    if not isinstance(props, Mapping):
        raise ValueError(f"{prefix}的 props 必须是对象。")
    for key in props:
        if key not in spec.props:
            raise ValueError(f"{prefix}不认识属性「{key}」。")
    parsed: dict[str, Any] = {}
    for key, prop_spec in spec.props.items():
        if key not in props:
            if prop_spec.required:
                raise ValueError(f"{prefix}缺少必填属性「{key}」。")
            continue
        parsed[key] = _parse_prop(prop_spec, props[key], prefix, key)
    _check_cross_fields(component, parsed, prefix)


def validate_openui_slider_references(
    entries: Sequence[tuple[str, str, Mapping[str, Any]]],
) -> None:
    slider_ids = {
        component_id
        for component_id, component, _ in entries
        if component == "slider"
    }
    for component_id, component, props in entries:
        if component not in ("codeTrace", "plot"):
            continue
        bind = props.get("bindSliderId")
        if not isinstance(bind, str):
            continue
        if bind not in slider_ids:
            raise ValueError(
                f"组件 {component_id}（{component}）的属性「bindSliderId」"
                f"引用的「{bind}」不是同一张卡片里的 slider。"
            )

OPENUI_CATALOG_V2_RULES: tuple[str, ...] = (
    "只在概念有结构（流程 / 层级 / 因果 / 依赖）、代码逐行执行或数值随参数变化时"
    "才用 diagram / codeTrace / plot；纯**定义辨析**"
    "（例如“这两条定义的区别”“这个术语指什么”）"
    "优先用 comparison 或 markdown，不要硬画图。",
    (
        "只选一种主形态，三类主题与图形一一对应：流程 / 依赖用 diagram，"
        "执行轨迹用 codeTrace，曲线 / 参数变化用 plot；"
        "同一主题不要重复堆多个图形组件，需要联动时用同一张卡片里的 "
        "slider + bindSliderId。"
    ),
    "图形组件只接收结构化数据（节点与边、点坐标、代码行号）；"
    "不要生成或解析 SVG、HTML、脚本，也不要输出 data URI。"
    "后端不生成、不解析 SVG，图形由前端按数据绘制。",
    "bindSliderId 只能填**同一张卡片里** slider 组件的 id：plot 用它标出横轴当前值，"
    "codeTrace 用它选择当前步骤（联动值四舍五入后夹到 0..步骤数-1，0 就是第一个步骤）。"
    "联动值会被夹到该 slider 的 min..max；它只改本地显示，不产生提交。",
    "数值边界由你给准：slider 的 min<max 且 value 在区间内；"
    "plot 的 xMin<xMax、yMin<yMax，points 必须落在范围内；"
    "codeTrace 的 steps[].line 是 1 起的代码行号且不能超过代码行数。",
    "v1 旧卡片仍会渲染，但**新建**卡片一律用 v2 组件与属性名；属性名以本表为准。",
)


def render_openui_catalog_v2_guidance() -> str:
    """The on-demand document body: components, then the rules that shape use."""

    lines = [
        "## 交互卡 Catalog v2（与前端白名单一致；属性名以本表为准）",
        '每个 block 的形状仍是 {"id": "el_1", "component": "<类型>", "props": {...}}；'
        "capability：display 只展示，local 只改本地显示，submit 才可能产生作答记录。",
        "组件：",
    ]
    for name, spec in OPENUI_CATALOG_V2_COMPONENTS.items():
        props = json.dumps(spec["props"], ensure_ascii=False, separators=(",", ":"))
        lines.append(f"- `{name}` ({spec['capability']}): {props}")
    lines.append("约束：")
    for index, rule in enumerate(OPENUI_CATALOG_V2_RULES, start=1):
        lines.append(f"{index}. {rule}")
    return "\n".join(lines)


def publish(directory: Path) -> str:
    """Write the catalog into one run's private skill directory, and return its id.

    Written where the run's other skill bodies live, so DSH's ``skill`` tool
    serves it with no new tool, no new endpoint and no change to the prefix. The
    directory is created by the caller, which owns its mode and lifetime.
    """

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    write_private_text(
        directory / f"{SKILL_ID}.md",
        f"---\nname: {SKILL_ID}\ndescription: {SKILL_SUMMARY}\n---\n"
        f"{render_openui_catalog_v2_guidance()}\n",
    )
    return SKILL_ID


__all__ = [
    "OPENUI_CATALOG_V2_COMPONENTS",
    "OPENUI_CATALOG_V2_RULES",
    "OPENUI_CATALOG_V2_SPEC",
    "OPENUI_CATALOG_V2_VERSION",
    "OPENUI_MAX_COMPONENTS",
    "OPENUI_MAX_TEXT_LENGTH",
    "OPENUI_RESULT_STATUSES",
    "OpenUIComponentSpec",
    "OpenUIPropSpec",
    "OpenUIRecordFieldSpec",
    "SKILL_ID",
    "SKILL_SUMMARY",
    "publish",
    "render_openui_catalog_v2_guidance",
    "validate_openui_component_props",
    "validate_openui_slider_references",
]
