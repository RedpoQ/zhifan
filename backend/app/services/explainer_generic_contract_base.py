"""Shared primitives, bounds and regexes for generic explainer scenes (#132, #886)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

GENERIC_RUNTIME_MARKER = "zhifan-generic-explainer"
GENERIC_RUNTIME_VERSION = 1

GENERIC_KIND_PROCESS = "process"
GENERIC_KIND_TRACE = "trace"
GENERIC_KIND_RELATION = "relation"
GENERIC_KIND_VECTOR = "vector"
GENERIC_KIND_TREE = "tree"
GENERIC_KINDS = (
    GENERIC_KIND_PROCESS,
    GENERIC_KIND_TRACE,
    GENERIC_KIND_RELATION,
    GENERIC_KIND_VECTOR,
    GENERIC_KIND_TREE,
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

PROCESS_ENTITY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
POINTER_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")
VARIABLE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,5}$")
READOUT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")
CURVE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,7}$")

MIN_ENTITIES = 2
MAX_ENTITIES = 8
MIN_PROCESS_STEPS = 2
MAX_PROCESS_STEPS = 12
MAX_PROCESS_STATES = 12
MIN_PROCESS_MODES = 2
MAX_PROCESS_MODES = 4
ENTITY_NAME_LENGTH = 24
ENTITY_SUB_LENGTH = 32
PROCESS_LABEL_LENGTH = 60
PROCESS_NOTE_LENGTH = 160
PROCESS_STATE_LENGTH = 20

MIN_TRACE_ELEMENTS = 2
MAX_TRACE_ELEMENTS = 24
MAX_TRACE_POINTERS = 4
MIN_TRACE_STEPS = 2
MAX_TRACE_STEPS = 16
TRACE_ELEMENT_LENGTH = 12
TRACE_POINTER_LABEL_LENGTH = 8
TRACE_LABEL_LENGTH = 40
TRACE_NOTE_LENGTH = 160

MIN_RELATION_VARIABLES = 1
MAX_RELATION_VARIABLES = 3
MAX_RELATION_READOUTS = 4
MAX_RELATION_SERIES = 3
MAX_RELATION_KEYPOINTS = 2
CURVE_LABEL_LENGTH = 16
KEYPOINT_LABEL_LENGTH = 16
VARIABLE_LABEL_LENGTH = 8
READOUT_LABEL_LENGTH = 16
MAGNITUDE_LIMIT = 1000.0
MIN_VARIABLE_STEP = 0.01
MAX_VARIABLE_STEP = 100.0
TITLE_LENGTH = 200
SUMMARY_LENGTH = 4000
SNAPSHOT_TEMPLATE_LENGTH = 200


class GenericContractError(ValueError):
    """A scene or data node outside the contract, with a stable reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def text(value: Any, limit: int, code: str) -> str:
    if not isinstance(value, str):
        raise GenericContractError(code)
    stripped = value.strip()
    if not stripped or len(stripped) > limit:
        raise GenericContractError(code)
    return stripped


def optional_text(value: Any, limit: int, code: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise GenericContractError(code)
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > limit:
        raise GenericContractError(code)
    return stripped


def number(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GenericContractError(code)
    result = float(value)
    if not math.isfinite(result) or abs(result) > MAGNITUDE_LIMIT:
        raise GenericContractError(code)
    return result


def integer(value: Any, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GenericContractError(code)
    return value


def mapping(value: Any, code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GenericContractError(code)
    return value


def check_keys(
    value: Mapping[str, Any],
    required: frozenset[str],
    optional: frozenset[str],
    code: str,
) -> None:
    keys = frozenset(value)
    if not required <= keys or keys - required - optional:
        raise GenericContractError(code)
