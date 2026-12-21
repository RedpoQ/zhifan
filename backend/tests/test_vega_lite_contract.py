"""Offline tests for the controlled Vega-Lite subset contract and routing."""

from __future__ import annotations

import copy
import json

import pytest

from app.services.vega_lite_contract import (
    MAX_DATA_ROWS,
    MAX_DEPTH,
    MAX_SPEC_BYTES,
    VegaLiteSpecError,
    validate_vega_lite_spec,
)
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    VisualRequest,
    capability_by_id,
    resolve_schema_ref,
    route_visual,
)

BAR_SPEC = {
    "description": "两类数值对比",
    "width": 240,
    "height": 120,
    "data": {
        "values": [
            {"x": "甲", "y": 1},
            {"x": "乙", "y": 2},
        ]
    },
    "mark": "bar",
    "encoding": {
        "x": {"field": "x", "type": "nominal", "title": "类别"},
        "y": {"field": "y", "type": "quantitative", "title": "数量"},
    },
}


def _reject(spec: object) -> VegaLiteSpecError:
    with pytest.raises(VegaLiteSpecError) as captured:
        validate_vega_lite_spec(spec)
    return captured.value


def test_valid_controlled_spec_is_canonical_and_deterministic() -> None:
    canonical = validate_vega_lite_spec(BAR_SPEC)
    assert canonical == BAR_SPEC
    assert validate_vega_lite_spec(BAR_SPEC) == canonical
    assert canonical is not BAR_SPEC
    layered = {
        "data": BAR_SPEC["data"],
        "layer": [
            {"mark": "bar", "encoding": BAR_SPEC["encoding"]},
            {
                "mark": {"type": "point", "filled": True},
                "encoding": BAR_SPEC["encoding"],
            },
        ],
        "title": {"text": "分层图"},
    }
    assert validate_vega_lite_spec(layered)["layer"][1]["mark"]["type"] == "point"
    filtered = copy.deepcopy(BAR_SPEC)
    filtered["transform"] = [{"filter": {"field": "y", "gte": 1}}]
    assert validate_vega_lite_spec(filtered)["transform"][0]["filter"]["gte"] == 1


def test_external_data_image_url_and_signal_loading_is_rejected() -> None:
    external = copy.deepcopy(BAR_SPEC)
    external["data"] = {"url": "https://example.com/data.json"}
    error = _reject(external)
    assert error.code in {"forbidden_key", "external_reference_forbidden"}
    assert error.path.startswith("$.data")

    for forbidden in (
        {"href": "https://example.com/x.png"},
        {"signals": [{"name": "s", "update": "1"}]},
        {"params": [{"name": "p", "expr": "1"}]},
        {"image": "https://example.com/x.png"},
        {"url": "data:text/csv,x"},
    ):
        broken = copy.deepcopy(BAR_SPEC)
        broken["mark"] = {"type": "bar", **forbidden}
        error = _reject(broken)
        assert error.code == "forbidden_key"
        assert error.path.startswith("$.mark.")

    url_value = copy.deepcopy(BAR_SPEC)
    url_value["description"] = "see https://example.com"
    assert _reject(url_value).code == "external_reference_forbidden"

    css_url = copy.deepcopy(BAR_SPEC)
    css_url["background"] = "url(https://example.com/x.svg)"
    assert _reject(css_url).code == "external_reference_forbidden"

    unsupported_schema = copy.deepcopy(BAR_SPEC)
    unsupported_schema["$schema"] = "https://evil.example/schema.json"
    assert _reject(unsupported_schema).code == "unsupported_schema"

    allowed_schema = copy.deepcopy(BAR_SPEC)
    allowed_schema["$schema"] = "https://vega.github.io/schema/vega-lite/v6.json"
    assert validate_vega_lite_spec(allowed_schema)["$schema"].endswith("v6.json")


def test_unsupported_constructs_produce_readable_diagnostics() -> None:
    unknown_mark = copy.deepcopy(BAR_SPEC)
    unknown_mark["mark"] = "image"
    error = _reject(unknown_mark)
    assert error.code == "unsupported_mark"
    assert error.path == "$.mark"
    assert "controlled subset" in error.message
    assert error.to_dict()["code"] == "unsupported_mark"

    unknown_channel = copy.deepcopy(BAR_SPEC)
    unknown_channel["encoding"]["shape"] = {"field": "x"}
    unknown_channel["encoding"]["href"] = {"field": "x"}
    error = _reject(unknown_channel)
    assert error.code == "forbidden_key"
    assert error.path == "$.encoding.href"

    calculate = copy.deepcopy(BAR_SPEC)
    calculate["transform"] = [{"calculate": "datum.y * 2", "as": "z"}]
    error = _reject(calculate)
    assert error.code in {"forbidden_key", "unsupported_transform"}
    assert error.path.startswith("$.transform")

    string_filter = copy.deepcopy(BAR_SPEC)
    string_filter["transform"] = [{"filter": "datum.y > 1"}]
    assert _reject(string_filter).code == "unsupported_filter"

    no_mark = copy.deepcopy(BAR_SPEC)
    del no_mark["mark"]
    assert _reject(no_mark).code == "spec_mark_missing"

    assert _reject(["not", "object"]).code == "spec_not_object"
    assert _reject({"mark": "bar", "data": {"values": [{"x": float("nan")}]}}).code in {
        "spec_not_json",
        "non_finite_number",
    }


def test_resource_bounds_reject_oversized_specs() -> None:
    huge = copy.deepcopy(BAR_SPEC)
    huge["description"] = "a" * 5000
    assert _reject(huge).code == "string_too_long"

    too_large_payload = copy.deepcopy(BAR_SPEC)
    too_large_payload["usermeta"] = {f"k{index}": "a" * 1900 for index in range(18)}
    serialized_size = len(
        json.dumps(too_large_payload, ensure_ascii=False, separators=(",", ":"))
    )
    assert serialized_size > MAX_SPEC_BYTES
    assert _reject(too_large_payload).code == "spec_too_large"

    too_large = copy.deepcopy(BAR_SPEC)
    too_large["data"]["values"] = [
        {"x": f"r{index}", "y": index} for index in range(MAX_DATA_ROWS + 1)
    ]
    assert _reject(too_large).code == "max_data_rows_exceeded"

    deep_value: object = 1
    for _ in range(MAX_DEPTH + 2):
        deep_value = [deep_value]
    deep = copy.deepcopy(BAR_SPEC)
    deep["usermeta"] = {"nested": deep_value}
    assert _reject(deep).code == "max_depth_exceeded"

    wide_rows = {
        "data": {
            "values": [
                {f"f{field}": field for field in range(20)}
                for _ in range(MAX_DATA_ROWS)
            ]
        },
        "mark": "bar",
        "encoding": {"x": {"field": "f0", "type": "nominal"}},
    }
    assert _reject(wide_rows).code == "max_nodes_exceeded"

    many_rows = copy.deepcopy(BAR_SPEC)
    many_rows["data"]["values"] = [{"x": "a", "y": 1}] * (MAX_DATA_ROWS + 1)
    assert _reject(many_rows).code == "max_data_rows_exceeded"


def test_registry_capability_routes_and_schema_ref_resolves() -> None:
    capability = capability_by_id("vega_lite.chart")
    assert capability is not None
    assert capability.needs == ("declarative_chart", "vega_lite_chart")
    assert capability.compute_owner == "frontend/src/lib/visual/vega-lite-renderer.ts"
    assert capability.schema_ref == "vega_lite_controlled_subset"
    assert capability.fallback_ids == (
        "explainer.static_svg",
        "explainer.steps",
        "text.markdown",
    )
    target = resolve_schema_ref(capability.schema_ref)
    assert target.validators[0].module == "app.services.vega_lite_contract"
    assert target.validators[0].attribute == "validate_vega_lite_spec"
    assert any(item.id == "vega_lite.chart" for item in DEFAULT_REGISTRY)


def test_route_selects_controlled_chart_and_falls_back_explicitly() -> None:
    selected = route_visual(VisualRequest(need="declarative_chart"))
    assert selected.capability_id == "vega_lite.chart"
    assert selected.fallback_used is False
    assert selected.interaction == "none"
    assert selected.compute_owner == "frontend/src/lib/visual/vega-lite-renderer.ts"
    assert "capability_negotiated" in selected.reason_codes

    determined = route_visual(
        VisualRequest(need="vega_lite_chart", requires_deterministic_compute=True)
    )
    assert determined.capability_id == "vega_lite.chart"

    unavailable = route_visual(
        VisualRequest(
            need="declarative_chart",
            available=frozenset(
                {"explainer.static_svg", "explainer.steps", "text.markdown"}
            ),
        )
    )
    assert unavailable.fallback_used is True
    assert unavailable.capability_id == "explainer.steps"
    assert "capability_unavailable" in unavailable.unmet_requirements
    assert "fallback_applied" in unavailable.reason_codes

    submission = route_visual(
        VisualRequest(need="declarative_chart", requires_submission=True)
    )
    assert submission.fallback_used is True
    assert "requires_submission" in submission.unmet_requirements
    assert submission.capability_id == "explainer.static_svg"

    no_available = route_visual(
        VisualRequest(need="declarative_chart", available=frozenset())
    )
    assert no_available.capability_id is None
    assert "no_fallback_available" in no_available.unmet_requirements

def test_tooltip_forms_are_supported_consistently() -> None:
    tooltip_field = copy.deepcopy(BAR_SPEC)
    tooltip_field["encoding"]["tooltip"] = {"field": "y", "type": "quantitative"}
    assert (
        validate_vega_lite_spec(tooltip_field)["encoding"]["tooltip"]["field"] == "y"
    )

    tooltip_flags = copy.deepcopy(BAR_SPEC)
    tooltip_flags["mark"] = {"type": "bar", "tooltip": True}
    tooltip_flags["encoding"]["y"]["tooltip"] = True
    assert validate_vega_lite_spec(tooltip_flags)["mark"]["tooltip"] is True

    tooltip_bool = copy.deepcopy(BAR_SPEC)
    tooltip_bool["encoding"]["tooltip"] = True
    assert validate_vega_lite_spec(tooltip_bool)["encoding"]["tooltip"] is True

    tooltip_content = copy.deepcopy(BAR_SPEC)
    tooltip_content["encoding"]["tooltip"] = {"content": "data"}
    assert (
        validate_vega_lite_spec(tooltip_content)["encoding"]["tooltip"]["content"]
        == "data"
    )

    bad_content = copy.deepcopy(BAR_SPEC)
    bad_content["encoding"]["tooltip"] = {"content": "expr"}
    assert _reject(bad_content).code == "invalid_tooltip"

    bad_flag = copy.deepcopy(BAR_SPEC)
    bad_flag["encoding"]["y"]["tooltip"] = "yes"
    assert _reject(bad_flag).code == "invalid_tooltip"

    misplaced_content = copy.deepcopy(BAR_SPEC)
    misplaced_content["encoding"]["y"]["content"] = "data"
    assert _reject(misplaced_content).code == "unsupported_key"

    unknown_key = copy.deepcopy(BAR_SPEC)
    unknown_key["encoding"]["y"]["bogus"] = 1
    assert _reject(unknown_key).code == "unsupported_key"


def test_zero_pixel_combinations_are_rejected_but_valid_marks_remain() -> None:
    bar_log = copy.deepcopy(BAR_SPEC)
    bar_log["encoding"]["y"]["scale"] = {"type": "log"}
    error = _reject(bar_log)
    assert error.code == "zero_pixel_combination"
    assert error.path == "$.encoding.y.scale.type"

    area_log = copy.deepcopy(BAR_SPEC)
    area_log["mark"] = "area"
    area_log["data"]["values"] = [{"x": 1, "y": 1}, {"x": 10, "y": 2}]
    area_log["encoding"]["x"] = {
        "field": "x",
        "type": "quantitative",
        "scale": {"type": "log"},
    }
    assert _reject(area_log).code == "zero_pixel_combination"

    layered = {
        "data": BAR_SPEC["data"],
        "encoding": {
            "y": {
                "field": "y",
                "type": "quantitative",
                "scale": {"type": "log"},
            }
        },
        "layer": [
            {"mark": "bar", "encoding": {"x": {"field": "x", "type": "nominal"}}}
        ],
    }
    assert _reject(layered).code == "zero_pixel_combination"

    line_log = copy.deepcopy(BAR_SPEC)
    line_log["mark"] = "line"
    line_log["encoding"]["y"]["scale"] = {"type": "log"}
    assert (
        validate_vega_lite_spec(line_log)["encoding"]["y"]["scale"]["type"] == "log"
    )
    assert validate_vega_lite_spec(BAR_SPEC)["mark"] == "bar"

