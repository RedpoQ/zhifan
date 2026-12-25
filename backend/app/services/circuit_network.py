"""Multi-branch DC circuit static contract and deterministic solver (#1090).

This module is a pure offline service with no persisted state and no product
route. It owns the closed-set declarative network payload for ideal voltage
sources and resistors with an explicit reference node, and the deterministic
modified nodal analysis solver for node potentials, signed branch currents,
power and KCL/KVL residuals. Static SVG and text presentation live in
``circuit_network_presentation``.

Frozen sign and direction conventions:

* Node potentials are volts relative to ``referenceNodeId``, which is 0 V. The
  reference node is mandatory: an omitted or unknown reference is refused rather
  than guessed.
* Each ideal voltage source enforces ``V(positiveNodeId) - V(negativeNodeId) =
  voltageVolts`` with ``voltageVolts > 0``. Its reported current is positive when
  leaving the positive terminal into the external network, and its reported
  delivered power is ``voltageVolts * current`` so an absorbing source reports a
  negative current and negative delivered power.
* Each resistor current and voltage drop is positive from ``fromNodeId`` to
  ``toNodeId``: ``currentAmps = (V(from) - V(to)) / resistanceOhms`` and
  ``voltageDropVolts = V(from) - V(to)``. Absorbed power is always
  ``currentAmps * voltageDropVolts`` (non-negative).
* The network equations are KCL at every non-reference node plus one voltage
  constraint per source. A singular or non-unique system is refused with
  ``SINGULAR_NETWORK`` instead of returning guessed potentials.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from app.services.circuit_static import CircuitContractError

PAYLOAD_SCHEMA = "circuit-static/v2"
SOLUTION_SCHEMA = "circuit-static-solution/v2"
MAX_NODES = 12
MAX_SOURCES = 6
MAX_RESISTORS = 24
MAX_VOLTAGE_VOLTS = 1000.0
MIN_RESISTANCE_OHMS = 0.001
MAX_RESISTANCE_OHMS = 1000000.0

_PAYLOAD_KEYS = frozenset(
    {"schema", "nodes", "referenceNodeId", "sources", "resistors"}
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
_PIVOT_TOLERANCE = 1e-12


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
    value: Any, node_ids: tuple[str, ...], *, code: str, label: str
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


def _parse_nodes(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list) or not (2 <= len(raw) <= MAX_NODES):
        raise CircuitContractError(
            "INVALID_NODES",
            f"nodes must be a list of between 2 and {MAX_NODES} nodes",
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
    return tuple(ids)


def _parse_source(
    raw: Any, node_ids: tuple[str, ...]
) -> dict[str, Any]:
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


def _parse_resistor(
    raw: Any, node_ids: tuple[str, ...]
) -> dict[str, Any]:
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


def _parse_sources(
    raw: Any, node_ids: tuple[str, ...]
) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not (1 <= len(raw) <= MAX_SOURCES):
        raise CircuitContractError(
            "INVALID_SOURCES",
            f"sources must be a list of between 1 and {MAX_SOURCES} sources",
        )
    return [_parse_source(item, node_ids) for item in raw]


def _parse_resistors(
    raw: Any, node_ids: tuple[str, ...]
) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not (1 <= len(raw) <= MAX_RESISTORS):
        raise CircuitContractError(
            "INVALID_RESISTORS",
            f"resistors must be a list of between 1 and {MAX_RESISTORS} resistors",
        )
    return [_parse_resistor(item, node_ids) for item in raw]


def validate_multibranch_circuit(payload: Any) -> dict[str, Any]:
    """Validate the closed-set multi-branch payload and return normalized input."""
    data = _require_mapping(payload, code="PAYLOAD_TYPE", label="payload")
    _require_exact_keys(data, _PAYLOAD_KEYS, "payload")
    schema = data["schema"]
    if schema != PAYLOAD_SCHEMA:
        raise CircuitContractError(
            "SCHEMA_MISMATCH", f"schema must be {PAYLOAD_SCHEMA!r}"
        )
    node_ids = _parse_nodes(data["nodes"])
    reference = data["referenceNodeId"]
    if not isinstance(reference, str) or reference not in node_ids:
        raise CircuitContractError(
            "INVALID_REFERENCE_NODE",
            "referenceNodeId must reference one of the declared nodes",
        )
    sources = _parse_sources(data["sources"], node_ids)
    resistors = _parse_resistors(data["resistors"], node_ids)
    all_ids = (
        tuple(node_ids)
        + tuple(item["id"] for item in sources)
        + tuple(item["id"] for item in resistors)
    )
    if len(set(all_ids)) != len(all_ids):
        raise CircuitContractError(
            "ID_COLLISION",
            "node, source and resistor ids must be distinct",
        )
    return {
        "schema": PAYLOAD_SCHEMA,
        "nodes": [{"id": node_id} for node_id in node_ids],
        "referenceNodeId": reference,
        "sources": sources,
        "resistors": resistors,
    }


def _tidy(value: float) -> float:
    if abs(value) < _ZERO_TOLERANCE:
        return 0.0
    return value


def _solve_linear_system(
    matrix: list[list[float]], rhs: list[float]
) -> list[float]:
    size = len(rhs)
    if size == 0:
        return []
    augmented = [row[:] + [rhs[index]] for index, row in enumerate(matrix)]
    scale = max(abs(value) for row in matrix for value in row)
    if scale == 0:
        raise CircuitContractError(
            "SINGULAR_NETWORK",
            "network equations are singular and have no unique solution",
        )
    threshold = _PIVOT_TOLERANCE * scale
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) <= threshold:
            raise CircuitContractError(
                "SINGULAR_NETWORK",
                "network equations are singular and have no unique solution",
            )
        if pivot != column:
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        pivot_value = augmented[column][column]
        for row in range(column + 1, size):
            factor = augmented[row][column] / pivot_value
            if factor == 0:
                continue
            augmented[row][column] = 0.0
            for cell in range(column + 1, size + 1):
                augmented[row][cell] -= factor * augmented[column][cell]
    solution = [0.0] * size
    for row in range(size - 1, -1, -1):
        total = augmented[row][size]
        for column in range(row + 1, size):
            total -= augmented[row][column] * solution[column]
        solution[row] = total / augmented[row][row]
    return solution


def _node_residuals(
    node_ids: tuple[str, ...],
    potentials: Mapping[str, float],
    sources: list[dict[str, Any]],
    source_currents: Mapping[str, float],
    resistors: list[dict[str, Any]],
) -> dict[str, float]:
    residuals = dict.fromkeys(node_ids, 0.0)
    for resistor in resistors:
        from_node = str(resistor["fromNodeId"])
        to_node = str(resistor["toNodeId"])
        current = (potentials[from_node] - potentials[to_node]) / float(
            resistor["resistanceOhms"]
        )
        residuals[from_node] += current
        residuals[to_node] -= current
    for source in sources:
        current = source_currents[str(source["id"])]
        residuals[str(source["positiveNodeId"])] -= current
        residuals[str(source["negativeNodeId"])] += current
    return {node_id: _tidy(value) for node_id, value in residuals.items()}


def solve_circuit_network(payload: Any) -> dict[str, Any]:
    """Validate and solve the multi-branch network deterministically."""
    normalized = validate_multibranch_circuit(payload)
    node_ids = tuple(node["id"] for node in normalized["nodes"])
    reference = str(normalized["referenceNodeId"])
    sources = list(normalized["sources"])
    resistors = list(normalized["resistors"])
    non_reference = [node_id for node_id in node_ids if node_id != reference]
    node_index = {node_id: index for index, node_id in enumerate(non_reference)}
    source_offset = len(non_reference)
    size = source_offset + len(sources)

    matrix = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for resistor in resistors:
        conductance = 1.0 / float(resistor["resistanceOhms"])
        from_node = str(resistor["fromNodeId"])
        to_node = str(resistor["toNodeId"])
        if from_node != reference:
            from_index = node_index[from_node]
            matrix[from_index][from_index] += conductance
            if to_node != reference:
                matrix[from_index][node_index[to_node]] -= conductance
        if to_node != reference:
            to_index = node_index[to_node]
            matrix[to_index][to_index] += conductance
            if from_node != reference:
                matrix[to_index][node_index[from_node]] -= conductance
    for position, source in enumerate(sources):
        column = source_offset + position
        positive = str(source["positiveNodeId"])
        negative = str(source["negativeNodeId"])
        if positive != reference:
            matrix[node_index[positive]][column] -= 1.0
        if negative != reference:
            matrix[node_index[negative]][column] += 1.0
        equation = source_offset + position
        if positive != reference:
            matrix[equation][node_index[positive]] += 1.0
        if negative != reference:
            matrix[equation][node_index[negative]] -= 1.0
        rhs[equation] = float(source["voltageVolts"])

    solved = _solve_linear_system(matrix, rhs)
    potentials: dict[str, float] = {reference: 0.0}
    for node_id in node_ids:
        if node_id != reference:
            potentials[node_id] = _tidy(solved[node_index[node_id]])
    source_currents = {
        str(source["id"]): _tidy(solved[source_offset + position])
        for position, source in enumerate(sources)
    }

    source_solutions: list[dict[str, Any]] = []
    for source in sources:
        source_id = str(source["id"])
        voltage = float(source["voltageVolts"])
        current = source_currents[source_id]
        source_solutions.append(
            {
                "id": source_id,
                "positiveNodeId": str(source["positiveNodeId"]),
                "negativeNodeId": str(source["negativeNodeId"]),
                "voltageVolts": voltage,
                "currentOutOfPositiveTerminalAmps": current,
                "deliveredPowerWatts": _tidy(voltage * current),
            }
        )

    resistor_solutions: list[dict[str, Any]] = []
    for resistor in resistors:
        from_node = str(resistor["fromNodeId"])
        to_node = str(resistor["toNodeId"])
        resistance = float(resistor["resistanceOhms"])
        voltage_drop = _tidy(potentials[from_node] - potentials[to_node])
        current = _tidy(voltage_drop / resistance)
        absorbed_power = _tidy(current * voltage_drop)
        if current < 0:
            actual_from, actual_to = to_node, from_node
        else:
            actual_from, actual_to = from_node, to_node
        resistor_solutions.append(
            {
                "id": str(resistor["id"]),
                "fromNodeId": from_node,
                "toNodeId": to_node,
                "resistanceOhms": resistance,
                "currentAmps": current,
                "voltageDropVolts": voltage_drop,
                "powerAbsorbedWatts": absorbed_power,
                "actualCurrentFromNodeId": actual_from,
                "actualCurrentToNodeId": actual_to,
            }
        )

    residuals = _node_residuals(
        node_ids, potentials, sources, source_currents, resistors
    )
    kcl_residual = _tidy(
        max((abs(value) for value in residuals.values()), default=0.0)
    )
    source_voltage_residuals = {
        str(item["id"]): _tidy(
            abs(
                potentials[str(item["positiveNodeId"])]
                - potentials[str(item["negativeNodeId"])]
                - float(item["voltageVolts"])
            )
        )
        for item in source_solutions
    }
    kvl_residual = _tidy(
        max(
            (abs(value) for value in source_voltage_residuals.values()),
            default=0.0,
        )
    )
    delivered_total = sum(
        float(item["deliveredPowerWatts"]) for item in source_solutions
    )
    absorbed_total = sum(
        float(item["powerAbsorbedWatts"]) for item in resistor_solutions
    )
    power_residual = _tidy(abs(delivered_total - absorbed_total))

    return {
        "schema": SOLUTION_SCHEMA,
        "nodes": list(node_ids),
        "referenceNodeId": reference,
        "nodePotentialsVolts": potentials,
        "sources": source_solutions,
        "resistors": resistor_solutions,
        "checks": {
            "kclResidualAmps": kcl_residual,
            "nodeCurrentResidualsAmps": residuals,
            "kvlResidualVolts": kvl_residual,
            "sourceVoltageResidualsVolts": source_voltage_residuals,
            "powerResidualWatts": power_residual,
        },
        "conventions": {
            "nodePotential": "volts_relative_to_reference_node_at_zero",
            "resistorCurrent": "positive_from_fromNodeId_to_toNodeId",
            "resistorVoltageDrop": "positive_from_fromNodeId_to_toNodeId",
            "sourceCurrent": "positive_out_of_positiveNodeId_into_external_network",
            "sourcePower": "positive_when_delivering_negative_when_absorbing",
        },
    }


__all__ = [
    "MAX_NODES",
    "MAX_RESISTANCE_OHMS",
    "MAX_RESISTORS",
    "MAX_SOURCES",
    "MAX_VOLTAGE_VOLTS",
    "MIN_RESISTANCE_OHMS",
    "PAYLOAD_SCHEMA",
    "SOLUTION_SCHEMA",
    "CircuitContractError",
    "solve_circuit_network",
    "validate_multibranch_circuit",
]
