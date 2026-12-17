"""Visualization selection and declarative scene contract for #132.

The generic explainer picks a *visualization form* from the learning goal
rather than from a knowledge topic, then answers with a restricted declarative
scene. Three forms exist and the model must pick one:

* ``process`` — a message/state sequence diagram for protocols, handshakes and
  anything whose point is who sends what to whom; 2..8 entities, so a five-party
  DNS resolution is inside this contract while the legacy ``mechanism`` demo
  keeps its own 2..4 bound;
* ``trace`` — an algorithm execution trace: an array of elements, named pointers
  (``low``/``high``/``mid``) and per-step pointer positions, interval and
  highlighted cells; the reader pages through the steps and sees the pointers
  move;
* ``relation`` — a multivariate relation: sliders for declared variables, a
  formula DSL expression plotted over an x domain, and deterministic readout
  expressions recomputed from the same formula evaluator.

Every bound is enforced here before the trusted templates see the data: ids are
references, indices are range-checked, unknown keys are refused (so a model
cannot smuggle a precomputed derivative, curve or readout value in), and a
relation formula is parsed and sampled with
:mod:`app.services.explainer_generic_formula`. This module owns the shape only;
it imports nothing from the explainer service or storage.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from app.services.explainer_generic_formula import (
    RELATION_SAMPLES,
    FormulaError,
    parse_formula,
)

GENERIC_RUNTIME_MARKER = "zhifan-generic-explainer"
GENERIC_RUNTIME_VERSION = 1

GENERIC_KIND_PROCESS = "process"
GENERIC_KIND_TRACE = "trace"
GENERIC_KIND_RELATION = "relation"
GENERIC_KINDS = (
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_TRACE,
    GENERIC_KIND_RELATION,
)

DATA_KEYS = frozenset(
    {
        "runtime",
        "runtimeVersion",
        "kind",
        "title",
        "summary",
        "snapshotTemplate",
        "scene",
    }
)

_PROCESS_ENTITY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
_POINTER_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")
_VARIABLE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,5}$")
_READOUT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")

_MIN_ENTITIES = 2
_MAX_ENTITIES = 8
_MIN_PROCESS_STEPS = 2
_MAX_PROCESS_STEPS = 12
_MAX_PROCESS_STATES = 12
_ENTITY_NAME_LENGTH = 24
_ENTITY_SUB_LENGTH = 32
_PROCESS_LABEL_LENGTH = 60
_PROCESS_NOTE_LENGTH = 160
_PROCESS_STATE_LENGTH = 20

_MIN_TRACE_ELEMENTS = 2
_MAX_TRACE_ELEMENTS = 24
_MAX_TRACE_POINTERS = 4
_MIN_TRACE_STEPS = 2
_MAX_TRACE_STEPS = 16
_TRACE_ELEMENT_LENGTH = 12
_TRACE_POINTER_LABEL_LENGTH = 8
_TRACE_LABEL_LENGTH = 40
_TRACE_NOTE_LENGTH = 160

_MIN_RELATION_VARIABLES = 1
_MAX_RELATION_VARIABLES = 3
_MAX_RELATION_READOUTS = 4
_VARIABLE_LABEL_LENGTH = 8
_READOUT_LABEL_LENGTH = 16
_MAGNITUDE_LIMIT = 1000.0
_MIN_VARIABLE_STEP = 0.01
_MAX_VARIABLE_STEP = 100.0
_TITLE_LENGTH = 200
_SUMMARY_LENGTH = 4000
_SNAPSHOT_TEMPLATE_LENGTH = 200


class GenericContractError(ValueError):
    """A scene or data node outside the contract, with a stable reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _text(value: Any, limit: int, code: str) -> str:
    if not isinstance(value, str):
        raise GenericContractError(code)
    text = value.strip()
    if not text or len(text) > limit:
        raise GenericContractError(code)
    return text


def _optional_text(value: Any, limit: int, code: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise GenericContractError(code)
    text = value.strip()
    if not text:
        return None
    if len(text) > limit:
        raise GenericContractError(code)
    return text


def _number(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GenericContractError(code)
    number = float(value)
    if not math.isfinite(number) or abs(number) > _MAGNITUDE_LIMIT:
        raise GenericContractError(code)
    return number


def _integer(value: Any, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GenericContractError(code)
    return value


def _mapping(value: Any, code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GenericContractError(code)
    return value


def _check_keys(
    value: Mapping[str, Any],
    required: frozenset[str],
    optional: frozenset[str],
    code: str,
) -> None:
    keys = frozenset(value)
    if not required <= keys or keys - required - optional:
        raise GenericContractError(code)


def _parse_entities(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = scene.get("entities")
    if not isinstance(raw, list) or not (_MIN_ENTITIES <= len(raw) <= _MAX_ENTITIES):
        raise GenericContractError("process:entities")
    entities: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "process:entities")
        _check_keys(
            item, frozenset({"id", "name"}), frozenset({"sub"}), "process:entities"
        )
        entity_id = item.get("id")
        if not isinstance(entity_id, str) or not _PROCESS_ENTITY_ID_RE.match(entity_id):
            raise GenericContractError("process:entities")
        if entity_id in seen:
            raise GenericContractError("process:entities")
        seen.add(entity_id)
        entry: dict[str, Any] = {
            "id": entity_id,
            "name": _text(item.get("name"), _ENTITY_NAME_LENGTH, "process:entities"),
        }
        if item.get("sub") is not None:
            entry["sub"] = _text(
                item.get("sub"), _ENTITY_SUB_LENGTH, "process:entities"
            )
        entities.append(entry)
    return entities


def _parse_process_steps(
    scene: Mapping[str, Any], entity_ids: set[str]
) -> list[dict[str, Any]]:
    raw = scene.get("steps")
    if not isinstance(raw, list) or not (
        _MIN_PROCESS_STEPS <= len(raw) <= _MAX_PROCESS_STEPS
    ):
        raise GenericContractError("process:steps")
    steps: list[dict[str, Any]] = []
    for item in raw:
        item = _mapping(item, "process:steps")
        _check_keys(
            item,
            frozenset({"from", "to", "label"}),
            frozenset({"note"}),
            "process:steps",
        )
        sender = item.get("from")
        recipient = item.get("to")
        if sender not in entity_ids or recipient not in entity_ids:
            raise GenericContractError("process:steps")
        entry: dict[str, Any] = {
            "from": sender,
            "to": recipient,
            "label": _text(item.get("label"), _PROCESS_LABEL_LENGTH, "process:steps"),
        }
        if item.get("note") is not None:
            entry["note"] = _text(
                item.get("note"), _PROCESS_NOTE_LENGTH, "process:steps"
            )
        steps.append(entry)
    return steps


def _parse_process_states(
    scene: Mapping[str, Any], entity_ids: set[str], step_count: int
) -> list[dict[str, Any]]:
    raw = scene.get("states")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_PROCESS_STATES:
        raise GenericContractError("process:states")
    states: list[dict[str, Any]] = []
    for item in raw:
        item = _mapping(item, "process:states")
        _check_keys(
            item, frozenset({"after", "values"}), frozenset(), "process:states"
        )
        after = _integer(item.get("after"), "process:states")
        if not (1 <= after <= step_count):
            raise GenericContractError("process:states")
        values = _mapping(item.get("values"), "process:states")
        if not values:
            raise GenericContractError("process:states")
        clean: dict[str, str] = {}
        for key, value in values.items():
            if key not in entity_ids:
                raise GenericContractError("process:states")
            clean[key] = _text(value, _PROCESS_STATE_LENGTH, "process:states")
        states.append({"after": after, "values": clean})
    states.sort(key=lambda entry: entry["after"])
    return states


def _parse_process(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"entities", "steps"}),
        frozenset({"states"}),
        "process:scene",
    )
    entities = _parse_entities(scene)
    entity_ids = {entry["id"] for entry in entities}
    steps = _parse_process_steps(scene, entity_ids)
    states = _parse_process_states(scene, entity_ids, len(steps))
    return {
        "kind": GENERIC_KIND_PROCESS,
        "entities": entities,
        "steps": steps,
        "states": states,
    }


def _parse_trace_elements(scene: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = scene.get("elements")
    if not isinstance(raw, list) or not (
        _MIN_TRACE_ELEMENTS <= len(raw) <= _MAX_TRACE_ELEMENTS
    ):
        raise GenericContractError("trace:elements")
    elements: list[dict[str, str]] = []
    for item in raw:
        item = _mapping(item, "trace:elements")
        _check_keys(item, frozenset({"label"}), frozenset(), "trace:elements")
        elements.append(
            {"label": _text(item.get("label"), _TRACE_ELEMENT_LENGTH, "trace:elements")}
        )
    return elements


def _parse_trace_pointers(scene: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = scene.get("pointers")
    if not isinstance(raw, list) or len(raw) > _MAX_TRACE_POINTERS:
        raise GenericContractError("trace:pointers")
    pointers: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "trace:pointers")
        _check_keys(item, frozenset({"id", "label"}), frozenset(), "trace:pointers")
        pointer_id = item.get("id")
        if not isinstance(pointer_id, str) or not _POINTER_ID_RE.match(pointer_id):
            raise GenericContractError("trace:pointers")
        if pointer_id in seen:
            raise GenericContractError("trace:pointers")
        seen.add(pointer_id)
        pointers.append(
            {
                "id": pointer_id,
                "label": _text(
                    item.get("label"), _TRACE_POINTER_LABEL_LENGTH, "trace:pointers"
                ),
            }
        )
    return pointers


def _parse_trace_steps(
    scene: Mapping[str, Any], element_count: int, pointer_ids: set[str]
) -> list[dict[str, Any]]:
    raw = scene.get("steps")
    if not isinstance(raw, list) or not (
        _MIN_TRACE_STEPS <= len(raw) <= _MAX_TRACE_STEPS
    ):
        raise GenericContractError("trace:steps")
    steps: list[dict[str, Any]] = []
    for item in raw:
        item = _mapping(item, "trace:steps")
        _check_keys(
            item,
            frozenset({"label"}),
            frozenset({"note", "pointers", "interval", "highlight"}),
            "trace:steps",
        )
        entry: dict[str, Any] = {
            "label": _text(item.get("label"), _TRACE_LABEL_LENGTH, "trace:steps")
        }
        if item.get("note") is not None:
            entry["note"] = _text(item.get("note"), _TRACE_NOTE_LENGTH, "trace:steps")
        if item.get("pointers") is not None:
            raw_pointers = _mapping(item.get("pointers"), "trace:steps")
            clean_pointers: dict[str, int | None] = {}
            for key, value in raw_pointers.items():
                if key not in pointer_ids:
                    raise GenericContractError("trace:steps")
                if value is None:
                    clean_pointers[key] = None
                    continue
                position = _integer(value, "trace:steps")
                if not (0 <= position < element_count):
                    raise GenericContractError("trace:steps")
                clean_pointers[key] = position
            entry["pointers"] = clean_pointers
        if item.get("interval") is not None:
            raw_interval = item.get("interval")
            if not isinstance(raw_interval, list) or len(raw_interval) != 2:
                raise GenericContractError("trace:steps")
            low = _integer(raw_interval[0], "trace:steps")
            high = _integer(raw_interval[1], "trace:steps")
            if not (0 <= low <= high < element_count):
                raise GenericContractError("trace:steps")
            entry["interval"] = [low, high]
        if item.get("highlight") is not None:
            raw_highlight = item.get("highlight")
            if (
                not isinstance(raw_highlight, list)
                or len(raw_highlight) > element_count
            ):
                raise GenericContractError("trace:steps")
            seen_highlight: set[int] = set()
            for value in raw_highlight:
                index = _integer(value, "trace:steps")
                if not (0 <= index < element_count) or index in seen_highlight:
                    raise GenericContractError("trace:steps")
                seen_highlight.add(index)
            entry["highlight"] = sorted(seen_highlight)
        steps.append(entry)
    return steps


def _parse_trace(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"elements", "pointers", "steps"}),
        frozenset(),
        "trace:scene",
    )
    elements = _parse_trace_elements(scene)
    pointers = _parse_trace_pointers(scene)
    pointer_ids = {entry["id"] for entry in pointers}
    steps = _parse_trace_steps(scene, len(elements), pointer_ids)
    return {
        "kind": GENERIC_KIND_TRACE,
        "elements": elements,
        "pointers": pointers,
        "steps": steps,
    }


def _align_slider_bounds(
    low: float, high: float, step: float, value: float
) -> tuple[float, float]:
    offset = (value - low) / step
    span = (high - value) / step
    offset_aligned = abs(offset - round(offset)) <= 1e-9
    span_aligned = abs(span - round(span)) <= 1e-9
    if offset_aligned and span_aligned:
        return low, high
    below = math.floor(offset + 1e-9)
    above = math.floor(span + 1e-9)
    aligned_low = low if offset_aligned else round(value - below * step, 10)
    aligned_high = high if span_aligned else round(value + above * step, 10)
    if (
        aligned_low < aligned_high
        and aligned_high - aligned_low >= step - 1e-9
        and aligned_low <= value <= aligned_high
    ):
        return aligned_low, aligned_high
    below = math.ceil((value - low) / step - 1e-9)
    above = math.ceil((high - value) / step - 1e-9)
    return round(value - below * step, 10), round(value + above * step, 10)


def _parse_relation_variables(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = scene.get("variables")
    if not isinstance(raw, list) or not (
        _MIN_RELATION_VARIABLES <= len(raw) <= _MAX_RELATION_VARIABLES
    ):
        raise GenericContractError("relation:variables")
    variables: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "relation:variables")
        _check_keys(
            item,
            frozenset({"id", "label", "min", "max", "step", "value"}),
            frozenset({"unit"}),
            "relation:variables",
        )
        variable_id = item.get("id")
        if not isinstance(variable_id, str) or not _VARIABLE_ID_RE.match(variable_id):
            raise GenericContractError("relation:variables")
        if variable_id in seen:
            raise GenericContractError("relation:variables")
        seen.add(variable_id)
        label = _text(
            item.get("label"), _VARIABLE_LABEL_LENGTH, "relation:variables"
        )
        low = _number(item.get("min"), "relation:variables")
        high = _number(item.get("max"), "relation:variables")
        step = _number(item.get("step"), "relation:variables")
        value = _number(item.get("value"), "relation:variables")
        if not (low < high) or high - low < step:
            raise GenericContractError("relation:variables")
        if not (_MIN_VARIABLE_STEP <= step <= _MAX_VARIABLE_STEP):
            raise GenericContractError("relation:variables")
        if not (low <= value <= high):
            raise GenericContractError("relation:variables")
        low, high = _align_slider_bounds(low, high, step, value)
        entry: dict[str, Any] = {
            "id": variable_id,
            "label": label,
            "min": low,
            "max": high,
            "step": step,
            "value": value,
        }
        unit = _optional_text(item.get("unit"), 8, "relation:variables")
        if unit:
            entry["unit"] = unit
        variables.append(entry)
    return variables


def _parse_relation_domain(scene: Mapping[str, Any]) -> dict[str, float]:
    raw = scene.get("domain")
    raw = _mapping(raw, "relation:domain")
    _check_keys(
        raw,
        frozenset({"xMin", "xMax", "yMin", "yMax"}),
        frozenset(),
        "relation:domain",
    )
    domain = {key: _number(raw.get(key), "relation:domain") for key in raw}
    if not (domain["xMin"] < domain["xMax"]) or not (domain["yMin"] < domain["yMax"]):
        raise GenericContractError("relation:domain")
    return {
        "xMin": domain["xMin"],
        "xMax": domain["xMax"],
        "yMin": domain["yMin"],
        "yMax": domain["yMax"],
    }


def _parse_relation_plot(
    scene: Mapping[str, Any], variable_ids: set[str]
) -> dict[str, str]:
    raw = _mapping(scene.get("plot"), "relation:plot")
    _check_keys(
        raw,
        frozenset({"xVariable", "expression"}),
        frozenset({"xLabel", "yLabel"}),
        "relation:plot",
    )
    x_variable = raw.get("xVariable")
    if (
        not isinstance(x_variable, str)
        or not _VARIABLE_ID_RE.match(x_variable)
        or x_variable in variable_ids
    ):
        raise GenericContractError("relation:plot")
    expression = raw.get("expression")
    try:
        formula = parse_formula(expression, variable_ids | {x_variable})
    except FormulaError as exc:
        raise GenericContractError("relation:plot") from exc
    if x_variable not in formula.names:
        raise GenericContractError("relation:plot")
    plot: dict[str, str] = {
        "xVariable": x_variable,
        "expression": formula.expression,
    }
    x_label = _optional_text(raw.get("xLabel"), 16, "relation:plot")
    if x_label:
        plot["xLabel"] = x_label
    y_label = _optional_text(raw.get("yLabel"), 16, "relation:plot")
    if y_label:
        plot["yLabel"] = y_label
    return plot


def _parse_relation_readouts(
    scene: Mapping[str, Any],
    variable_ids: set[str],
    initial_values: Mapping[str, float],
) -> list[dict[str, str]]:
    raw = scene.get("readouts")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_RELATION_READOUTS:
        raise GenericContractError("relation:readouts")
    readouts: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "relation:readouts")
        _check_keys(
            item,
            frozenset({"id", "label", "expression"}),
            frozenset({"unit"}),
            "relation:readouts",
        )
        readout_id = item.get("id")
        if not isinstance(readout_id, str) or not _READOUT_ID_RE.match(readout_id):
            raise GenericContractError("relation:readouts")
        if readout_id in seen:
            raise GenericContractError("relation:readouts")
        seen.add(readout_id)
        label = _text(item.get("label"), _READOUT_LABEL_LENGTH, "relation:readouts")
        expression = item.get("expression")
        try:
            formula = parse_formula(expression, variable_ids)
        except FormulaError as exc:
            raise GenericContractError("relation:readouts") from exc
        try:
            formula.evaluate(initial_values)
        except FormulaError as exc:
            raise GenericContractError("relation:readouts") from exc
        entry: dict[str, str] = {
            "id": readout_id,
            "label": label,
            "expression": formula.expression,
        }
        unit = _optional_text(item.get("unit"), 8, "relation:readouts")
        if unit:
            entry["unit"] = unit
        readouts.append(entry)
    return readouts


def _validate_relation_samples(
    plot: Mapping[str, str],
    initial_values: Mapping[str, float],
    domain: Mapping[str, float],
) -> None:
    try:
        formula = parse_formula(
            plot["expression"], set(initial_values) | {plot["xVariable"]}
        )
    except FormulaError as exc:
        raise GenericContractError("relation:plot") from exc
    for index in range(RELATION_SAMPLES + 1):
        ratio = index / RELATION_SAMPLES
        x = domain["xMin"] + (domain["xMax"] - domain["xMin"]) * ratio
        scope = {**initial_values, plot["xVariable"]: x}
        try:
            formula.evaluate(scope)
        except FormulaError as exc:
            raise GenericContractError("relation:plot") from exc


def _parse_relation(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"variables", "plot", "domain"}),
        frozenset({"readouts"}),
        "relation:scene",
    )
    variables = _parse_relation_variables(scene)
    variable_ids = {entry["id"] for entry in variables}
    initial_values = {entry["id"]: entry["value"] for entry in variables}
    domain = _parse_relation_domain(scene)
    plot = _parse_relation_plot(scene, variable_ids)
    readouts = _parse_relation_readouts(scene, variable_ids, initial_values)
    _validate_relation_samples(plot, initial_values, domain)
    return {
        "kind": GENERIC_KIND_RELATION,
        "variables": variables,
        "plot": plot,
        "readouts": readouts,
        "domain": domain,
    }


def parse_generic_scene(kind: Any, scene: Any) -> dict[str, Any]:
    """The canonical scene for ``kind``, or ``GenericContractError``."""
    if kind not in GENERIC_KINDS:
        raise GenericContractError("kind")
    mapping = _mapping(scene, "scene")
    if "kind" in mapping and mapping.get("kind") != kind:
        raise GenericContractError("kind")
    body = {key: value for key, value in mapping.items() if key != "kind"}
    if kind == GENERIC_KIND_PROCESS:
        parsed = _parse_process(body)
    elif kind == GENERIC_KIND_TRACE:
        parsed = _parse_trace(body)
    else:
        parsed = _parse_relation(body)
    return parsed


def validate_generic_data(data: Any) -> dict[str, Any]:
    """Second gate: a stored generic ``explainer-data`` node must still parse."""
    if not isinstance(data, Mapping):
        raise GenericContractError("data")
    _check_keys(data, DATA_KEYS, frozenset(), "data")
    if data.get("runtime") != GENERIC_RUNTIME_MARKER:
        raise GenericContractError("runtime")
    version = data.get("runtimeVersion")
    if isinstance(version, bool) or version != GENERIC_RUNTIME_VERSION:
        raise GenericContractError("runtimeVersion")
    kind = data.get("kind")
    if kind not in GENERIC_KINDS:
        raise GenericContractError("kind")
    scene = parse_generic_scene(kind, data.get("scene"))
    return {
        "runtime": GENERIC_RUNTIME_MARKER,
        "runtimeVersion": GENERIC_RUNTIME_VERSION,
        "kind": kind,
        "title": _text(data.get("title"), _TITLE_LENGTH, "title"),
        "summary": _text(data.get("summary"), _SUMMARY_LENGTH, "summary"),
        "snapshotTemplate": _text(
            data.get("snapshotTemplate"), _SNAPSHOT_TEMPLATE_LENGTH, "snapshotTemplate"
        ),
        "scene": scene,
    }


GENERIC_CONTRACT_PROMPT = (
    "按学习目标选择可视化形态（scene.kind 三选一），不要按知识点套固定模板："
    "内容是多角色交互、时序流程、协议（例如 DNS 解析、TCP 握手）、"
    "SQL/事务或缓存状态迁移→ process；"
    "内容是算法或程序的逐步执行过程（例如二分查找、排序指针与区间演进）→ trace；"
    "内容是单条 y=f(x) 函数关系，读者拖参数后曲线和读数一起变"
    "（例如 a*sin(b*x)）→ relation。"
    "回答只给声明式 JSON，不要写 HTML/CSS/JS，"
    "不要给任何派生数值（曲线、读数、根、顶点都由运行时算）。"
    "诚实边界：summaryMarkdown 只能描述 scene 里真实声明的滑块变量、步骤、角色与图形，"
    "严禁声称存在未声明的滑块、动画播放、多条曲线、图例、交点标注或侧边独立面板。"
    "process 示例（5 个实体也可以）："
    '{"kind": "process", "entities": ['
    '{"id": "client", "name": "客户端", "sub": "发起查询"}, '
    '{"id": "resolver", "name": "本地解析器"}, '
    '{"id": "root", "name": "根服务器"}, '
    '{"id": "tld", "name": ".com 服务器"}, '
    '{"id": "auth", "name": "权威服务器"}], '
    '"steps": [{"from": "client", "to": "resolver", '
    '"label": "查询 example.com", "note": "递归查询开始"}], '
    '"states": [{"after": 1, "values": {"client": "等待应答"}}]}。'
    "process 边界：entities 2..8 个（id 字母/数字/下划线/短横线，<=16；"
    "name<=24；sub<=32）；steps 2..12 条（from/to 必须是实体 id；"
    "label<=60；note<=160）；states 可选 0..12 条（after 取 1..步骤条数；"
    "values 的键必须是实体 id；值<=20）。"
    "trace 示例（二分查找）："
    '{"kind": "trace", "elements": [{"label": "1"}, {"label": "3"}, '
    '{"label": "5"}, {"label": "7"}, {"label": "9"}], '
    '"pointers": [{"id": "low", "label": "low"}, '
    '{"id": "high", "label": "high"}, {"id": "mid", "label": "mid"}], '
    '"steps": [{"label": "取中点", "note": "比较 a[mid] 与目标", '
    '"pointers": {"low": 0, "high": 4, "mid": 2}, '
    '"interval": [0, 4], "highlight": [2]}]}。'
    "trace 边界：elements 2..24 个（label<=12）；"
    "pointers 0..4 个（id 小写字母开头，<=8；label<=8）；"
    "steps 2..16 条（label<=40；note<=160；"
    "pointers 的键必须是已声明指针，值为 0..元素数-1 或 null；"
    "interval 为 [lo, hi] 且 0<=lo<=hi<元素数；highlight 为不重复下标列表；"
    "每步 note 描述的状态必须与该步 pointers/highlight 同步）。"
    "relation 示例（二元函数）："
    '{"kind": "relation", "variables": ['
    '{"id": "a", "label": "振幅", "min": -3, "max": 3, '
    '"step": 0.1, "value": 1.5}, '
    '{"id": "b", "label": "频率", "min": 0.2, "max": 3, '
    '"step": 0.1, "value": 1.2}], '
    '"plot": {"xVariable": "x", "xLabel": "x", "yLabel": "y", '
    '"expression": "a * sin(b * x) + x^2 / 8"}, '
    '"readouts": [{"id": "amp", "label": "振幅", "expression": "a"}], '
    '"domain": {"xMin": -6, "xMax": 6, "yMin": -4, "yMax": 8}}。'
    "relation 边界：仅支持单条曲线；variables 1..3 个（id 小写字母开头，<=6；"
    "label<=8；可选 unit<=8；min<max 且 max-min>=step；step 在 0.01..100；"
    "value 在 [min,max] 且 (value-min)/step 建议为整数，"
    "否则契约会把范围对齐到 value 所在网格；"
    "数值绝对值<=1000）；"
    "plot.xVariable 是公式里的横轴自由变量，不能与变量 id 重名，"
    "可选 xLabel/yLabel<=16；"
    "expression 只能用已声明变量、xVariable、数字、+ - * / ^、"
    "括号与 "
    "sin/cos/sqrt/abs；readouts 可选 0..4 条（id 小写字母开头，<=8；"
    "label<=16；可选 unit<=8；expression 只能用已声明变量）；"
    "domain 的 xMin<xMax、yMin<yMax 且绝对值<=1000；初始取值下整条曲线必须有限。"
)
