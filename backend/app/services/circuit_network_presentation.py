"""Multi-branch DC circuit static readings, SVG schematic and text fallback (#1090).

This module is the presentation half of the pure offline multi-branch prototype.
It builds readings, a static self-contained SVG schematic and a plain-text
fallback from one solved solution so every surface replays the same numbers and
signs. The generated SVG is passed through
``explainer_svg_visualization.validate_inline_svg`` instead of bypassing the
existing static SVG allowlist. No persisted state, product route, model call or
network access is involved.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.circuit_network import (
    solve_circuit_network,
    validate_multibranch_circuit,
)
from app.services.explainer_svg_visualization import validate_inline_svg

PRESENTATION_SCHEMA = "circuit-static-presentation/v2"
_NODE_COLUMNS = 3
_ZERO_TOLERANCE = 1e-12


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


def _arrow_direction(resistor: Mapping[str, Any]) -> str:
    current = float(resistor["currentAmps"])
    if current > 0:
        return "forward"
    if current < 0:
        return "reverse"
    return "zero"


def _build_readings(solution: Mapping[str, Any]) -> dict[str, Any]:
    potentials = solution["nodePotentialsVolts"]
    reference = str(solution["referenceNodeId"])
    node_readings: dict[str, str] = {}
    for node_id in solution["nodes"]:
        display = f"{_format_number(float(potentials[node_id]))} V"
        if node_id == reference:
            display += "（参考地）"
        node_readings[str(node_id)] = display
    source_readings: dict[str, dict[str, str]] = {}
    for source in solution["sources"]:
        source_readings[str(source["id"])] = {
            "voltage": f"{_format_number(float(source['voltageVolts']))} V",
            "currentOutOfPositiveTerminal": (
                f"{_format_signed(float(source['currentOutOfPositiveTerminalAmps']))} A"
            ),
            "deliveredPower": (
                f"{_format_number(float(source['deliveredPowerWatts']))} W"
            ),
        }
    resistor_readings: dict[str, dict[str, str]] = {}
    for resistor in solution["resistors"]:
        from_node = str(resistor["fromNodeId"])
        to_node = str(resistor["toNodeId"])
        current = float(resistor["currentAmps"])
        direction = _arrow_direction(resistor)
        if direction == "zero":
            actual_direction = f"{from_node} 与 {to_node} 等电势（零电流）"
        else:
            actual_direction = (
                f"{resistor['actualCurrentFromNodeId']} → "
                f"{resistor['actualCurrentToNodeId']}"
            )
        resistor_readings[str(resistor["id"])] = {
            "resistance": (
                f"{_format_number(float(resistor['resistanceOhms']))} Ω"
            ),
            "current": f"{_format_signed(current)} A",
            "voltageDrop": (
                f"{_format_signed(float(resistor['voltageDropVolts']))} V"
            ),
            "powerAbsorbed": (
                f"{_format_number(float(resistor['powerAbsorbedWatts']))} W"
            ),
            "currentConvention": f"{from_node} → {to_node}",
            "actualDirection": actual_direction,
            "arrowDirection": direction,
        }
    checks = solution["checks"]
    return {
        "nodePotentials": node_readings,
        "sources": source_readings,
        "resistors": resistor_readings,
        "kclResidual": f"{_format_number(float(checks['kclResidualAmps']))} A",
        "kvlResidual": f"{_format_number(float(checks['kvlResidualVolts']))} V",
        "powerResidual": (
            f"{_format_number(float(checks['powerResidualWatts']))} W"
        ),
    }


def render_network_text(solution: Mapping[str, Any]) -> str:
    """Render the deterministic plain-text fallback from a solved network."""
    readings = _build_readings(solution)
    node_text = "；".join(
        f"{node_id} = {display}"
        for node_id, display in readings["nodePotentials"].items()
    )
    lines = [
        "多支路 DC 电路静态读数（离线确定性原型）",
        (
            "电流正方向约定：电阻电流与压降以 fromNodeId → toNodeId 为正；"
            "电源输出电流以正极流出为正，负值表示吸收功率。"
        ),
        f"节点电势（参考节点 {solution['referenceNodeId']} = 0 V）：{node_text}。",
    ]
    for source in solution["sources"]:
        source_reading = readings["sources"][str(source["id"])]
        lines.append(
            f"电压源 {source['id']}：电压 {source_reading['voltage']}，"
            f"正极 {source['positiveNodeId']}，负极 {source['negativeNodeId']}，"
            f"输出电流 {source_reading['currentOutOfPositiveTerminal']}，"
            f"输出功率 {source_reading['deliveredPower']}。"
        )
    for resistor in solution["resistors"]:
        resistor_reading = readings["resistors"][str(resistor["id"])]
        lines.append(
            f"电阻 {resistor['id']}：阻值 {resistor_reading['resistance']}，"
            f"电流 {resistor_reading['current']}"
            f"（约定 {resistor_reading['currentConvention']}），"
            f"压降 {resistor_reading['voltageDrop']}，"
            f"吸收功率 {resistor_reading['powerAbsorbed']}；"
            f"实际电流方向：{resistor_reading['actualDirection']}。"
        )
    lines.append(
        f"校验：KCL 残差 {readings['kclResidual']}；"
        f"KVL 残差 {readings['kvlResidual']}；"
        f"功率残差 {readings['powerResidual']}。"
    )
    return "\n".join(lines)


def _svg_arrow(direction: str, center_y: int) -> list[str]:
    if direction == "forward":
        return [
            (
                f'<line x1="742" y1="{center_y}" x2="782" y2="{center_y}" '
                'stroke="#1d4ed8" stroke-width="3" stroke-linecap="round"/>'
            ),
            (
                f'<polygon points="798,{center_y} 780,{center_y - 10} '
                f'780,{center_y + 10}" fill="#1d4ed8"/>'
            ),
        ]
    if direction == "reverse":
        return [
            (
                f'<line x1="758" y1="{center_y}" x2="798" y2="{center_y}" '
                'stroke="#1d4ed8" stroke-width="3" stroke-linecap="round"/>'
            ),
            (
                f'<polygon points="742,{center_y} 760,{center_y - 10} '
                f'760,{center_y + 10}" fill="#1d4ed8"/>'
            ),
        ]
    return [
        (
            f'<circle cx="770" cy="{center_y}" r="6" fill="#ffffff" '
            'stroke="#64748b" stroke-width="2"/>'
        )
    ]


def render_network_svg(solution: Mapping[str, Any]) -> str:
    """Render a static self-contained SVG schematic through the SVG allowlist."""
    readings = _build_readings(solution)
    nodes = [str(node_id) for node_id in solution["nodes"]]
    sources = list(solution["sources"])
    resistors = list(solution["resistors"])
    reference = str(solution["referenceNodeId"])
    node_rows = (len(nodes) + _NODE_COLUMNS - 1) // _NODE_COLUMNS
    nodes_top = 78
    branches_heading_y = nodes_top + node_rows * 54 + 18
    branches_top = branches_heading_y + 18
    branch_count = len(sources) + len(resistors)
    branch_step = 64
    branch_end = branches_top + branch_count * branch_step
    footer_y = branch_end + 26
    height = footer_y + 52

    parts: list[str] = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="0 0 840 {height}" role="img" '
            'aria-label="多支路直流电路静态示意图">'
        ),
        "<title>多支路直流电路静态示意图</title>",
        (
            f"<desc>节点 {len(nodes)} 个，参考节点 {reference}，"
            f"电压源 {len(sources)} 个，电阻 {len(resistors)} 个。</desc>"
        ),
        (
            f'<rect x="0" y="0" width="840" height="{height}" rx="12" '
            'fill="#f8fafc"/>'
        ),
        (
            '<text x="24" y="34" font-size="17" fill="#0f172a">'
            "多支路 DC 电路静态读数（离线确定性原型）</text>"
        ),
        (
            '<text x="24" y="58" font-size="11" fill="#334155">'
            "节点电势相对参考节点（0 V）；电阻电流与压降以 from → to 为正，"
            "箭头表示实际电流方向。</text>"
        ),
    ]

    for index, node_id in enumerate(nodes):
        column = index % _NODE_COLUMNS
        row = index // _NODE_COLUMNS
        x = 24 + column * 268
        y = nodes_top + row * 54
        display = readings["nodePotentials"][node_id]
        parts.append(
            f'<rect x="{x}" y="{y}" width="244" height="44" rx="6" '
            'fill="#ffffff" stroke="#cbd5e1" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x + 12}" y="{y + 28}" font-size="12" '
            f'fill="#0f172a">节点 {node_id}：{display}</text>'
        )

    parts.append(
        f'<text x="24" y="{branches_heading_y}" font-size="12" '
        'fill="#0f172a">支路读数（带符号电流、压降与功率）</text>'
    )

    branch_index = 0
    for source in sources:
        y = branches_top + branch_index * branch_step
        branch_index += 1
        source_reading = readings["sources"][str(source["id"])]
        parts.append(
            f'<rect x="24" y="{y}" width="792" height="52" rx="6" '
            'fill="#ffffff" stroke="#cbd5e1" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="36" y="{y + 20}" font-size="12" fill="#0f172a">'
            f"电压源 {source['id']}：+{source['positiveNodeId']} / "
            f"-{source['negativeNodeId']}，{source_reading['voltage']}</text>"
        )
        parts.append(
            f'<text x="36" y="{y + 40}" font-size="11" fill="#334155">'
            f"I_out = {source_reading['currentOutOfPositiveTerminal']}；"
            f"P = {source_reading['deliveredPower']}（正值为输出）</text>"
        )
    for resistor in resistors:
        y = branches_top + branch_index * branch_step
        branch_index += 1
        resistor_reading = readings["resistors"][str(resistor["id"])]
        parts.append(
            f'<rect x="24" y="{y}" width="792" height="52" rx="6" '
            'fill="#ffffff" stroke="#cbd5e1" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="36" y="{y + 20}" font-size="12" fill="#0f172a">'
            f"电阻 {resistor['id']}：{resistor['fromNodeId']} → "
            f"{resistor['toNodeId']}，{resistor_reading['resistance']}</text>"
        )
        parts.append(
            f'<text x="36" y="{y + 40}" font-size="11" fill="#334155">'
            f"I = {resistor_reading['current']}"
            f"（约定 {resistor_reading['currentConvention']}）；"
            f"U = {resistor_reading['voltageDrop']}；"
            f"P = {resistor_reading['powerAbsorbed']}；"
            f"实际 {resistor_reading['actualDirection']}</text>"
        )
        parts.extend(_svg_arrow(resistor_reading["arrowDirection"], y + 26))

    delivered_total = sum(
        float(item["deliveredPowerWatts"]) for item in sources
    )
    absorbed_total = sum(
        float(item["powerAbsorbedWatts"]) for item in resistors
    )
    parts.append(
        f'<text x="24" y="{footer_y}" font-size="11" fill="#334155">'
        f"功率平衡：电源输出合计 {_format_number(delivered_total)} W = "
        f"电阻吸收合计 {_format_number(absorbed_total)} W。</text>"
    )
    parts.append(
        f'<text x="24" y="{footer_y + 18}" font-size="11" fill="#334155">'
        f"校验：KCL 残差 {readings['kclResidual']}；"
        f"KVL 残差 {readings['kvlResidual']}；"
        f"功率残差 {readings['powerResidual']}。</text>"
    )
    parts.append(
        f'<text x="24" y="{footer_y + 36}" font-size="11" fill="#334155">'
        f"参考地：节点 {reference} = 0 V；箭头表示实际电流方向。</text>"
    )
    parts.append("</svg>")
    return validate_inline_svg("\n".join(parts))


def build_circuit_network(payload: Any) -> dict[str, Any]:
    """Solve one multi-branch payload and build SVG, readings and text fallback."""
    normalized = validate_multibranch_circuit(payload)
    solution = solve_circuit_network(normalized)
    svg = render_network_svg(solution)
    text = render_network_text(solution)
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
    "PRESENTATION_SCHEMA",
    "build_circuit_network",
    "render_network_svg",
    "render_network_text",
]
