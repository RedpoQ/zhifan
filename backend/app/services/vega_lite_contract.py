"""Controlled offline Vega-Lite JSON subset validation.

This module is the backend contract owner for declarative chart specs rendered
offline by the frontend vega-interpreter module. It accepts only an explicit
JSON subset with inline data, rejects external data/image/URL loaders, signals,
expressions and interactive parameters, and enforces deterministic resource
bounds. It never renders, writes state, opens a network connection or calls a
model.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

MAX_SPEC_BYTES = 32768
MAX_NODES = 4000
MAX_DEPTH = 24
MAX_DATA_ROWS = 200
MAX_DATA_FIELDS = 64
MAX_STRING_LENGTH = 4000
MAX_UNIT_NESTING = 8

ALLOWED_SCHEMAS = frozenset(
    {
        "https://vega.github.io/schema/vega-lite/v5.json",
        "https://vega.github.io/schema/vega-lite/v6.json",
    }
)

FORBIDDEN_KEYS = frozenset(
    {
        "url", "href", "src", "xlink:href", "image", "images", "loader",
        "signal", "signals", "on", "events", "params", "param", "selection",
        "expr", "expression", "calculate", "lookup", "sequence", "geojson",
        "projection", "encode", "update", "condition",
    }
)

MARK_TYPES = frozenset(
    {
        "bar", "line", "area", "point", "circle", "square", "tick",
        "rule", "text", "rect", "arc",
    }
)

MARK_KEYS = frozenset(
    {
        "type", "color", "opacity", "size", "strokeWidth", "filled",
        "interpolate", "point", "innerRadius", "outerRadius", "cornerRadius",
        "padAngle", "fontSize", "fontWeight", "align", "baseline", "dx", "dy",
        "orient", "clip", "tooltip",
    }
)

ENCODING_CHANNELS = frozenset(
    {
        "x", "y", "x2", "y2", "color", "fill", "stroke", "size", "opacity",
        "shape", "theta", "radius", "text", "tooltip", "order", "detail",
    }
)

ENCODING_DEF_KEYS = frozenset(
    {
        "field", "type", "aggregate", "title", "bin", "timeUnit", "stack",
        "scale", "axis", "legend", "format", "sort", "value", "datum",
        "content", "tooltip",
    }
)

ENCODING_TYPES = frozenset({"quantitative", "nominal", "ordinal", "temporal"})

AGGREGATES = frozenset(
    {
        "count", "valid", "missing", "distinct", "sum", "product", "mean",
        "average", "variance", "variancep", "stdev", "stdevp", "stderr",
        "median", "q1", "q3", "ci0", "ci1", "min", "max", "argmin", "argmax",
    }
)

TOP_LEVEL_KEYS = frozenset(
    {
        "$schema", "description", "title", "name", "width", "height",
        "padding", "background", "autosize", "usermeta", "data", "datasets",
        "mark", "encoding", "transform", "layer", "hconcat", "vconcat",
        "resolve", "config", "view", "spacing", "bounds", "center", "columns",
        "align",
    }
)

UNIT_KEYS = frozenset(
    {
        "title", "description", "name", "width", "height", "background",
        "data", "datasets", "mark", "encoding", "transform", "view", "usermeta",
    }
)

TRANSFORM_KINDS = frozenset({"aggregate", "filter", "fold"})
FILTER_KEYS = frozenset(
    {"field", "equal", "lt", "lte", "gt", "gte", "oneOf", "range", "valid"}
)
SCALE_KEYS = frozenset(
    {
        "domain", "range", "type", "zero", "nice", "scheme", "clamp",
        "padding", "round", "reverse", "extent", "paddingInner", "paddingOuter",
        "align", "base", "exponent", "constant",
    }
)
AXIS_KEYS = frozenset(
    {
        "title", "format", "labelAngle", "labelLimit", "labelOverlap", "grid",
        "orient", "tickCount", "values", "domain", "labelFontSize",
        "titleFontSize", "ticks", "labels", "direction", "labelPadding",
        "titlePadding", "offset", "tickSize",
    }
)
LEGEND_KEYS = frozenset(
    {
        "title", "orient", "direction", "columns", "symbolType", "format",
        "labelLimit", "gradientLength", "gradientThickness",
    }
)
BIN_KEYS = frozenset(
    {
        "maxbins", "step", "extent", "anchor", "base", "divide", "minstep",
        "nice", "binned",
    }
)
CONFIG_KEYS = frozenset(
    {
        "axis", "legend", "mark", "view", "scale", "font", "background",
        "padding", "title",
    }
)
TITLE_KEYS = frozenset(
    {"text", "subtitle", "anchor", "offset", "orient", "fontSize", "color", "align"}
)
AUTOSIZE_KEYS = frozenset({"type", "contains", "resize", "align"})
POINT_KEYS = frozenset({"filled", "opacity", "color", "size", "shape"})
TOOLTIP_CONTENTS = frozenset({"encoding", "data"})
ZERO_PIXEL_MARKS = frozenset({"bar", "area", "rect"})
ZERO_PIXEL_CHANNELS = frozenset({"x", "y", "x2", "y2"})

_EXTERNAL_SCHEME_RE = re.compile(
    r"(?i)(?:https?://|file://|data:|blob:|javascript:|vbscript:|url\s*\()"
)
_KEY_RE = re.compile(r"^[^\x00-\x1f]+$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class VegaLiteSpecError(ValueError):
    """A diagnostic for a spec outside the controlled Vega-Lite subset."""

    def __init__(self, code: str, message: str, path: str = "$") -> None:
        self.code = code
        self.path = path
        self.message = message
        super().__init__(f"{code} at {path}: {message}")

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


def _fail(code: str, path: str, message: str) -> None:
    raise VegaLiteSpecError(code, message, path)


def _check_string(value: str, path: str) -> None:
    if len(value) > MAX_STRING_LENGTH:
        _fail(
            "string_too_long",
            path,
            f"string length {len(value)} exceeds {MAX_STRING_LENGTH}",
        )
    if _CONTROL_RE.search(value):
        _fail("control_character", path, "string contains a control character")
    if path == "$.$schema":
        if value not in ALLOWED_SCHEMAS:
            _fail(
                "unsupported_schema",
                path,
                "only the Vega-Lite v5/v6 schema URI is allowed",
            )
        return
    if _EXTERNAL_SCHEME_RE.search(value) or value.strip().startswith("//"):
        _fail(
            "external_reference_forbidden",
            path,
            "external URLs, data URIs and loader expressions are not allowed",
        )


def _walk(value: Any, path: str, depth: int, state: dict[str, int]) -> None:
    if depth > MAX_DEPTH:
        _fail("max_depth_exceeded", path, f"nesting depth exceeds {MAX_DEPTH}")
    state["nodes"] += 1
    if state["nodes"] > MAX_NODES:
        _fail("max_nodes_exceeded", path, f"node count exceeds {MAX_NODES}")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            _fail("non_finite_number", path, "number must be finite")
        return
    if isinstance(value, str):
        _check_string(value, path)
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str) or not key or not _KEY_RE.match(key):
                _fail(
                    "invalid_key",
                    path,
                    "object keys must be non-empty printable strings",
                )
            if len(key) > 200:
                _fail("key_too_long", path, "object key exceeds 200 characters")
            if key.casefold() in FORBIDDEN_KEYS:
                _fail(
                    "forbidden_key",
                    f"{path}.{key}",
                    f"key '{key}' is not allowed in the controlled subset",
                )
            _walk(item, f"{path}.{key}", depth + 1, state)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{path}[{index}]", depth + 1, state)
        return
    _fail("invalid_json_value", path, f"unsupported value type {type(value).__name__}")


def _check_allowed_keys(
    value: Mapping[str, Any], allowed: frozenset[str], path: str
) -> None:
    for key in value:
        if key not in allowed:
            _fail(
                "unsupported_key",
                f"{path}.{key}",
                f"key '{key}' is outside the allowed subset",
            )


def _check_scalar_value(value: Any, path: str) -> None:
    if value is None or isinstance(value, (bool, int, float, str)):
        return
    _fail("invalid_scalar", path, "expected a JSON scalar value")


def _check_rows(
    rows: Any,
    path: str,
    state: dict[str, Any],
) -> None:
    if not isinstance(rows, list):
        _fail(
            "data_values_not_list", path, "data values must be an array of row objects"
        )
    for index, row in enumerate(rows):
        row_path = f"{path}[{index}]"
        if not isinstance(row, Mapping):
            _fail("data_row_not_object", row_path, "each data row must be an object")
        if len(row) > MAX_DATA_FIELDS:
            _fail(
                "data_row_too_wide",
                row_path,
                f"row has more than {MAX_DATA_FIELDS} fields",
            )
        state["data_rows"] += 1
        if state["data_rows"] > MAX_DATA_ROWS:
            _fail(
                "max_data_rows_exceeded",
                row_path,
                f"total data rows exceed {MAX_DATA_ROWS}",
            )
        for key, cell in row.items():
            _check_scalar_value(cell, f"{row_path}.{key}")


def _check_data(spec: Mapping[str, Any], path: str, state: dict[str, Any]) -> None:
    datasets = spec.get("datasets")
    if datasets is not None:
        if not isinstance(datasets, Mapping):
            _fail(
                "datasets_not_object", f"{path}.datasets", "datasets must be an object"
            )
        for name, rows in datasets.items():
            _check_rows(rows, f"{path}.datasets.{name}", state)
    data = spec.get("data")
    if data is None:
        return
    if not isinstance(data, Mapping):
        _fail(
            "data_not_object",
            f"{path}.data",
            "data must be an object with inline values",
        )
    _check_allowed_keys(data, frozenset({"values", "name"}), f"{path}.data")
    if "values" in data and "name" in data:
        _fail(
            "data_ambiguous",
            f"{path}.data",
            "data must declare either values or a dataset name",
        )
    if "values" in data:
        _check_rows(data["values"], f"{path}.data.values", state)
    if "name" in data:
        name = data["name"]
        if (
            not isinstance(name, str)
            or not isinstance(datasets, Mapping)
            or name not in datasets
        ):
            _fail(
                "unknown_dataset",
                f"{path}.data.name",
                "data.name must reference datasets",
            )


def _check_tooltip_setting(value: Any, path: str) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, Mapping):
        _check_allowed_keys(value, frozenset({"content"}), path)
        if value.get("content") not in TOOLTIP_CONTENTS:
            _fail(
                "invalid_tooltip",
                f"{path}.content",
                "tooltip content must be encoding or data",
            )
        return
    _fail("invalid_tooltip", path, "tooltip must be a boolean or content object")


def _check_mark(mark: Any, path: str) -> None:
    if isinstance(mark, str):
        if mark not in MARK_TYPES:
            _fail(
                "unsupported_mark",
                path,
                f"mark '{mark}' is outside the controlled subset",
            )
        return
    if not isinstance(mark, Mapping):
        _fail("invalid_mark", path, "mark must be a string or object")
    _check_allowed_keys(mark, MARK_KEYS, path)
    mark_type = mark.get("type")
    if not isinstance(mark_type, str) or mark_type not in MARK_TYPES:
        _fail(
            "unsupported_mark",
            f"{path}.type",
            "mark.type is outside the controlled subset",
        )
    point = mark.get("point")
    if isinstance(point, Mapping):
        _check_allowed_keys(point, POINT_KEYS, f"{path}.point")
    elif point is not None and not isinstance(point, bool):
        _fail(
            "invalid_mark_point",
            f"{path}.point",
            "mark.point must be a boolean or object",
        )
    if "tooltip" in mark:
        _check_tooltip_setting(mark["tooltip"], f"{path}.tooltip")


def _check_encoding(encoding: Any, path: str) -> None:
    if not isinstance(encoding, Mapping):
        _fail("encoding_not_object", path, "encoding must be an object")
    for channel, definition in encoding.items():
        channel_path = f"{path}.{channel}"
        if channel not in ENCODING_CHANNELS:
            _fail(
                "unsupported_channel",
                channel_path,
                f"channel '{channel}' is not allowed",
            )
        if channel == "tooltip" and isinstance(definition, bool):
            continue
        if not isinstance(definition, Mapping):
            _fail(
                "invalid_encoding_definition",
                channel_path,
                "channel definition must be an object",
            )
        _check_allowed_keys(definition, ENCODING_DEF_KEYS, channel_path)
        if "content" in definition:
            if channel != "tooltip":
                _fail(
                    "unsupported_key",
                    f"{channel_path}.content",
                    "content is only allowed on the tooltip channel",
                )
            if definition["content"] not in TOOLTIP_CONTENTS:
                _fail(
                    "invalid_tooltip",
                    f"{channel_path}.content",
                    "tooltip content must be encoding or data",
                )
        if not any(
            key in definition for key in ("field", "value", "datum", "content")
        ):
            _fail(
                "encoding_source_missing",
                channel_path,
                "channel definition needs field, value, datum or content",
            )
        if "tooltip" in definition and not isinstance(definition["tooltip"], bool):
            _fail(
                "invalid_tooltip",
                f"{channel_path}.tooltip",
                "tooltip flag must be boolean",
            )
        if "field" in definition and not isinstance(definition["field"], str):
            _fail("invalid_field", f"{channel_path}.field", "field must be a string")
        if "type" in definition and definition["type"] not in ENCODING_TYPES:
            _fail(
                "unsupported_encoding_type",
                f"{channel_path}.type",
                "unknown encoding type",
            )
        if "aggregate" in definition and definition["aggregate"] not in AGGREGATES:
            _fail(
                "unsupported_aggregate",
                f"{channel_path}.aggregate",
                "unknown aggregate",
            )
        bin_spec = definition.get("bin")
        if isinstance(bin_spec, Mapping):
            _check_allowed_keys(bin_spec, BIN_KEYS, f"{channel_path}.bin")
        elif bin_spec is not None and not isinstance(bin_spec, bool):
            _fail(
                "invalid_bin", f"{channel_path}.bin", "bin must be a boolean or object"
            )
        scale = definition.get("scale")
        if scale is not None:
            if not isinstance(scale, Mapping):
                _fail(
                    "invalid_scale", f"{channel_path}.scale", "scale must be an object"
                )
            _check_allowed_keys(scale, SCALE_KEYS, f"{channel_path}.scale")
        axis = definition.get("axis")
        if axis is not None:
            if not isinstance(axis, Mapping):
                _fail("invalid_axis", f"{channel_path}.axis", "axis must be an object")
            _check_allowed_keys(axis, AXIS_KEYS, f"{channel_path}.axis")
        legend = definition.get("legend")
        if legend is not None:
            if not isinstance(legend, Mapping):
                _fail(
                    "invalid_legend",
                    f"{channel_path}.legend",
                    "legend must be an object",
                )
            _check_allowed_keys(legend, LEGEND_KEYS, f"{channel_path}.legend")


def _check_transform_item(item: Any, path: str) -> None:
    if not isinstance(item, Mapping):
        _fail("invalid_transform", path, "transform entry must be an object")
    kinds = [key for key in item if key in TRANSFORM_KINDS]
    if len(kinds) != 1:
        _fail(
            "unsupported_transform",
            path,
            "transform must be exactly one of aggregate, filter or fold",
        )
    kind = kinds[0]
    _check_allowed_keys(
        item,
        frozenset({kind, "groupby", "as", "fields", "op"}),
        path,
    )
    if kind == "filter":
        predicate = item["filter"]
        if not isinstance(predicate, Mapping):
            _fail(
                "unsupported_filter",
                f"{path}.filter",
                "filter must be a field predicate object",
            )
        _check_allowed_keys(predicate, FILTER_KEYS, f"{path}.filter")
        if "field" not in predicate or len(predicate) < 2:
            _fail(
                "invalid_filter",
                f"{path}.filter",
                "filter needs a field and comparison",
            )
    if kind == "aggregate":
        aggregate = item.get("aggregate")
        if not isinstance(aggregate, list) or not aggregate:
            _fail(
                "invalid_aggregate",
                f"{path}.aggregate",
                "aggregate must be a non-empty array",
            )
        for index, entry in enumerate(aggregate):
            entry_path = f"{path}.aggregate[{index}]"
            if not isinstance(entry, Mapping):
                _fail(
                    "invalid_aggregate_entry",
                    entry_path,
                    "aggregate entry must be an object",
                )
            _check_allowed_keys(entry, frozenset({"op", "field", "as"}), entry_path)
            if entry.get("op") not in AGGREGATES:
                _fail(
                    "unsupported_aggregate", f"{entry_path}.op", "unknown aggregate op"
                )
    if kind == "fold":
        fields = item.get("fold")
        if not isinstance(fields, list) or not fields:
            _fail(
                "invalid_fold", f"{path}.fold", "fold must be a non-empty field array"
            )
    groupby = item.get("groupby")
    if groupby is not None and (
        not isinstance(groupby, list)
        or any(not isinstance(entry, str) for entry in groupby)
    ):
        _fail(
            "invalid_groupby",
            f"{path}.groupby",
            "groupby must be an array of field names",
        )


def _check_transforms(transforms: Any, path: str) -> None:
    if not isinstance(transforms, list):
        _fail("transforms_not_list", path, "transform must be an array")
    if len(transforms) > 16:
        _fail("too_many_transforms", path, "at most 16 transforms are allowed")
    for index, item in enumerate(transforms):
        _check_transform_item(item, f"{path}[{index}]")


def _check_dimensions(spec: Mapping[str, Any], path: str) -> None:
    for key in ("width", "height"):
        value = spec.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            _fail(
                "invalid_dimension", f"{path}.{key}", f"{key} must be a positive number"
            )
        if not math.isfinite(value) or value <= 0 or value > 1200:
            _fail(
                "invalid_dimension",
                f"{path}.{key}",
                f"{key} must be between 0 and 1200",
            )


def _check_title(title: Any, path: str) -> None:
    if isinstance(title, str):
        return
    if isinstance(title, Mapping):
        _check_allowed_keys(title, TITLE_KEYS, path)
        return
    _fail("invalid_title", path, "title must be a string or object")


def _check_shared_objects(spec: Mapping[str, Any], path: str) -> None:
    if "title" in spec:
        _check_title(spec["title"], f"{path}.title")
    if "autosize" in spec:
        autosize = spec["autosize"]
        if isinstance(autosize, Mapping):
            _check_allowed_keys(autosize, AUTOSIZE_KEYS, f"{path}.autosize")
        elif not isinstance(autosize, str):
            _fail(
                "invalid_autosize",
                f"{path}.autosize",
                "autosize must be a string or object",
            )
    config = spec.get("config")
    if config is not None:
        if not isinstance(config, Mapping):
            _fail("invalid_config", f"{path}.config", "config must be an object")
        _check_allowed_keys(config, CONFIG_KEYS, f"{path}.config")


def _validate_spec(
    spec: Any,
    path: str,
    state: dict[str, Any],
    *,
    root: bool = False,
) -> None:
    if not isinstance(spec, Mapping):
        _fail("spec_not_object", path, "Vega-Lite spec must be a JSON object")
    state["unit_depth"] += 1
    if state["unit_depth"] > MAX_UNIT_NESTING:
        _fail(
            "unit_depth_exceeded", path, f"composition depth exceeds {MAX_UNIT_NESTING}"
        )
    allowed = TOP_LEVEL_KEYS if root else UNIT_KEYS | {"layer", "hconcat", "vconcat"}
    _check_allowed_keys(spec, allowed, path)
    _check_shared_objects(spec, path)
    _check_dimensions(spec, path)
    _check_data(spec, path, state)
    if "mark" in spec:
        _check_mark(spec["mark"], f"{path}.mark")
    if "encoding" in spec:
        _check_encoding(spec["encoding"], f"{path}.encoding")
    if "transform" in spec:
        _check_transforms(spec["transform"], f"{path}.transform")
    compositions = [key for key in ("layer", "hconcat", "vconcat") if key in spec]
    if "mark" in spec and compositions:
        _fail(
            "spec_ambiguous",
            path,
            "spec cannot combine mark with layer/hconcat/vconcat",
        )
    if len(compositions) > 1:
        _fail(
            "spec_ambiguous", path, "spec cannot combine multiple composition operators"
        )
    if "mark" not in spec and not compositions:
        _fail("spec_mark_missing", path, "spec needs a mark or a composition operator")
    for composition in compositions:
        children = spec[composition]
        if not isinstance(children, list) or not children or len(children) > 8:
            _fail(
                "invalid_composition",
                f"{path}.{composition}",
                "composition must contain between 1 and 8 child specs",
            )
        for index, child in enumerate(children):
            _validate_spec(child, f"{path}.{composition}[{index}]", state)
    if root:
        resolve = spec.get("resolve")
        if resolve is not None and not isinstance(resolve, Mapping):
            _fail("invalid_resolve", f"{path}.resolve", "resolve must be an object")
    state["unit_depth"] -= 1


def _encoding_channels(
    spec: Mapping[str, Any], inherited: Mapping[str, Any]
) -> dict[str, Any]:
    merged = dict(inherited)
    encoding = spec.get("encoding")
    if isinstance(encoding, Mapping):
        merged.update(encoding)
    return merged


def _mark_type(spec: Mapping[str, Any]) -> str | None:
    mark = spec.get("mark")
    if isinstance(mark, str):
        return mark
    if isinstance(mark, Mapping) and isinstance(mark.get("type"), str):
        return mark["type"]
    return None


def _check_zero_pixel(
    spec: Mapping[str, Any], path: str, inherited: Mapping[str, Any]
) -> None:
    encoding = _encoding_channels(spec, inherited)
    mark_type = _mark_type(spec)
    if mark_type in ZERO_PIXEL_MARKS:
        for channel in ZERO_PIXEL_CHANNELS:
            definition = encoding.get(channel)
            if not isinstance(definition, Mapping):
                continue
            scale = definition.get("scale")
            if isinstance(scale, Mapping) and scale.get("type") == "log":
                _fail(
                    "zero_pixel_combination",
                    f"{path}.encoding.{channel}.scale.type",
                    f"mark '{mark_type}' with a log scale on {channel} "
                    "renders zero-pixel marks",
                )
    for composition in ("layer", "hconcat", "vconcat"):
        children = spec.get(composition)
        if isinstance(children, list):
            for index, child in enumerate(children):
                if isinstance(child, Mapping):
                    _check_zero_pixel(
                        child, f"{path}.{composition}[{index}]", encoding
                    )


def validate_vega_lite_spec(raw: Any) -> dict[str, Any]:
    """Validate one controlled Vega-Lite spec and return its canonical dict.

    Raises ``VegaLiteSpecError`` with a stable code, JSONPath-style location and
    readable message for any input outside the subset or resource bounds.
    """
    if not isinstance(raw, Mapping):
        _fail("spec_not_object", "$", "Vega-Lite spec must be a JSON object")
    try:
        serialized = json.dumps(
            raw,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        _fail("spec_not_json", "$", f"spec is not JSON-serializable: {exc}")
    size = len(serialized.encode("utf-8"))
    if size > MAX_SPEC_BYTES:
        _fail("spec_too_large", "$", f"spec size {size} bytes exceeds {MAX_SPEC_BYTES}")
    state: dict[str, Any] = {"nodes": 0, "data_rows": 0, "unit_depth": 0}
    _walk(raw, "$", 1, state)
    _validate_spec(raw, "$", state, root=True)
    _check_zero_pixel(raw, "$", {})
    return json.loads(serialized)


__all__ = [
    "ALLOWED_SCHEMAS", "MAX_DATA_ROWS", "MAX_DEPTH", "MAX_NODES",
    "MAX_SPEC_BYTES", "MARK_TYPES", "VegaLiteSpecError",
    "validate_vega_lite_spec",
]
