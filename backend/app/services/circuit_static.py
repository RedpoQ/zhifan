"""Single-loop DC circuit static prototype contract, solver and presentation (#1089).

This module is a pure offline service with no persisted state and no product
route. It owns the closed-set declarative circuit payload for one ideal voltage
source and one resistor in a single closed loop, the deterministic solver for
node potentials, signed currents and power, and the static SVG schematic plus
text fallback built from that same solution. The generated SVG is passed
through ``explainer_svg_visualization.validate_inline_svg`` instead of bypassing
the existing static SVG allowlist.

Frozen sign and direction conventions:

* Node potentials are volts relative to ``referenceNodeId``, which is 0 V.
* The ideal voltage source enforces ``V(positiveNodeId) - V(negativeNodeId) =
  voltageVolts`` with ``voltageVolts > 0``.
* Resistor current is positive from ``resistor.fromNodeId`` to
  ``resistor.toNodeId``; resistor voltage drop uses the same orientation
  (``V(from) - V(to) = currentAmps * resistanceOhms``).
* Source current and delivered power are positive when the source delivers
  current out of its positive terminal into the external resistor.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from app.services.explainer_svg_visualization import validate_inline_svg

PAYLOAD_SCHEMA = "circuit-static/v1"
SOLUTION_SCHEMA = "circuit-static-solution/v1"
PRESENTATION_SCHEMA = "circuit-static-presentation/v1"
MAX_VOLTAGE_VOLTS = 1000.0
MIN_RESISTANCE_OHMS = 0.001
MAX_RESISTANCE_OHMS = 1000000.0

_PAYLOAD_KEYS = frozenset(
    {"schema", "nodes", "referenceNodeId", "source", "resistor"}
)
_NODE_KEYS = frozenset({"id"})
_SOURCE_KEYS = frozenset(
    {"id", "positiveNodeId", "negativeNodeId", "voltageVolts"}
)
_RESISTOR_KEYS = frozenset(
    {"id", "fromNodeId", "toNodeId", "resistanceOhms"}
)
_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
_ZERO_TOLERANCE = 1e-12
_DOWN_ARROW_LINE = (
    '<line x1="482" y1="188" x2="482" y2="241" stroke="#1d4ed8" '
    'stroke-width="4" stroke-linecap="round"/>'
)
_DOWN_ARROW_HEAD = '<polygon points="482,257 474,241 490,241" fill="#1d4ed8"/>'
_UP_ARROW_LINE = (
    '<line x1="482" y1="252" x2="482" y2="199" stroke="#1d4ed8" '
    'stroke-width="4" stroke-linecap="round"/>'
)
_UP_ARROW_HEAD = '<polygon points="482,183 474,199 490,199" fill="#1d4ed8"/>'


class CircuitContractError(ValueError):
    """Closed-set refusal for invalid or out-of-range circuit input."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def _require_mapping(value: Any, *, code: str, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CircuitContractError(code, f"{label} must be an object")
    return value


def _require_exact_keys(
    mapping: Mapping[str, Any], expected: frozenset[str], label: str
) -> None:
    keys = set(mapping.keys())
    missing = sorted(expected - keys)
    if missing:
        raise CircuitContractError(
            "MISSING_FIELD", f"{label} is missing fields: {', '.join(missing)}"
        )
    unknown = sorted(str(key) for key in keys if key not in expected)
    if unknown:
        raise CircuitContractError(
            "UNKNOWN_FIELD", f"{label} has unknown fields: {', '.join(unknown)}"
        )


def _require_identifier(value: Any, *, code: str, label: str) -> str:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise CircuitContractError(
            code, f"{label} must match {_ID_RE.pattern}"
        )
    return value


def _require_node_id(
    value: Any, node_ids: tuple[str, str], *, code: str, label: str
) -> str:
    if not isinstance(value, str) or value not in node_ids:
        raise CircuitContractError(
            code, f"{label} must reference one of the declared nodes"
        )
    return value


def _require_finite_number(value: Any, *, code: str, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CircuitContractError(code, f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise CircuitContractError(code, f"{label} must be a finite number")
    return number


def _parse_nodes(raw: Any) -> tuple[str, str]:
    if not isinstance(raw, list) or len(raw) != 2:
        raise CircuitContractError(
            "INVALID_NODES",
            "nodes must be a list of exactly two nodes for a single closed loop",
        )
    ids: list[str] = []
    for index, item in enumerate(raw):
        label = f"nodes[{index}]"
        node = _require_mapping(item, code="INVALID_NODES", label=label)
        _require_exact_keys(node, _NODE_KEYS, label)
        node_id = _require_identifier(
            node["id"], code="INVALID_NODE_ID", label=f"{label}.id"
        )
        if node_id in ids:
            raise CircuitContractError(
                "DUPLICATE_NODE_ID", f"duplicate node id: {node_id}"
            )
        ids.append(node_id)
    return ids[0], ids[1]


def _parse_source(raw: Any, node_ids: tuple[str, str]) -> dict[str, Any]:
    source = _require_mapping(raw, code="INVALID_SOURCE", label="source")
    _require_exact_keys(source, _SOURCE_KEYS, "source")
    source_id = _require_identifier(
        source["id"], code="INVALID_SOURCE_ID", label="source.id"
    )
    positive = _require_node_id(
        source["positiveNodeId"],
        node_ids,
        code="SOURCE_NODE_UNKNOWN",
        label="source.positiveNodeId",
    )
    negative = _require_node_id(
        source["negativeNodeId"],
        node_ids,
        code="SOURCE_NODE_UNKNOWN",
        label="source.negativeNodeId",
    )
    if positive == negative:
        raise CircuitContractError(
            "SOURCE_ENDPOINTS_SAME",
            "source positiveNodeId and negativeNodeId must differ",
        )
    voltage = _require_finite_number(
        source["voltageVolts"],
        code="INVALID_VOLTAGE",
        label="source.voltageVolts",
    )
    if voltage <= 0 or voltage > MAX_VOLTAGE_VOLTS:
        raise CircuitContractError(
            "INVALID_VOLTAGE",
            f"source.voltageVolts must be in (0, {MAX_VOLTAGE_VOLTS:g}]",
        )
    return {
        "id": source_id,
        "positiveNodeId": positive,
        "negativeNodeId": negative,
        "voltageVolts": voltage,
    }


def _parse_resistor(raw: Any, node_ids: tuple[str, str]) -> dict[str, Any]:
    resistor = _require_mapping(raw, code="INVALID_RESISTOR", label="resistor")
    _require_exact_keys(resistor, _RESISTOR_KEYS, "resistor")
    resistor_id = _require_identifier(
        resistor["id"], code="INVALID_RESISTOR_ID", label="resistor.id"
    )
    from_node = _require_node_id(
        resistor["fromNodeId"],
        node_ids,
        code="RESISTOR_NODE_UNKNOWN",
        label="resistor.fromNodeId",
    )
    to_node = _require_node_id(
        resistor["toNodeId"],
        node_ids,
        code="RESISTOR_NODE_UNKNOWN",
        label="resistor.toNodeId",
    )
    if from_node == to_node:
        raise CircuitContractError(
            "RESISTOR_ENDPOINTS_SAME",
            "resistor fromNodeId and toNodeId must differ",
        )
    resistance = _require_finite_number(
        resistor["resistanceOhms"],
        code="INVALID_RESISTANCE",
        label="resistor.resistanceOhms",
    )
    if resistance < MIN_RESISTANCE_OHMS or resistance > MAX_RESISTANCE_OHMS:
        raise CircuitContractError(
            "INVALID_RESISTANCE",
            "resistor.resistanceOhms must be in "
            f"[{MIN_RESISTANCE_OHMS:g}, {MAX_RESISTANCE_OHMS:g}]",
        )
    return {
        "id": resistor_id,
        "fromNodeId": from_node,
        "toNodeId": to_node,
        "resistanceOhms": resistance,
    }


def validate_single_loop_circuit(payload: Any) -> dict[str, Any]:
    """Validate the closed-set single-loop payload and return normalized input."""
    data = _require_mapping(payload, code="PAYLOAD_TYPE", label="payload")
    _require_exact_keys(data, _PAYLOAD_KEYS, "payload")
    schema = data["schema"]
    if schema != PAYLOAD_SCHEMA:
        raise CircuitContractError(
            "SCHEMA_MISMATCH", f"schema must be {PAYLOAD_SCHEMA!r}"
        )
    first, second = _parse_nodes(data["nodes"])
    node_ids = (first, second)
    reference = data["referenceNodeId"]
    if not isinstance(reference, str) or reference not in node_ids:
        raise CircuitContractError(
            "INVALID_REFERENCE_NODE",
            "referenceNodeId must reference one of the declared nodes",
        )
    source = _parse_source(data["source"], node_ids)
    resistor = _parse_resistor(data["resistor"], node_ids)
    all_ids = (first, second, source["id"], resistor["id"])
    if len(set(all_ids)) != len(all_ids):
        raise CircuitContractError(
            "ID_COLLISION", "node, source and resistor ids must be distinct"
        )
    return {
        "schema": PAYLOAD_SCHEMA,
        "nodes": [{"id": first}, {"id": second}],
        "referenceNodeId": reference,
        "source": source,
        "resistor": resistor,
    }


def _tidy(value: float) -> float:
    if abs(value) < _ZERO_TOLERANCE:
        return 0.0
    return value


def _format_number(value: float) -> str:
    number = _tidy(float(value))
    text = f"{number:.6f}".rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _format_signed(value: float) -> str:
    number = _tidy(float(value))
    if number > 0:
        return f"+{_format_number(number)}"
    return _format_number(number)


def solve_single_loop_circuit(payload: Any) -> dict[str, Any]:
    """Validate and solve node potentials, signed currents and power."""
    normalized = validate_single_loop_circuit(payload)
    node_ids = tuple(node["id"] for node in normalized["nodes"])
    reference = normalized["referenceNodeId"]
    source = normalized["source"]
    resistor = normalized["resistor"]
    voltage = float(source["voltageVolts"])
    resistance = float(resistor["resistanceOhms"])
    positive = str(source["positiveNodeId"])
    negative = str(source["negativeNodeId"])

    potentials: dict[str, float] = {}
    for node_id in node_ids:
        if node_id == reference:
            potentials[node_id] = 0.0
        elif node_id == positive:
            potentials[node_id] = _tidy(voltage)
        else:
            potentials[node_id] = _tidy(-voltage)

    from_node = str(resistor["fromNodeId"])
    to_node = str(resistor["toNodeId"])
    voltage_drop = _tidy(potentials[from_node] - potentials[to_node])
    current = _tidy(voltage_drop / resistance)
    absorbed_power = _tidy(current * voltage_drop)
    delivered_current = _tidy(abs(current))
    delivered_power = _tidy(voltage * delivered_current)
    if voltage_drop > 0:
        actual_from, actual_to = from_node, to_node
    else:
        actual_from, actual_to = to_node, from_node

    return {
        "schema": SOLUTION_SCHEMA,
        "nodes": [node_ids[0], node_ids[1]],
        "referenceNodeId": reference,
        "nodePotentialsVolts": potentials,
        "source": {
            "id": source["id"],
            "positiveNodeId": positive,
            "negativeNodeId": negative,
            "voltageVolts": voltage,
            "currentOutOfPositiveTerminalAmps": delivered_current,
            "deliveredPowerWatts": delivered_power,
        },
        "resistor": {
            "id": resistor["id"],
            "fromNodeId": from_node,
            "toNodeId": to_node,
            "resistanceOhms": resistance,
            "currentAmps": current,
            "voltageDropVolts": voltage_drop,
            "powerAbsorbedWatts": absorbed_power,
            "actualCurrentFromNodeId": actual_from,
            "actualCurrentToNodeId": actual_to,
        },
        "checks": {
            "kvlResidualVolts": _tidy(abs(abs(voltage_drop) - voltage)),
            "powerResidualWatts": _tidy(abs(delivered_power - absorbed_power)),
        },
        "conventions": {
            "nodePotential": "volts_relative_to_reference_node_at_zero",
            "resistorCurrent": "positive_from_fromNodeId_to_toNodeId",
            "resistorVoltageDrop": "positive_from_fromNodeId_to_toNodeId",
            "sourceCurrent": "positive_out_of_positiveNodeId_into_resistor",
            "sourcePower": "positive_when_delivering_to_resistor",
        },
    }


def _layout_arrow_direction(solution: Mapping[str, Any]) -> str:
    nodes = list(solution["nodes"])
    resistor = solution["resistor"]
    return "down" if resistor["actualCurrentFromNodeId"] == nodes[0] else "up"


def _build_readings(solution: Mapping[str, Any]) -> dict[str, Any]:
    nodes = list(solution["nodes"])
    potentials = solution["nodePotentialsVolts"]
    reference = solution["referenceNodeId"]
    source = solution["source"]
    resistor = solution["resistor"]
    checks = solution["checks"]
    arrow_direction = _layout_arrow_direction(solution)
    node_readings: list[dict[str, str]] = []
    for node_id in nodes:
        display = f"{_format_number(float(potentials[node_id]))} V"
        if node_id == reference:
            display += "（参考地）"
        node_readings.append({"nodeId": str(node_id), "display": display})
    direction_word = "向下" if arrow_direction == "down" else "向上"
    actual_direction = (
        f"{resistor['actualCurrentFromNodeId']} → "
        f"{resistor['actualCurrentToNodeId']}（{direction_word}）"
    )
    return {
        "nodePotentials": node_readings,
        "sourceVoltage": f"{_format_number(float(source['voltageVolts']))} V",
        "sourceCurrentOutOfPositiveTerminal": (
            f"{_format_signed(float(source['currentOutOfPositiveTerminalAmps']))} A"
        ),
        "sourceDeliveredPower": (
            f"{_format_number(float(source['deliveredPowerWatts']))} W"
        ),
        "resistorCurrent": (
            f"{_format_signed(float(resistor['currentAmps']))} A"
        ),
        "resistorVoltageDrop": (
            f"{_format_signed(float(resistor['voltageDropVolts']))} V"
        ),
        "resistorAbsorbedPower": (
            f"{_format_number(float(resistor['powerAbsorbedWatts']))} W"
        ),
        "resistorCurrentConvention": (
            f"{resistor['fromNodeId']} → {resistor['toNodeId']}"
        ),
        "resistorActualDirection": actual_direction,
        "arrowDirection": arrow_direction,
        "kvlResidual": f"{_format_number(float(checks['kvlResidualVolts']))} V",
        "powerResidual": f"{_format_number(float(checks['powerResidualWatts']))} W",
    }


def render_circuit_text(solution: Mapping[str, Any]) -> str:
    """Render the deterministic plain-text fallback from a solved circuit."""
    readings = _build_readings(solution)
    source = solution["source"]
    resistor = solution["resistor"]
    node_text = "；".join(
        f"{item['nodeId']} = {item['display']}"
        for item in readings["nodePotentials"]
    )
    return "\n".join(
        [
            "单回路 DC 电路静态读数（离线确定性原型）",
            (
                "电流正方向约定：电阻 "
                f"{resistor['id']} 由 {resistor['fromNodeId']} 到 "
                f"{resistor['toNodeId']}；箭头表示实际电流方向。"
            ),
            f"节点电势：{node_text}。",
            (
                f"理想电压源 {source['id']}：电压 {readings['sourceVoltage']}，"
                f"正极 {source['positiveNodeId']}，负极 {source['negativeNodeId']}，"
                f"输出电流 {readings['sourceCurrentOutOfPositiveTerminal']}，"
                f"输出功率 {readings['sourceDeliveredPower']}。"
            ),
            (
                f"电阻 {resistor['id']}：阻值 "
                f"{_format_number(float(resistor['resistanceOhms']))} Ω，"
                f"电流 {readings['resistorCurrent']}（约定 "
                f"{readings['resistorCurrentConvention']}），"
                f"压降 {readings['resistorVoltageDrop']}，"
                f"吸收功率 {readings['resistorAbsorbedPower']}。"
            ),
            f"实际电流方向：{readings['resistorActualDirection']}。",
            (
                f"校验：KVL 残差 {readings['kvlResidual']}；"
                f"功率残差 {readings['powerResidual']}。"
            ),
        ]
    )


def render_circuit_svg(solution: Mapping[str, Any]) -> str:
    """Render a static self-contained SVG schematic through the SVG allowlist."""
    readings = _build_readings(solution)
    nodes = list(solution["nodes"])
    top_id, bottom_id = str(nodes[0]), str(nodes[1])
    reference = str(solution["referenceNodeId"])
    source = solution["source"]
    resistor = solution["resistor"]
    top_display = next(
        item["display"]
        for item in readings["nodePotentials"]
        if item["nodeId"] == top_id
    )
    bottom_display = next(
        item["display"]
        for item in readings["nodePotentials"]
        if item["nodeId"] == bottom_id
    )
    plus_at_top = source["positiveNodeId"] == top_id
    plus_y, minus_y = (211, 235) if plus_at_top else (235, 211)
    if readings["arrowDirection"] == "down":
        arrow = _DOWN_ARROW_LINE + _DOWN_ARROW_HEAD
    else:
        arrow = _UP_ARROW_LINE + _UP_ARROW_HEAD
    if reference == top_id:
        ground = (
            '<line x1="450" y1="100" x2="450" y2="88" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="434" y1="88" x2="466" y2="88" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="440" y1="82" x2="460" y2="82" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="446" y1="76" x2="454" y2="76" '
            'stroke="#0f172a" stroke-width="2"/>'
        )
    else:
        ground = (
            '<line x1="450" y1="340" x2="450" y2="352" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="434" y1="352" x2="466" y2="352" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="440" y1="358" x2="460" y2="358" '
            'stroke="#0f172a" stroke-width="2"/>'
            '<line x1="446" y1="364" x2="454" y2="364" '
            'stroke="#0f172a" stroke-width="2"/>'
        )
    resistance_display = f"{_format_number(float(resistor['resistanceOhms']))} Ω"
    markup = "\n".join(
        [
            (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 460" '
                'role="img" aria-label="单回路直流电路示意图">'
            ),
            "<title>单回路直流电路示意图</title>",
            (
                f"<desc>节点 {top_id} 与 {bottom_id}，理想电压源 {source['id']}，"
                f"电阻 {resistor['id']}。</desc>"
            ),
            '<rect x="0" y="0" width="720" height="460" rx="12" fill="#f8fafc"/>',
            (
                '<line x1="180" y1="100" x2="540" y2="100" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                '<line x1="180" y1="340" x2="540" y2="340" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                '<line x1="180" y1="100" x2="180" y2="188" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                '<line x1="180" y1="252" x2="180" y2="340" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                '<line x1="540" y1="100" x2="540" y2="166" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                '<line x1="540" y1="258" x2="540" y2="340" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            ground,
            (
                '<circle cx="180" cy="220" r="32" fill="#ffffff" stroke="#0f172a" '
                'stroke-width="2"/>'
            ),
            (
                f'<text x="180" y="{plus_y}" font-size="20" text-anchor="middle" '
                'fill="#0f172a">+</text>'
            ),
            (
                f'<text x="180" y="{minus_y}" font-size="20" text-anchor="middle" '
                'fill="#0f172a">−</text>'
            ),
            (
                f'<text x="132" y="212" font-size="14" text-anchor="end" '
                f'fill="#0f172a">{source["id"]}</text>'
            ),
            (
                f'<text x="132" y="232" font-size="12" text-anchor="end" '
                f'fill="#334155">{readings["sourceVoltage"]}</text>'
            ),
            (
                f'<text x="132" y="252" font-size="11" text-anchor="end" '
                'fill="#334155">I = '
                f'{readings["sourceCurrentOutOfPositiveTerminal"]}</text>'
            ),
            (
                '<rect x="518" y="166" width="44" height="92" rx="4" '
                'fill="#ffffff" stroke="#0f172a" stroke-width="2"/>'
            ),
            (
                f'<text x="586" y="212" font-size="14" text-anchor="start" '
                f'fill="#0f172a">{resistor["id"]}</text>'
            ),
            (
                f'<text x="586" y="232" font-size="12" text-anchor="start" '
                f'fill="#334155">{resistance_display}</text>'
            ),
            arrow,
            (
                f'<text x="482" y="284" font-size="13" text-anchor="middle" '
                f'fill="#1d4ed8">I = {readings["resistorCurrent"]}</text>'
            ),
            (
                f'<text x="482" y="302" font-size="11" text-anchor="middle" '
                f'fill="#334155">约定 {readings["resistorCurrentConvention"]}</text>'
            ),
            (
                f'<text x="360" y="62" font-size="14" text-anchor="middle" '
                f'fill="#0f172a">节点 {top_id}：{top_display}</text>'
            ),
            (
                f'<text x="360" y="384" font-size="14" text-anchor="middle" '
                f'fill="#0f172a">节点 {bottom_id}：{bottom_display}</text>'
            ),
            (
                f'<text x="360" y="406" font-size="11" text-anchor="middle" '
                f'fill="#334155">电流正方向约定：{resistor["id"]} 由 '
                f'{resistor["fromNodeId"]} 到 {resistor["toNodeId"]}；'
                '箭头表示实际电流方向。</text>'
            ),
            (
                f'<text x="360" y="425" font-size="11" text-anchor="middle" '
                f'fill="#334155">功率平衡：{source["id"]} 输出 '
                f'{readings["sourceDeliveredPower"]} = {resistor["id"]} 吸收 '
                f'{readings["resistorAbsorbedPower"]}。</text>'
            ),
            (
                f'<text x="360" y="444" font-size="11" text-anchor="middle" '
                f'fill="#334155">校验：KVL 残差 {readings["kvlResidual"]}；'
                f'功率残差 {readings["powerResidual"]}。</text>'
            ),
            "</svg>",
        ]
    )
    return validate_inline_svg(markup)


def build_circuit_static(payload: Any) -> dict[str, Any]:
    """Solve one single-loop payload and build SVG, readings and text fallback."""
    normalized = validate_single_loop_circuit(payload)
    solution = solve_single_loop_circuit(normalized)
    svg = validate_inline_svg(render_circuit_svg(solution))
    text = render_circuit_text(solution)
    return {
        "schema": PRESENTATION_SCHEMA,
        "payload": normalized,
        "solution": solution,
        "readings": _build_readings(solution),
        "svg": svg,
        "textAlternative": text,
        "svgSecurity": {
            "validator": "explainer_svg_visualization.validate_inline_svg",
            "passed": True,
        },
    }


__all__ = [
    "MAX_RESISTANCE_OHMS",
    "MAX_VOLTAGE_VOLTS",
    "MIN_RESISTANCE_OHMS",
    "PAYLOAD_SCHEMA",
    "PRESENTATION_SCHEMA",
    "SOLUTION_SCHEMA",
    "CircuitContractError",
    "build_circuit_static",
    "render_circuit_svg",
    "render_circuit_text",
    "solve_single_loop_circuit",
    "validate_single_loop_circuit",
]
