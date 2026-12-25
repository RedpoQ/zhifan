"""Boundary statuses and safe degradation for offline DC circuit prototypes (#1091).

This module is a pure offline service with no persisted state and no product
route. It evaluates an existing ``circuit-static/v1`` or ``circuit-static/v2``
payload and returns either the unchanged valid presentation from the owning
prototype or a deterministic degraded result:

* ``invalid`` covers closed-set boundary input refusals such as open branches,
  ideal shorts, zero or negative resistance, out-of-range values, non-finite
  numbers and other contract violations.
* ``unknown`` covers structurally admissible networks whose readings are not
  unique: floating nodes, disconnected islands, conflicting or redundant ideal
  voltage sources and singular equations.
* A degraded result never fabricates node potentials, currents, voltage drops or
  power. It exposes the status, a stable reason code, plain-text guidance and
  repair steps, and a static status card passed through
  ``explainer_svg_visualization.validate_inline_svg`` that contains no circuit
  readings.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.services import (
    circuit_network,
    circuit_network_presentation,
    circuit_static,
)
from app.services.circuit_static import CircuitContractError
from app.services.explainer_svg_visualization import validate_inline_svg

RESULT_SCHEMA = "circuit-boundary-result/v1"
STATUS_VALID = "valid"
STATUS_INVALID = "invalid"
STATUS_UNKNOWN = "unknown"
STATUSES = frozenset({STATUS_VALID, STATUS_INVALID, STATUS_UNKNOWN})

REASON_OPEN_CIRCUIT = "OPEN_CIRCUIT"
REASON_IDEAL_SHORT = "IDEAL_SHORT"
REASON_ZERO_RESISTANCE = "ZERO_RESISTANCE"
REASON_NEGATIVE_RESISTANCE = "NEGATIVE_RESISTANCE"
REASON_RESISTANCE_OUT_OF_RANGE = "RESISTANCE_OUT_OF_RANGE"
REASON_ZERO_VOLTAGE = "ZERO_VOLTAGE"
REASON_NEGATIVE_VOLTAGE = "NEGATIVE_VOLTAGE"
REASON_VOLTAGE_OUT_OF_RANGE = "VOLTAGE_OUT_OF_RANGE"
REASON_NON_FINITE_VALUE = "NON_FINITE_VALUE"
REASON_FLOATING_NODE = "FLOATING_NODE"
REASON_DISCONNECTED_NETWORK = "DISCONNECTED_NETWORK"
REASON_CONFLICTING_IDEAL_SOURCES = "CONFLICTING_IDEAL_SOURCES"
REASON_REDUNDANT_IDEAL_SOURCES = "REDUNDANT_IDEAL_SOURCES"
REASON_SINGULAR_NETWORK = "SINGULAR_NETWORK"
REASON_CONTRACT_VIOLATION = "CONTRACT_VIOLATION"

REASON_CODES = frozenset(
    {
        REASON_OPEN_CIRCUIT,
        REASON_IDEAL_SHORT,
        REASON_ZERO_RESISTANCE,
        REASON_NEGATIVE_RESISTANCE,
        REASON_RESISTANCE_OUT_OF_RANGE,
        REASON_ZERO_VOLTAGE,
        REASON_NEGATIVE_VOLTAGE,
        REASON_VOLTAGE_OUT_OF_RANGE,
        REASON_NON_FINITE_VALUE,
        REASON_FLOATING_NODE,
        REASON_DISCONNECTED_NETWORK,
        REASON_CONFLICTING_IDEAL_SOURCES,
        REASON_REDUNDANT_IDEAL_SOURCES,
        REASON_SINGULAR_NETWORK,
        REASON_CONTRACT_VIOLATION,
    }
)

_VALIDATOR = "explainer_svg_visualization.validate_inline_svg"
_OPEN_RESISTANCE_WORDS = frozenset({"open", "inf", "infinity"})
_SOURCE_TOLERANCE = 1e-9
_BOUNDARY_CONTRACT_CODES = frozenset(
    {
        "INVALID_RESISTANCE",
        "INVALID_VOLTAGE",
        "RESISTOR_ENDPOINTS_SAME",
        "SOURCE_ENDPOINTS_SAME",
    }
)

_REASON_MESSAGES = {
    REASON_OPEN_CIRCUIT: "存在开路支路（缺少有限阻值或声明为开路），无法给出有限读数。",
    REASON_IDEAL_SHORT: (
        "存在理想短路边界（支路两端重合或等效零阻短路），无法给出可求解读数。"
    ),
    REASON_ZERO_RESISTANCE: "存在零阻支路，无法给出有限读数。",
    REASON_NEGATIVE_RESISTANCE: "存在负值电阻，超出无源电阻的取值范围。",
    REASON_RESISTANCE_OUT_OF_RANGE: "电阻阻值超出声明范围，无法给出可信读数。",
    REASON_ZERO_VOLTAGE: "理想电压源电压为零，无法构成有效电压约束。",
    REASON_NEGATIVE_VOLTAGE: "理想电压源电压为负值，超出声明取值范围。",
    REASON_VOLTAGE_OUT_OF_RANGE: "理想电压源电压超出声明范围，无法给出可信读数。",
    REASON_NON_FINITE_VALUE: "存在非有限数值，无法求解或呈现读数。",
    REASON_FLOATING_NODE: "存在未接入任何支路的悬空节点，节点电势不唯一。",
    REASON_DISCONNECTED_NETWORK: "网络存在未与参考节点连通的子网络，节点电势不唯一。",
    REASON_CONFLICTING_IDEAL_SOURCES: "存在电压值冲突的理想电压源约束，网络无一致解。",
    REASON_REDUNDANT_IDEAL_SOURCES: "存在冗余理想电压源约束，支路电流不唯一。",
    REASON_SINGULAR_NETWORK: "网络方程奇异，无法得到唯一解。",
    REASON_CONTRACT_VIOLATION: "载荷不符合既有闭集契约，无法安全求解。",
}

_STEP_GUIDES = {
    REASON_OPEN_CIRCUIT: (
        "检查标为开路或缺少阻值的支路，确认它是否应接入闭合回路。",
        "若支路需要参与求解，请补充有限正阻值；若本意为断开，请明确按开路处理。",
    ),
    REASON_IDEAL_SHORT: (
        "检查两端重合的电压源或电阻支路，确认是否误把同一节点连到自身。",
        "若需要短路边界，请单独标注并按不安全边界拒绝，不要当作可求解网络。",
    ),
    REASON_ZERO_RESISTANCE: (
        "检查电阻支路阻值，替换为零以外的有限正阻值。",
        "若该支路本意为理想导线，请改用明确的理想短路边界说明。",
    ),
    REASON_NEGATIVE_RESISTANCE: (
        "检查电阻支路阻值符号，无源电阻必须为有限正值。",
        "若需要受控源或负阻模型，请使用受支持的新契约而不是复用无源电阻。",
    ),
    REASON_RESISTANCE_OUT_OF_RANGE: (
        "检查电阻阻值是否超出声明范围。",
        "调整到允许范围内的有限正阻值后重新求解。",
    ),
    REASON_ZERO_VOLTAGE: (
        "检查理想电压源电压值，零电压无法构成有效电压约束。",
        "改为有效的正电压值，或移除该电源支路。",
    ),
    REASON_NEGATIVE_VOLTAGE: (
        "检查理想电压源电压符号，声明契约只接受正电压值。",
        "交换正负端节点或改为正电压值后重新求解。",
    ),
    REASON_VOLTAGE_OUT_OF_RANGE: (
        "检查理想电压源电压是否超出声明范围。",
        "调整到允许范围内的正电压值后重新求解。",
    ),
    REASON_NON_FINITE_VALUE: (
        "检查是否存在非有限数值输入，例如非数字或无穷值。",
        "改为有限数值后重新求解。",
    ),
    REASON_FLOATING_NODE: (
        "检查是否有声明节点未接入任何电压源或电阻支路。",
        "为悬空节点补充支路，或从节点列表中移除该未使用节点。",
    ),
    REASON_DISCONNECTED_NETWORK: (
        "检查网络是否存在未与参考节点连通的独立子网络。",
        "补充连通支路或调整参考节点，使全部节点处于同一连通网络。",
    ),
    REASON_CONFLICTING_IDEAL_SOURCES: (
        "检查理想电压源是否在同一对节点或闭合源回路中给出互相矛盾的电压。",
        "调整电源电压或移除冲突电源，使所有理想源约束一致。",
    ),
    REASON_REDUNDANT_IDEAL_SOURCES: (
        "检查是否存在并联或成环的冗余理想电压源约束。",
        "移除冗余电源或为每个电源补充可唯一确定电流的支路。",
    ),
    REASON_SINGULAR_NETWORK: (
        "检查网络方程是否奇异或缺少唯一解。",
        "补充参考节点连通支路并消除冲突约束后重新求解。",
    ),
    REASON_CONTRACT_VIOLATION: (
        "按既有电路载荷契约补齐必要字段并移除未知字段。",
        "确认 schema 与字段类型正确后重新求解。",
    ),
}


@dataclass(frozen=True)
class _BoundaryFinding:
    status: str
    reason_code: str
    detail_code: str | None
    detail_message: str | None = None


def _scan_resistor_value(
    value: Any, *, min_value: float, max_value: float
) -> _BoundaryFinding | None:
    if value is None:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_OPEN_CIRCUIT, "INVALID_RESISTANCE"
        )
    if isinstance(value, str):
        if value.strip().lower() in _OPEN_RESISTANCE_WORDS:
            return _BoundaryFinding(
                STATUS_INVALID, REASON_OPEN_CIRCUIT, "INVALID_RESISTANCE"
            )
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if math.isnan(number):
        return _BoundaryFinding(
            STATUS_INVALID, REASON_NON_FINITE_VALUE, "INVALID_RESISTANCE"
        )
    if math.isinf(number):
        reason = REASON_OPEN_CIRCUIT if number > 0 else REASON_NEGATIVE_RESISTANCE
        return _BoundaryFinding(STATUS_INVALID, reason, "INVALID_RESISTANCE")
    if number == 0:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_ZERO_RESISTANCE, "INVALID_RESISTANCE"
        )
    if number < 0:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_NEGATIVE_RESISTANCE, "INVALID_RESISTANCE"
        )
    if number < min_value or number > max_value:
        return _BoundaryFinding(
            STATUS_INVALID,
            REASON_RESISTANCE_OUT_OF_RANGE,
            "INVALID_RESISTANCE",
        )
    return None


def _scan_source_voltage(
    value: Any, *, max_voltage: float
) -> _BoundaryFinding | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        return _BoundaryFinding(
            STATUS_INVALID, REASON_NON_FINITE_VALUE, "INVALID_VOLTAGE"
        )
    if number == 0:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_ZERO_VOLTAGE, "INVALID_VOLTAGE"
        )
    if number < 0:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_NEGATIVE_VOLTAGE, "INVALID_VOLTAGE"
        )
    if number > max_voltage:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_VOLTAGE_OUT_OF_RANGE, "INVALID_VOLTAGE"
        )
    return None


def _scan_source(
    source: Any, *, max_voltage: float
) -> _BoundaryFinding | None:
    if not isinstance(source, Mapping):
        return None
    positive = source.get("positiveNodeId")
    negative = source.get("negativeNodeId")
    if (
        isinstance(positive, str)
        and isinstance(negative, str)
        and positive == negative
    ):
        return _BoundaryFinding(
            STATUS_INVALID, REASON_IDEAL_SHORT, "SOURCE_ENDPOINTS_SAME"
        )
    return _scan_source_voltage(source.get("voltageVolts"), max_voltage=max_voltage)


def _scan_resistor(
    resistor: Any, *, min_value: float, max_value: float
) -> _BoundaryFinding | None:
    if not isinstance(resistor, Mapping):
        return None
    from_node = resistor.get("fromNodeId")
    to_node = resistor.get("toNodeId")
    if (
        isinstance(from_node, str)
        and isinstance(to_node, str)
        and from_node == to_node
    ):
        return _BoundaryFinding(
            STATUS_INVALID, REASON_IDEAL_SHORT, "RESISTOR_ENDPOINTS_SAME"
        )
    return _scan_resistor_value(
        resistor.get("resistanceOhms"),
        min_value=min_value,
        max_value=max_value,
    )


def _scan_payload_values(
    payload: Mapping[str, Any], schema: str
) -> _BoundaryFinding | None:
    if schema == circuit_static.PAYLOAD_SCHEMA:
        source_finding = _scan_source(
            payload.get("source"), max_voltage=circuit_static.MAX_VOLTAGE_VOLTS
        )
        if source_finding is not None:
            return source_finding
        return _scan_resistor(
            payload.get("resistor"),
            min_value=circuit_static.MIN_RESISTANCE_OHMS,
            max_value=circuit_static.MAX_RESISTANCE_OHMS,
        )
    sources = payload.get("sources")
    if isinstance(sources, list):
        for source in sources:
            finding = _scan_source(
                source, max_voltage=circuit_network.MAX_VOLTAGE_VOLTS
            )
            if finding is not None:
                return finding
    resistors = payload.get("resistors")
    if isinstance(resistors, list):
        for resistor in resistors:
            finding = _scan_resistor(
                resistor,
                min_value=circuit_network.MIN_RESISTANCE_OHMS,
                max_value=circuit_network.MAX_RESISTANCE_OHMS,
            )
            if finding is not None:
                return finding
    return None


def _map_contract_error(
    exc: CircuitContractError, payload: Mapping[str, Any], schema: str
) -> _BoundaryFinding:
    if exc.code in _BOUNDARY_CONTRACT_CODES:
        finding = _scan_payload_values(payload, schema)
        if finding is not None:
            return _BoundaryFinding(
                STATUS_INVALID, finding.reason_code, exc.code, exc.message
            )
    if exc.code in {"RESISTOR_ENDPOINTS_SAME", "SOURCE_ENDPOINTS_SAME"}:
        return _BoundaryFinding(
            STATUS_INVALID, REASON_IDEAL_SHORT, exc.code, exc.message
        )
    return _BoundaryFinding(
        STATUS_INVALID, REASON_CONTRACT_VIOLATION, exc.code, exc.message
    )


def _map_solver_error(
    exc: CircuitContractError, payload: Mapping[str, Any], schema: str
) -> _BoundaryFinding:
    if exc.code == "SINGULAR_NETWORK":
        return _BoundaryFinding(
            STATUS_UNKNOWN, REASON_SINGULAR_NETWORK, exc.code, exc.message
        )
    return _map_contract_error(exc, payload, schema)


def _analyze_ideal_sources(
    node_ids: tuple[str, ...], sources: list[dict[str, Any]]
) -> _BoundaryFinding | None:
    graph: dict[str, list[tuple[str, float]]] = {
        node_id: [] for node_id in node_ids
    }
    for source in sources:
        positive = str(source["positiveNodeId"])
        negative = str(source["negativeNodeId"])
        voltage = float(source["voltageVolts"])
        graph[positive].append((negative, -voltage))
        graph[negative].append((positive, voltage))
    potentials: dict[str, float] = {}
    components: list[list[str]] = []
    conflict = False
    for node_id in node_ids:
        if node_id in potentials:
            continue
        potentials[node_id] = 0.0
        stack = [node_id]
        component: list[str] = []
        while stack:
            current = stack.pop()
            component.append(current)
            for neighbor, delta in graph[current]:
                expected = potentials[current] + delta
                if neighbor in potentials:
                    if abs(potentials[neighbor] - expected) > _SOURCE_TOLERANCE:
                        conflict = True
                else:
                    potentials[neighbor] = expected
                    stack.append(neighbor)
        components.append(component)
    if conflict:
        return _BoundaryFinding(
            STATUS_UNKNOWN, REASON_CONFLICTING_IDEAL_SOURCES, None
        )
    for component in components:
        component_set = set(component)
        edges = sum(
            1
            for source in sources
            if str(source["positiveNodeId"]) in component_set
            and str(source["negativeNodeId"]) in component_set
        )
        if edges >= len(component):
            return _BoundaryFinding(
                STATUS_UNKNOWN, REASON_REDUNDANT_IDEAL_SOURCES, None
            )
    return None


def _analyze_validated(
    normalized: Mapping[str, Any], *, schema: str
) -> _BoundaryFinding | None:
    node_ids = tuple(str(item["id"]) for item in normalized["nodes"])
    reference = str(normalized["referenceNodeId"])
    if schema == circuit_static.PAYLOAD_SCHEMA:
        sources = [normalized["source"]]
        resistors = [normalized["resistor"]]
    else:
        sources = list(normalized["sources"])
        resistors = list(normalized["resistors"])
    adjacency: dict[str, set[str]] = {node_id: set() for node_id in node_ids}
    for source in sources:
        positive = str(source["positiveNodeId"])
        negative = str(source["negativeNodeId"])
        adjacency[positive].add(negative)
        adjacency[negative].add(positive)
    for resistor in resistors:
        from_node = str(resistor["fromNodeId"])
        to_node = str(resistor["toNodeId"])
        adjacency[from_node].add(to_node)
        adjacency[to_node].add(from_node)
    if any(not adjacency[node_id] for node_id in node_ids):
        return _BoundaryFinding(STATUS_UNKNOWN, REASON_FLOATING_NODE, None)
    seen = {reference}
    stack = [reference]
    while stack:
        current = stack.pop()
        for neighbor in adjacency[current]:
            if neighbor not in seen:
                seen.add(neighbor)
                stack.append(neighbor)
    if len(seen) != len(node_ids):
        return _BoundaryFinding(STATUS_UNKNOWN, REASON_DISCONNECTED_NETWORK, None)
    return _analyze_ideal_sources(node_ids, sources)


def _render_degraded_text(
    status: str,
    reason_code: str,
    reason: str,
    detail_code: str | None,
    steps: list[str],
) -> str:
    lines = [
        "电路边界状态与安全降级（离线确定性静态原型）",
        f"状态：{status}",
        f"原因码：{reason_code}",
        f"原因：{reason}",
    ]
    if detail_code:
        lines.append(f"契约明细码：{detail_code}")
    lines.append(
        "安全降级：不输出节点电势、支路电流、压降或功率读数，也不以占位数字替代。"
    )
    lines.append("处理步骤：")
    for index, step in enumerate(steps, start=1):
        lines.append(f"{index}. {step}")
    return "\n".join(lines)


def _wrap_text(value: str, max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for character in value:
        if len(current) >= max_chars:
            chunks.append(current)
            current = ""
        current += character
    if current:
        chunks.append(current)
    return chunks or [""]


def _render_degraded_svg(
    status: str,
    reason_code: str,
    reason: str,
    detail_code: str | None,
    steps: list[str],
) -> str:
    rows: list[tuple[str, int, str]] = []
    status_color = "#b91c1c" if status == STATUS_INVALID else "#b45309"
    rows.append((f"状态：{status}", 14, status_color))
    rows.append((f"原因码：{reason_code}", 13, "#0f172a"))
    for chunk in _wrap_text(f"原因：{reason}", 42):
        rows.append((chunk, 12, "#334155"))
    if detail_code:
        rows.append((f"契约明细码：{detail_code}", 11, "#475569"))
    for chunk in _wrap_text(
        "安全降级：不输出任何电路读数，也不以占位数字替代。", 42
    ):
        rows.append((chunk, 12, "#334155"))
    rows.append(("处理步骤：", 12, "#0f172a"))
    for index, step in enumerate(steps, start=1):
        for chunk in _wrap_text(f"{index}. {step}", 42):
            rows.append((chunk, 12, "#334155"))
    height = 152 + len(rows) * 22 + 24
    parts = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 {height}" '
            'role="img" aria-label="电路边界安全降级说明">'
        ),
        "<title>电路边界安全降级说明</title>",
        (
            f"<desc>状态 {status}，原因码 {reason_code}，"
            "仅给出文字与步骤回退。</desc>"
        ),
        (
            f'<rect x="0" y="0" width="720" height="{height}" rx="12" '
            'fill="#f8fafc"/>'
        ),
        (
            '<text x="32" y="38" font-size="17" fill="#0f172a">'
            "电路边界状态与安全降级（离线确定性静态原型）</text>"
        ),
        (
            '<text x="32" y="62" font-size="11" fill="#334155">'
            "仅给出状态、原因码与处理步骤，不呈现任何电路读数。</text>"
        ),
    ]
    y = 96
    for text, font_size, fill in rows:
        parts.append(
            f'<text x="32" y="{y}" font-size="{font_size}" '
            f'fill="{fill}">{text}</text>'
        )
        y += 22
    parts.append("</svg>")
    return validate_inline_svg("\n".join(parts))


def _degraded_result(
    finding: _BoundaryFinding, circuit_schema: str | None
) -> dict[str, Any]:
    reason_code = finding.reason_code
    reason = _REASON_MESSAGES[reason_code]
    steps = list(_STEP_GUIDES[reason_code])
    text = _render_degraded_text(
        finding.status, reason_code, reason, finding.detail_code, steps
    )
    svg = _render_degraded_svg(
        finding.status, reason_code, reason, finding.detail_code, steps
    )
    return {
        "schema": RESULT_SCHEMA,
        "status": finding.status,
        "reasonCode": reason_code,
        "reason": reason,
        "detailCode": finding.detail_code,
        "detailMessage": finding.detail_message,
        "degraded": True,
        "circuitSchema": circuit_schema,
        "solution": None,
        "readings": None,
        "svg": svg,
        "textAlternative": text,
        "steps": steps,
        "svgSecurity": {
            "validator": _VALIDATOR,
            "passed": True,
            "degraded": True,
        },
    }


def _valid_result(
    presentation: Mapping[str, Any], circuit_schema: str
) -> dict[str, Any]:
    return {
        "schema": RESULT_SCHEMA,
        "status": STATUS_VALID,
        "reasonCode": None,
        "reason": None,
        "detailCode": None,
        "detailMessage": None,
        "degraded": False,
        "circuitSchema": circuit_schema,
        "solution": presentation["solution"],
        "readings": presentation["readings"],
        "svg": presentation["svg"],
        "textAlternative": presentation["textAlternative"],
        "steps": [],
        "svgSecurity": {
            "validator": _VALIDATOR,
            "passed": True,
            "degraded": False,
        },
    }


def _evaluate_v1(payload: Mapping[str, Any]) -> dict[str, Any]:
    schema = circuit_static.PAYLOAD_SCHEMA
    try:
        normalized = circuit_static.validate_single_loop_circuit(payload)
    except CircuitContractError as exc:
        return _degraded_result(_map_contract_error(exc, payload, schema), schema)
    finding = _analyze_validated(normalized, schema=schema)
    if finding is not None:
        return _degraded_result(finding, schema)
    try:
        presentation = circuit_static.build_circuit_static(normalized)
    except CircuitContractError as exc:
        return _degraded_result(
            _map_solver_error(exc, normalized, schema), schema
        )
    return _valid_result(presentation, schema)


def _evaluate_v2(payload: Mapping[str, Any]) -> dict[str, Any]:
    schema = circuit_network.PAYLOAD_SCHEMA
    try:
        normalized = circuit_network.validate_multibranch_circuit(payload)
    except CircuitContractError as exc:
        return _degraded_result(_map_contract_error(exc, payload, schema), schema)
    finding = _analyze_validated(normalized, schema=schema)
    if finding is not None:
        return _degraded_result(finding, schema)
    try:
        presentation = circuit_network_presentation.build_circuit_network(
            normalized
        )
    except CircuitContractError as exc:
        return _degraded_result(
            _map_solver_error(exc, normalized, schema), schema
        )
    return _valid_result(presentation, schema)


def build_circuit_boundary(payload: Any) -> dict[str, Any]:
    """Return a valid presentation or a deterministic safe-degraded boundary result."""
    if not isinstance(payload, Mapping):
        return _degraded_result(
            _BoundaryFinding(
                STATUS_INVALID,
                REASON_CONTRACT_VIOLATION,
                "PAYLOAD_TYPE",
                "payload must be an object",
            ),
            None,
        )
    schema = payload.get("schema")
    if schema is None:
        return _degraded_result(
            _BoundaryFinding(
                STATUS_INVALID,
                REASON_CONTRACT_VIOLATION,
                "MISSING_FIELD",
                "payload is missing fields: schema",
            ),
            None,
        )
    if schema == circuit_static.PAYLOAD_SCHEMA:
        return _evaluate_v1(payload)
    if schema == circuit_network.PAYLOAD_SCHEMA:
        return _evaluate_v2(payload)
    return _degraded_result(
        _BoundaryFinding(
            STATUS_INVALID,
            REASON_CONTRACT_VIOLATION,
            "SCHEMA_MISMATCH",
            "schema must be a supported circuit payload schema",
        ),
        None,
    )


__all__ = [
    "REASON_CODES",
    "RESULT_SCHEMA",
    "STATUSES",
    "STATUS_INVALID",
    "STATUS_UNKNOWN",
    "STATUS_VALID",
    "build_circuit_boundary",
]
