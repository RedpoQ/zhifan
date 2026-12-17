"""Relation and vector scene contracts for the generic explainer (#132, #886)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from app.services.explainer_generic_contract_base import (
    CURVE_ID_RE as _CURVE_ID_RE,
    CURVE_LABEL_LENGTH as _CURVE_LABEL_LENGTH,
    KEYPOINT_LABEL_LENGTH as _KEYPOINT_LABEL_LENGTH,
    MAX_RELATION_KEYPOINTS as _MAX_RELATION_KEYPOINTS,
    MAX_RELATION_READOUTS as _MAX_RELATION_READOUTS,
    MAX_RELATION_SERIES as _MAX_RELATION_SERIES,
    MAX_RELATION_VARIABLES as _MAX_RELATION_VARIABLES,
    MAX_VARIABLE_STEP as _MAX_VARIABLE_STEP,
    MIN_RELATION_VARIABLES as _MIN_RELATION_VARIABLES,
    MIN_VARIABLE_STEP as _MIN_VARIABLE_STEP,
    READOUT_ID_RE as _READOUT_ID_RE,
    READOUT_LABEL_LENGTH as _READOUT_LABEL_LENGTH,
    VARIABLE_ID_RE as _VARIABLE_ID_RE,
    VARIABLE_LABEL_LENGTH as _VARIABLE_LABEL_LENGTH,
    GenericContractError,
    check_keys as _check_keys,
    mapping as _mapping,
    number as _number,
    optional_text as _optional_text,
    text as _text,
)
from app.services.explainer_generic_formula import (
    RELATION_SAMPLES,
    FormulaError,
    parse_formula,
)

GENERIC_KIND_RELATION = "relation"
GENERIC_KIND_VECTOR = "vector"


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


def _parse_variables(
    scene: Mapping[str, Any], code: str, min_count: int, max_count: int
) -> list[dict[str, Any]]:
    raw = scene.get("variables")
    if not isinstance(raw, list) or not (min_count <= len(raw) <= max_count):
        raise GenericContractError(code)
    variables: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, code)
        _check_keys(
            item,
            frozenset({"id", "label", "min", "max", "step", "value"}),
            frozenset({"unit"}),
            code,
        )
        variable_id = item.get("id")
        if not isinstance(variable_id, str) or not _VARIABLE_ID_RE.match(variable_id):
            raise GenericContractError(code)
        if variable_id in seen:
            raise GenericContractError(code)
        seen.add(variable_id)
        label = _text(item.get("label"), _VARIABLE_LABEL_LENGTH, code)
        low = _number(item.get("min"), code)
        high = _number(item.get("max"), code)
        step = _number(item.get("step"), code)
        value = _number(item.get("value"), code)
        if not (low < high) or high - low < step:
            raise GenericContractError(code)
        if not (_MIN_VARIABLE_STEP <= step <= _MAX_VARIABLE_STEP):
            raise GenericContractError(code)
        if not (low <= value <= high):
            raise GenericContractError(code)
        low, high = _align_slider_bounds(low, high, step, value)
        entry: dict[str, Any] = {
            "id": variable_id,
            "label": label,
            "min": low,
            "max": high,
            "step": step,
            "value": value,
        }
        unit = _optional_text(item.get("unit"), 8, code)
        if unit:
            entry["unit"] = unit
        variables.append(entry)
    return variables


def _parse_relation_variables(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    return _parse_variables(
        scene,
        "relation:variables",
        _MIN_RELATION_VARIABLES,
        _MAX_RELATION_VARIABLES,
    )


def _parse_domain(scene: Mapping[str, Any], code: str) -> dict[str, float]:
    raw = _mapping(scene.get("domain"), code)
    _check_keys(
        raw,
        frozenset({"xMin", "xMax", "yMin", "yMax"}),
        frozenset(),
        code,
    )
    domain = {key: _number(raw.get(key), code) for key in raw}
    if not (domain["xMin"] < domain["xMax"]) or not (domain["yMin"] < domain["yMax"]):
        raise GenericContractError(code)
    return {
        "xMin": domain["xMin"],
        "xMax": domain["xMax"],
        "yMin": domain["yMin"],
        "yMax": domain["yMax"],
    }


def _parse_relation_domain(scene: Mapping[str, Any]) -> dict[str, float]:
    return _parse_domain(scene, "relation:domain")


def _parse_relation_plot(
    scene: Mapping[str, Any], variable_ids: set[str]
) -> dict[str, str]:
    raw = _mapping(scene.get("plot"), "relation:plot")
    _check_keys(
        raw,
        frozenset({"xVariable", "expression"}),
        frozenset({"xLabel", "yLabel", "id", "label"}),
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
    if raw.get("id") is not None:
        curve_id = raw.get("id")
        if not isinstance(curve_id, str) or not _CURVE_ID_RE.match(curve_id):
            raise GenericContractError("relation:plot")
        plot["id"] = curve_id
    curve_label = _optional_text(raw.get("label"), _CURVE_LABEL_LENGTH, "relation:plot")
    if curve_label:
        plot["label"] = curve_label
    return plot


def _parse_relation_series(
    scene: Mapping[str, Any],
    variable_ids: set[str],
    x_variable: str,
    primary_id: str,
) -> list[dict[str, str]]:
    raw = scene.get("series")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_RELATION_SERIES:
        raise GenericContractError("relation:series")
    series: list[dict[str, str]] = []
    seen: set[str] = {primary_id}
    for item in raw:
        item = _mapping(item, "relation:series")
        _check_keys(
            item,
            frozenset({"id", "label", "expression"}),
            frozenset(),
            "relation:series",
        )
        curve_id = item.get("id")
        if not isinstance(curve_id, str) or not _CURVE_ID_RE.match(curve_id):
            raise GenericContractError("relation:series")
        if curve_id in seen:
            raise GenericContractError("relation:series")
        seen.add(curve_id)
        label = _text(item.get("label"), _CURVE_LABEL_LENGTH, "relation:series")
        expression = item.get("expression")
        try:
            formula = parse_formula(expression, variable_ids | {x_variable})
        except FormulaError as exc:
            raise GenericContractError("relation:series") from exc
        if x_variable not in formula.names:
            raise GenericContractError("relation:series")
        series.append(
            {"id": curve_id, "label": label, "expression": formula.expression}
        )
    return series


def _parse_relation_keypoints(
    scene: Mapping[str, Any], curve_ids: set[str]
) -> list[dict[str, Any]]:
    raw = scene.get("keypoints")
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > _MAX_RELATION_KEYPOINTS:
        raise GenericContractError("relation:keypoints")
    keypoints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        item = _mapping(item, "relation:keypoints")
        _check_keys(
            item,
            frozenset({"id", "label", "curves"}),
            frozenset(),
            "relation:keypoints",
        )
        keypoint_id = item.get("id")
        if not isinstance(keypoint_id, str) or not _READOUT_ID_RE.match(keypoint_id):
            raise GenericContractError("relation:keypoints")
        if keypoint_id in seen:
            raise GenericContractError("relation:keypoints")
        seen.add(keypoint_id)
        label = _text(
            item.get("label"), _KEYPOINT_LABEL_LENGTH, "relation:keypoints"
        )
        curves = item.get("curves")
        if not isinstance(curves, list) or len(curves) != 2:
            raise GenericContractError("relation:keypoints")
        left, right = curves[0], curves[1]
        if (
            not isinstance(left, str)
            or not isinstance(right, str)
            or left == right
            or left not in curve_ids
            or right not in curve_ids
        ):
            raise GenericContractError("relation:keypoints")
        keypoints.append({"id": keypoint_id, "label": label, "curves": [left, right]})
    return keypoints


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


def _validate_curve_samples(
    expression: str,
    x_variable: str,
    initial_values: Mapping[str, float],
    domain: Mapping[str, float],
    code: str,
) -> None:
    try:
        formula = parse_formula(
            expression, set(initial_values) | {x_variable}
        )
    except FormulaError as exc:
        raise GenericContractError(code) from exc
    for index in range(RELATION_SAMPLES + 1):
        ratio = index / RELATION_SAMPLES
        x = domain["xMin"] + (domain["xMax"] - domain["xMin"]) * ratio
        scope = {**initial_values, x_variable: x}
        try:
            formula.evaluate(scope)
        except FormulaError as exc:
            raise GenericContractError(code) from exc


def parse_relation_scene(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"variables", "plot", "domain"}),
        frozenset({"readouts", "series", "keypoints"}),
        "relation:scene",
    )
    variables = _parse_relation_variables(scene)
    variable_ids = {entry["id"] for entry in variables}
    initial_values = {entry["id"]: entry["value"] for entry in variables}
    domain = _parse_relation_domain(scene)
    plot = _parse_relation_plot(scene, variable_ids)
    primary_id = plot.get("id", "main")
    series = _parse_relation_series(
        scene, variable_ids, plot["xVariable"], primary_id
    )
    curve_ids = {primary_id} | {entry["id"] for entry in series}
    keypoints = _parse_relation_keypoints(scene, curve_ids)
    readouts = _parse_relation_readouts(scene, variable_ids, initial_values)
    _validate_curve_samples(
        plot["expression"],
        plot["xVariable"],
        initial_values,
        domain,
        "relation:plot",
    )
    for entry in series:
        _validate_curve_samples(
            entry["expression"],
            plot["xVariable"],
            initial_values,
            domain,
            "relation:series",
        )
    parsed: dict[str, Any] = {
        "kind": GENERIC_KIND_RELATION,
        "variables": variables,
        "plot": plot,
        "readouts": readouts,
        "domain": domain,
    }
    if series:
        parsed["series"] = series
    if keypoints:
        parsed["keypoints"] = keypoints
    return parsed


def parse_vector_scene(scene: Mapping[str, Any]) -> dict[str, Any]:
    _check_keys(
        scene,
        frozenset({"variables", "vector", "domain"}),
        frozenset(),
        "vector:scene",
    )
    variables = _parse_variables(scene, "vector:variables", 2, 2)
    variable_ids = {entry["id"] for entry in variables}
    raw = _mapping(scene.get("vector"), "vector:vector")
    _check_keys(
        raw,
        frozenset({"xVariable", "yVariable"}),
        frozenset({"angleUnit"}),
        "vector:vector",
    )
    x_variable = raw.get("xVariable")
    y_variable = raw.get("yVariable")
    if (
        not isinstance(x_variable, str)
        or not isinstance(y_variable, str)
        or x_variable == y_variable
        or x_variable not in variable_ids
        or y_variable not in variable_ids
    ):
        raise GenericContractError("vector:vector")
    angle_unit = raw.get("angleUnit", "deg")
    if angle_unit not in ("deg", "rad"):
        raise GenericContractError("vector:vector")
    domain = _parse_domain(scene, "vector:domain")
    if not (
        domain["xMin"] <= 0 <= domain["xMax"]
        and domain["yMin"] <= 0 <= domain["yMax"]
    ):
        raise GenericContractError("vector:domain")
    return {
        "kind": GENERIC_KIND_VECTOR,
        "variables": variables,
        "vector": {
            "xVariable": x_variable,
            "yVariable": y_variable,
            "angleUnit": angle_unit,
        },
        "domain": domain,
    }


