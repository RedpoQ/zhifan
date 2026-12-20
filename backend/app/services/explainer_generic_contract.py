"""Visualization selection and declarative scene contract for #132 / #886.

The generic explainer picks a *visualization form* from the learning goal
rather than from a knowledge topic, then answers with a restricted declarative
scene. Five forms exist and the model must pick one:

* ``process`` — a message/state sequence diagram for protocols, handshakes and
  anything whose point is who sends what to whom, with optional mode presets;
* ``trace`` — an algorithm execution trace with optional per-step array or swap
  state so the visible array matches the algorithm;
* ``relation`` — one or more y=f(x) curves with sliders and deterministic
  readouts; optional keypoints compute curve intersections at runtime;
* ``vector`` — a 2D vector with two component sliders, magnitude and atan2
  angle readouts;
* ``tree`` — a hierarchy/graph with labelled nodes and edges, laid out
  deterministically and rendered as static trusted SVG.

Every bound is enforced before the trusted templates see the data: ids are
references, indices are range-checked, unknown keys are refused, and formulas
are parsed and sampled by :mod:`app.services.explainer_generic_formula`.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.explainer_generic_contract_base import (
    DATA_KEYS,
    ENTITY_NAME_LENGTH as _ENTITY_NAME_LENGTH,
    ENTITY_SUB_LENGTH as _ENTITY_SUB_LENGTH,
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_RELATION,
    GENERIC_KIND_TRACE,
    GENERIC_KIND_TREE,
    GENERIC_KIND_VECTOR,
    GENERIC_KINDS,
    GENERIC_RUNTIME_MARKER,
    GENERIC_RUNTIME_VERSION,
    MAX_ENTITIES as _MAX_ENTITIES,
    MAX_PROCESS_MODES as _MAX_PROCESS_MODES,
    MAX_PROCESS_STATES as _MAX_PROCESS_STATES,
    MAX_PROCESS_STEPS as _MAX_PROCESS_STEPS,
    MAX_TRACE_ELEMENTS as _MAX_TRACE_ELEMENTS,
    MAX_TRACE_POINTERS as _MAX_TRACE_POINTERS,
    MAX_TRACE_STEPS as _MAX_TRACE_STEPS,
    MIN_ENTITIES as _MIN_ENTITIES,
    MIN_PROCESS_MODES as _MIN_PROCESS_MODES,
    MIN_PROCESS_STEPS as _MIN_PROCESS_STEPS,
    MIN_TRACE_ELEMENTS as _MIN_TRACE_ELEMENTS,
    MIN_TRACE_STEPS as _MIN_TRACE_STEPS,
    POINTER_ID_RE as _POINTER_ID_RE,
    PROCESS_ENTITY_ID_RE as _PROCESS_ENTITY_ID_RE,
    PROCESS_LABEL_LENGTH as _PROCESS_LABEL_LENGTH,
    PROCESS_NOTE_LENGTH as _PROCESS_NOTE_LENGTH,
    PROCESS_STATE_LENGTH as _PROCESS_STATE_LENGTH,
    SNAPSHOT_TEMPLATE_LENGTH as _SNAPSHOT_TEMPLATE_LENGTH,
    SUMMARY_LENGTH as _SUMMARY_LENGTH,
    TITLE_LENGTH as _TITLE_LENGTH,
    TRACE_ELEMENT_LENGTH as _TRACE_ELEMENT_LENGTH,
    TRACE_LABEL_LENGTH as _TRACE_LABEL_LENGTH,
    TRACE_NOTE_LENGTH as _TRACE_NOTE_LENGTH,
    TRACE_POINTER_LABEL_LENGTH as _TRACE_POINTER_LABEL_LENGTH,
    GenericContractError,
    check_keys as _check_keys,
    integer as _integer,
    mapping as _mapping,
    text as _text,
)
from app.services.explainer_generic_plot_contract import (
    parse_relation_scene,
    parse_vector_scene,
)
from app.services.explainer_generic_tree import parse_tree_scene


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
    raw: Any, entity_ids: set[str]
) -> list[dict[str, Any]]:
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
    raw: Any, entity_ids: set[str], step_count: int
) -> list[dict[str, Any]]:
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


def _parse_process_modes(
    scene: Mapping[str, Any], entity_ids: set[str]
) -> list[dict[str, Any]]:
    raw = scene.get("modes")
    if not isinstance(raw, list) or not (
        _MIN_PROCESS_MODES <= len(raw) <= _MAX_PROCESS_MODES
    ):
        raise GenericContractError("process:modes")
    modes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "process:modes")
        _check_keys(
            item,
            frozenset({"label", "steps"}),
            frozenset({"states"}),
            "process:modes",
        )
        label = _text(item.get("label"), _PROCESS_LABEL_LENGTH, "process:modes")
        if label in seen:
            raise GenericContractError("process:modes")
        seen.add(label)
        steps = _parse_process_steps(item.get("steps"), entity_ids)
        states = _parse_process_states(item.get("states"), entity_ids, len(steps))
        modes.append({"label": label, "steps": steps, "states": states})
    return modes


def _parse_process(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"entities"}),
        frozenset({"steps", "states", "modes"}),
        "process:scene",
    )
    entities = _parse_entities(scene)
    entity_ids = {entry["id"] for entry in entities}
    if "modes" in scene:
        if "steps" in scene or "states" in scene:
            raise GenericContractError("process:scene")
        modes = _parse_process_modes(scene, entity_ids)
        return {
            "kind": GENERIC_KIND_PROCESS,
            "entities": entities,
            "modes": modes,
        }
    if "steps" not in scene:
        raise GenericContractError("process:scene")
    steps = _parse_process_steps(scene.get("steps"), entity_ids)
    states = _parse_process_states(scene.get("states"), entity_ids, len(steps))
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
            frozenset(
                {
                    "note",
                    "pointers",
                    "interval",
                    "highlight",
                    "array",
                    "swap",
                }
            ),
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
        if item.get("array") is not None and item.get("swap") is not None:
            raise GenericContractError("trace:steps")
        if item.get("array") is not None:
            raw_array = item.get("array")
            if not isinstance(raw_array, list) or len(raw_array) != element_count:
                raise GenericContractError("trace:steps")
            entry["array"] = [
                _text(value, _TRACE_ELEMENT_LENGTH, "trace:steps")
                for value in raw_array
            ]
        if item.get("swap") is not None:
            raw_swap = item.get("swap")
            if not isinstance(raw_swap, list) or len(raw_swap) != 2:
                raise GenericContractError("trace:steps")
            left = _integer(raw_swap[0], "trace:steps")
            right = _integer(raw_swap[1], "trace:steps")
            if (
                not (0 <= left < element_count)
                or not (0 <= right < element_count)
                or left == right
            ):
                raise GenericContractError("trace:steps")
            entry["swap"] = [left, right]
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


def trace_step_arrays(scene: Mapping[str, Any]) -> list[list[str]]:
    """The visible array after each trace step, owned here for both renderers."""
    current = [entry["label"] for entry in scene["elements"]]
    arrays: list[list[str]] = []
    for step in scene["steps"]:
        if "array" in step:
            current = list(step["array"])
        elif "swap" in step:
            left, right = step["swap"]
            current = list(current)
            current[left], current[right] = current[right], current[left]
        arrays.append(list(current))
    return arrays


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
    elif kind == GENERIC_KIND_RELATION:
        parsed = parse_relation_scene(body)
    elif kind == GENERIC_KIND_VECTOR:
        parsed = parse_vector_scene(body)
    elif kind == GENERIC_KIND_TREE:
        parsed = parse_tree_scene(body)
    else:
        raise GenericContractError("kind")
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
    "按学习目标选择可视化形态（scene.kind 五选一），不要按知识点套固定模板："
    "内容是多角色交互、时序流程、协议（例如 DNS 解析、TCP 握手）、"
    "SQL/事务或缓存状态迁移（含可按模式切换的 JOIN/隔离级别/TTL 预设）→ process；"
    "内容是算法或程序的逐步执行过程（例如二分查找、排序指针与区间演进，"
    "可用每步 array 或 swap 声明数组变化）→ trace；"
    "内容是单条或多条 y=f(x) 函数关系，读者拖参数后曲线和读数一起变"
    "（例如 a*sin(b*x)，可用 series 声明多条带标签曲线、"
    "可选 keypoints 声明两曲线交点）→ relation；"
    "内容是平面向量或二维几何，读者拖分量滑块看箭头、模长与 atan2 夹角 → vector；"
    "内容是层级、树、图或分类结构（例如 B+ 树索引、词根词缀拆解、BFS 图）→ tree。"
    "回答只给声明式 JSON；不要写可执行脚本、外部资源或普通 HTML/CSS/JS 演示"
    "（静态自包含内联 SVG 是允许的例外，由顶层 svg 字段给出），"
    "不要给任何派生数值（曲线、读数、根、交点、模长、角度都由运行时算）。"
    "诚实边界：summaryMarkdown 只能描述 scene 里真实声明的滑块变量、步骤、角色与图形，"
    "严禁声称存在未声明的滑块、动画播放、多条曲线、图例、交点标注或侧边独立面板。"
    "已声明多条曲线、图例、交点、模式或向量时，summary 只能描述 scene 实际声明的内容；"
    "本运行时没有时间动画或拖拽，需要摆动或连续动画的场景只画可验证的静态关系并明说没有动画。"
    "process 示例（5 个实体也可以）："
    '{"kind": "process", "entities": ['
    '{"id": "client", "name": "客户端", "sub": "发起查询"}, '
    '{"id": "resolver", "name": "本地解析器"}, '
    '{"id": "root", "name": "根服务器"}, '
    '{"id": "tld", "name": ".com 服务器"}, '
    '{"id": "auth", "name": "权威服务器"}], '
    '"steps": [{"from": "client", "to": "resolver", '
    '"label": "查询 example.com", "note": "递归查询开始"}, '
    '{"from": "resolver", "to": "auth", '
    '"label": "返回解析结果", "note": "逐级查询结束"}], '
    '"states": [{"after": 1, "values": {"client": "等待应答"}}, '
    '{"after": 2, "values": {"client": "拿到结果"}}]}。'
    "process 边界：entities 2..8 个（id 字母/数字/下划线/短横线，<=16；"
    "name<=24；sub<=32）；steps 2..12 条（from/to 必须是实体 id；"
    "label<=60；note<=160）；states 可选 0..12 条（after 取 1..步骤条数；"
    "values 的键必须是实体 id；值<=20）。"
    "process 也可用可选 modes 声明 2..4 个模式预设（例如 INNER/LEFT JOIN、"
    "隔离级别或 TTL 档位），每个模式 {label, steps, states?}，"
    "label<=60 且不重复，不能与顶层 steps/states 同时出现；"
    "切换模式会重置到第 0 步，旧单 steps 形态兼容。"
    "trace 示例（二分查找）："
    '{"kind": "trace", "elements": [{"label": "1"}, {"label": "3"}, '
    '{"label": "5"}, {"label": "7"}, {"label": "9"}], '
    '"pointers": [{"id": "low", "label": "low"}, '
    '{"id": "high", "label": "high"}, {"id": "mid", "label": "mid"}], '
    '"steps": [{"label": "取中点", "note": "比较 a[mid] 与目标", '
    '"pointers": {"low": 0, "high": 4, "mid": 2}, '
    '"interval": [0, 4], "highlight": [2]}, '
    '{"label": "锁定左半", "note": "目标小于 a[mid]，区间缩小", '
    '"pointers": {"low": 0, "high": 1, "mid": 0}, '
    '"interval": [0, 1], "highlight": [0]}]}。'
    "trace 边界：elements 2..24 个（label<=12）；"
    "pointers 0..4 个（id 小写字母开头，仅小写字母/数字/下划线，<=8；label<=8）；"
    "steps 2..16 条（label<=40；note<=160；"
    "pointers 的键必须是已声明指针，值为 0..元素数-1 或 null；"
    "interval 为 [lo, hi] 且 0<=lo<=hi<元素数；highlight 为不重复下标列表；"
    "每步可选 array（长度等于 elements 的字符串数组，每个<=12）或 "
    "swap（[i,j] 两个不同下标）声明数组变化，两者不能同时出现，"
    "不声明时沿用上一步数组；每步 note 描述的状态必须与该步 array/swap、"
    "pointers/highlight 同步）。"
    "relation 示例（二元函数）："
    '{"kind": "relation", "variables": ['
    '{"id": "a", "label": "振幅", "min": -3, "max": 3, '
    '"step": 0.1, "value": 1.5}, '
    '{"id": "b", "label": "频率", "min": 0.2, "max": 3, '
    '"step": 0.1, "value": 1.2}], '
    '"plot": {"xVariable": "x", "xLabel": "x", "yLabel": "y", '
    '"expression": "a * sin(b * x) + x^2 / 8", "id": "main", "label": "合成曲线"}, '
    '"series": [{"id": "base", "label": "基准", "expression": "sin(x)"}], '
    '"keypoints": [{"id": "cross", "label": "交点", "curves": ["main", "base"]}], '
    '"readouts": [{"id": "amp", "label": "振幅", "expression": "a"}], '
    '"domain": {"xMin": -6, "xMax": 6, "yMin": -4, "yMax": 8}}。'
    "relation 边界：plot 是第一条曲线；variables 1..3 个（id 小写字母开头，"
    "仅小写字母/数字/下划线，<=6；label<=8；可选 unit<=8；"
    "min<max 且 max-min>=step；step 在 0.01..100；"
    "value 在 [min,max] 且 (value-min)/step 建议为整数，"
    "否则契约会把范围对齐到 value 所在网格；"
    "若声明范围放不下两个网格点，契约会把 min/max 向两侧外扩到相邻网格点，"
    "可能超出声明的 [min,max]；数值绝对值<=1000）；"
    "plot.xVariable 是公式里的横轴自由变量，不能与变量 id 重名，"
    "可选 xLabel/yLabel<=16；可选 plot.id（默认 main；小写字母开头，"
    "仅小写字母/数字/下划线，<=8）与 plot.label<=16；"
    "plot.expression 必须引用 plot.xVariable，且只能用已声明变量、xVariable、"
    "数字、+ - * / ^、括号与 sin/cos/sqrt/abs，公式长度<=200；"
    "可选 series 0..3 条额外曲线（每条 {id, label<=16, expression}，"
    "id 小写字母开头，仅小写字母/数字/下划线，<=8 且不与主曲线重名、不重复；"
    "expression 必须引用 xVariable，且初始取值下在 domain 内整条曲线有限）；"
    "可选 keypoints 0..2 条（{id, label<=16, curves: [idA, idB]}，"
    "id 小写字母开头，仅小写字母/数字/下划线，<=8 且不重复；"
    "curves 引用两条不同已声明曲线，交点由运行时按 domain 计算，不要写交点数值；"
    "初始取值无交点时如实显示无交点）；"
    "readouts 可选 0..4 条（id 小写字母开头，仅小写字母/数字/下划线，<=8 且不重复；"
    "label<=16；可选 unit<=8；expression 只能用已声明变量，"
    "且初始取值下必须为有限数值）；"
    "domain 的 xMin<xMax、yMin<yMax 且绝对值<=1000；"
    "初始取值下 plot 与每条 series 曲线在 domain 内整条曲线必须有限。"
    "tree 示例（B+ 树层级）："
    '{"kind": "tree", "layout": "tree", "nodes": ['
    '{"id": "root", "label": "根结点 [17|35]"}, '
    '{"id": "left", "label": "内部结点 [5|11]"}, '
    '{"id": "leaf", "label": "叶结点 1|3"}], '
    '"edges": [{"from": "root", "to": "left", "label": "≤17"}, '
    '{"from": "left", "to": "leaf", "label": "≤5"}]}。'
    "tree 边界：layout 可选 tree/flow（默认 tree）；nodes 2..12 个"
    "（id 字母/数字/下划线/短横线，<=16；label<=32；可选 group<=24）；"
    "edges 0..24 条（from/to 必须是节点 id 且不能自环或重复；可选 label<=24）；"
    "布局由代码按依赖分层计算，模型不写坐标、颜色或 SVG。"
    "vector 示例（可调分量）："
    '{"kind": "vector", "variables": ['
    '{"id": "vx", "label": "x 分量", "min": -5, "max": 5, '
    '"step": 0.5, "value": 3}, '
    '{"id": "vy", "label": "y 分量", "min": -5, "max": 5, '
    '"step": 0.5, "value": 4}], '
    '"vector": {"xVariable": "vx", "yVariable": "vy", "angleUnit": "deg"}, '
    '"domain": {"xMin": -6, "xMax": 6, "yMin": -6, "yMax": 6}}。'
    "vector 边界：variables 恰好 2 个（同一套滑块边界：id 小写字母开头，"
    "仅小写字母/数字/下划线，<=6；label<=8；可选 unit<=8；"
    "min<max 且 max-min>=step；step 在 0.01..100；value 在 [min,max]；"
    "数值绝对值<=1000）；"
    "vector.xVariable/yVariable 分别引用两个不同变量；"
    "angleUnit 可选 deg/rad（默认 deg）；domain 必须包含原点；"
    "运行时只显示二维坐标轴、向量箭头与分量辅助线、模长与 atan2 夹角读数，"
    "没有拖拽、动画或额外读数。"
)
