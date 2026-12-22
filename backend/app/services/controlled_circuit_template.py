"""Versioned input and trusted HTML template for a multi-branch DC circuit (#1174).

The activity this module renders is the first *controlled complex visualization*:
a learner steps one branch resistance through a declared list of values and reads
the node potentials, branch currents and KCL/KVL residuals that the circuit
owners already compute. What is owned where:

* the electrical quantities and the valid/invalid/unknown boundary status are
  :func:`app.services.circuit_boundary.build_circuit_boundary`'s output. The
  template pre-solves one frame per declared sweep value and renders the strings
  that owner returns; the frozen script only selects and inserts a frame, so no
  number is solved or formatted a second time in the browser and the Python
  formatting rule stays the only one;
* identity (activity + Objective), revision, learner action and fallback come
  from :mod:`app.services.learning_ui_contract` records and constants, so a
  circuit card cannot name a different submission owner or fallback chain than a
  parameter card does, and the family→capability join is the same public
  validator that module owns. The document this module builds is the same
  ``contractVersion`` / ``activity`` / ``learnerAction`` / ``revision`` /
  ``fallback`` shape, not a second protocol;
* the capability entry, its ``needs``, its renderer, its compute owner and its
  fallback ids are :mod:`app.services.visual_capability_routing`'s facts; this
  module reads the registered entry instead of restating it, and the import-time
  join below refuses a renamed capability, a non-local interaction or a compute
  owner without the boundary entry point;
* the HTML shell, the style block and the CSP meta are the existing trusted ones
  from :mod:`app.services.explainer_demo_templates`; the executable bytes are the
  frozen constant of :mod:`app.services.controlled_circuit_script`. Model text
  never becomes markup: only ``title`` and ``summaryMarkdown`` reach the page,
  escaped, and everything else is either the owner's allowlisted SVG or the JSON
  data node.

Failure semantics: the input contract is closed and versioned
(:data:`INPUT_SCHEMA`) and names one payload schema explicitly — a missing,
unknown or wrongly typed field, or a circuit other than ``circuit-static/v2``, is
refused with :class:`CircuitTemplateError` before any render. A payload the owner
classifies as ``invalid`` or ``unknown`` renders the status card, the owner's
reason and repair steps and **no reading at all** — no node potential, current,
drop or power, and no placeholder number. The declared sweep values must start at
the circuit's own resistance and be strictly increasing. Each frame's label is the
owner's own resistance string for that value (``readings.resistors[id].resistance``)
rather than a second formatter's, so the slider label and the reading row beside it
are the same characters even where the owner's six-place formatter rounds.

The module writes nothing: no storage import, no connection, no model call. A
frame selection is local state, the learner action names the existing submission
owner rather than performing the write, and no reading is ever a learning fact.
"""
from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from typing import Any

from app.services.circuit_boundary import (
    STATUS_VALID,
    STATUSES,
    build_circuit_boundary,
)
from app.services.circuit_network import (
    MAX_RESISTANCE_OHMS,
    MIN_RESISTANCE_OHMS,
    PAYLOAD_SCHEMA,
    validate_multibranch_circuit,
)
from app.services.controlled_circuit_script import CIRCUIT_SCRIPT
from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    trusted_style,
)
from app.services.learning_ui_contract import (
    ANSWER_SCHEMA_REF,
    PARAM_CONTRACT_ALIGNMENT,
    SUBMISSION_ENTRY,
    SUBMISSION_OWNER,
    SUBMIT_ACTION,
    TEXT_FALLBACK_ID,
    ActivityIdentity,
    DeterministicComputation,
    FallbackPlan,
    LearnerAction,
    LearningUIContractError,
    ParamContractAlignment,
    RevisionBinding,
    submit_component_schemas,
    validate_param_contract_alignment,
)
from app.services.visual_capability_routing import capability_by_id

INPUT_SCHEMA = "controlled-circuit-input/v1"
DOCUMENT_SCHEMA = "controlled-circuit-template/v1"
CAPABILITY_ID = "explainer.circuit_network"
TEMPLATE_VERSION = 1
COMPUTATION_FAMILY = "multibranch_dc_network"
COMPUTE_OWNER = "app.services.circuit_boundary"
COMPUTE_ENTRY = "build_circuit_boundary"
TEXT_FAMILY = "text"
SNAPSHOT_LABEL = "当前读数"
SNAPSHOT_TEMPLATE = "## {title}\n\n- {label}\n- {readings}"
MAX_TITLE_CHARS = 200
MAX_SUMMARY_CHARS = 4000
MAX_REFERENCE_CHARS = 80
MAX_COMPONENT_ID_CHARS = 64
MIN_SWEEP_VALUES = 2
MAX_SWEEP_VALUES = 16
_CIRCUIT_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
_REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
_PLACEHOLDER_RE = re.compile(r"__(CSP|STYLE|TEMPLATE|BODY|DATA|SCRIPT)__")

_INPUT_KEYS = frozenset(
    {
        "schema",
        "title",
        "summaryMarkdown",
        "activity",
        "revision",
        "answerComponentId",
        "circuit",
        "sweep",
    }
)
_ACTIVITY_KEYS = frozenset({"activityId", "activityKind", "objectiveId"})
_REVISION_KEYS = frozenset({"artifactId", "revision"})
_SWEEP_KEYS = frozenset({"resistorId", "valuesOhms"})
_FRAME_KEYS = frozenset({"valueOhms", "label", "status", "reasonCode", "readings"})
_READING_KEYS = frozenset(
    {
        "nodePotentials",
        "sources",
        "resistors",
        "kclResidual",
        "kvlResidual",
        "powerResidual",
    }
)
_DATA_KEYS = frozenset(
    {
        "template",
        "contractVersion",
        "capabilityId",
        "status",
        "title",
        "summary",
        "snapshotLabel",
        "snapshotTemplate",
        "frames",
    }
)
_DEGRADED_DATA_KEYS = _DATA_KEYS - {"frames"}


class CircuitTemplateError(ValueError):
    """An input outside the closed controlled-circuit template contract."""


def _capability() -> Any:
    capability = capability_by_id(CAPABILITY_ID)
    if capability is None:
        raise CircuitTemplateError(f"capability is not registered: {CAPABILITY_ID}")
    if capability.compute_owner != COMPUTE_OWNER:
        raise CircuitTemplateError(
            f"capability {CAPABILITY_ID} does not name {COMPUTE_OWNER} as its owner"
        )
    return capability


CIRCUIT_ALIGNMENT = validate_param_contract_alignment(
    (
        ParamContractAlignment(
            family=COMPUTATION_FAMILY,
            capability_id=CAPABILITY_ID,
            entry_point=COMPUTE_ENTRY,
        ),
    )
)
if COMPUTATION_FAMILY in PARAM_CONTRACT_ALIGNMENT:
    raise CircuitTemplateError(
        "the circuit family must not shadow a parameter family in "
        "learning_ui_contract.PARAM_CONTRACT_ALIGNMENT"
    )


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _literal(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CircuitTemplateError(f"{label} must be an object")
    return value


def _closed(value: Any, keys: frozenset[str], label: str) -> Mapping[str, Any]:
    data = _mapping(value, label)
    missing = sorted(keys - set(data))
    if missing:
        raise CircuitTemplateError(f"{label} is missing fields: {', '.join(missing)}")
    unknown = sorted(str(key) for key in data if key not in keys)
    if unknown:
        raise CircuitTemplateError(f"{label} has unknown fields: {', '.join(unknown)}")
    return data


def _bounded_text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CircuitTemplateError(f"{label} must be a non-empty string")
    if len(value) > limit:
        raise CircuitTemplateError(f"{label} must be at most {limit} characters")
    if any(character in value for character in "\n\r\t"):
        raise CircuitTemplateError(f"{label} must not contain control characters")
    return value


def _reference(value: Any, label: str, limit: int = MAX_REFERENCE_CHARS) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or not _REFERENCE_RE.match(value)
    ):
        raise CircuitTemplateError(f"{label} must be a bounded reference")
    return value


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CircuitTemplateError(f"{label} must be a number")
    number = float(value)
    if number != number or number in {float("inf"), float("-inf")}:
        raise CircuitTemplateError(f"{label} must be finite")
    return number


def _contract_error(error: LearningUIContractError) -> CircuitTemplateError:
    return CircuitTemplateError(str(error))


def _activity(value: Any) -> dict[str, str]:
    data = _closed(value, _ACTIVITY_KEYS, "activity")
    try:
        identity = ActivityIdentity(
            activity_id=_reference(data["activityId"], "activity id"),
            activity_kind=_reference(
                data["activityKind"], "activity kind", MAX_COMPONENT_ID_CHARS
            ),
            objective_id=_reference(data["objectiveId"], "objective id"),
        )
    except LearningUIContractError as error:
        raise _contract_error(error) from error
    from app.services.activity_service import ACTIVITY_KINDS

    if identity.activity_kind not in ACTIVITY_KINDS:
        raise CircuitTemplateError("activity kind is not a registered activity kind")
    return {
        "activityId": identity.activity_id,
        "activityKind": identity.activity_kind,
        "objectiveId": identity.objective_id,
    }


def _revision(value: Any) -> dict[str, Any]:
    data = _closed(value, _REVISION_KEYS, "revision")
    try:
        binding = RevisionBinding(
            artifact_id=_reference(data["artifactId"], "artifact id"),
            revision=data["revision"],
        )
    except LearningUIContractError as error:
        raise _contract_error(error) from error
    return {"artifactId": binding.artifact_id, "revision": binding.revision}


def _learner_action(answer_component_id: Any) -> dict[str, str]:
    try:
        action = LearnerAction(
            action=SUBMIT_ACTION,
            component_id=_reference(
                answer_component_id, "answer component", MAX_COMPONENT_ID_CHARS
            ),
            component_schema_ref=ANSWER_SCHEMA_REF,
            submission_owner=SUBMISSION_OWNER,
            submission_entry=SUBMISSION_ENTRY,
        )
    except LearningUIContractError as error:
        raise _contract_error(error) from error
    if action.component_schema_ref not in submit_component_schemas():
        raise CircuitTemplateError(
            f"answer component {ANSWER_SCHEMA_REF} cannot submit in catalog v2"
        )
    return {
        "action": action.action,
        "componentId": action.component_id,
        "componentSchemaRef": action.component_schema_ref,
        "submissionOwner": action.submission_owner,
        "submissionEntry": action.submission_entry,
    }


def _fallback(capability: Any) -> dict[str, Any]:
    try:
        plan = FallbackPlan(
            capability_ids=capability.fallback_ids,
            text_capability_id=TEXT_FALLBACK_ID,
        )
    except LearningUIContractError as error:
        raise _contract_error(error) from error
    text_capability = capability_by_id(plan.text_capability_id)
    if text_capability is None or text_capability.family != TEXT_FAMILY:
        raise CircuitTemplateError("text fallback must be a registered text capability")
    for capability_id in plan.capability_ids:
        if capability_by_id(capability_id) is None:
            raise CircuitTemplateError(
                f"fallback capability is unregistered: {capability_id}"
            )
    return {
        "capabilityIds": list(plan.capability_ids),
        "textCapabilityId": plan.text_capability_id,
    }


def _computation(capability: Any) -> dict[str, str]:
    computation = DeterministicComputation(
        family=COMPUTATION_FAMILY,
        compute_owner=capability.compute_owner,
        entry_point=CIRCUIT_ALIGNMENT[COMPUTATION_FAMILY].entry_point,
    )
    return {
        "family": computation.family,
        "computeOwner": computation.compute_owner,
        "entryPoint": computation.entry_point,
    }


def _sweep_shape(value: Any) -> dict[str, Any]:
    data = _closed(value, _SWEEP_KEYS, "sweep")
    resistor_id = data["resistorId"]
    if not isinstance(resistor_id, str) or not _CIRCUIT_ID_RE.match(resistor_id):
        raise CircuitTemplateError("sweep.resistorId must be a circuit identifier")
    raw_values = data["valuesOhms"]
    if not isinstance(raw_values, list) or not (
        MIN_SWEEP_VALUES <= len(raw_values) <= MAX_SWEEP_VALUES
    ):
        raise CircuitTemplateError(
            "sweep.valuesOhms must list between "
            f"{MIN_SWEEP_VALUES} and {MAX_SWEEP_VALUES} resistances"
        )
    values = [
        _number(item, f"sweep.valuesOhms[{index}]")
        for index, item in enumerate(raw_values)
    ]
    for previous, current in zip(values, values[1:], strict=False):
        if current <= previous:
            raise CircuitTemplateError("sweep.valuesOhms must be strictly increasing")
    if values[0] < MIN_RESISTANCE_OHMS or values[-1] > MAX_RESISTANCE_OHMS:
        raise CircuitTemplateError(
            "sweep.valuesOhms must stay inside the declared resistance bounds"
        )
    return {"resistorId": resistor_id, "valuesOhms": values}


def _circuit(value: Any) -> dict[str, Any]:
    circuit = dict(_mapping(value, "circuit"))
    if circuit.get("schema") != PAYLOAD_SCHEMA:
        raise CircuitTemplateError(f"circuit.schema must be {PAYLOAD_SCHEMA!r}")
    return circuit


def _sweep_start(circuit: Mapping[str, Any], sweep: Mapping[str, Any]) -> None:
    resistors = {str(item["id"]): item for item in circuit["resistors"]}
    target = resistors.get(str(sweep["resistorId"]))
    if target is None:
        raise CircuitTemplateError("sweep.resistorId must name a declared resistor")
    declared = float(target["resistanceOhms"])
    if float(sweep["valuesOhms"][0]) != declared:
        raise CircuitTemplateError(
            "sweep.valuesOhms must start at the declared resistance"
        )


def circuit_readings(
    payload: Any, resistor_id: str, value_ohms: float
) -> dict[str, Any]:
    """One sweep value's readings, produced by the circuit owners.

    The single source of every number and every reading string the template
    shows: the boundary owner decides the status and formats the readings, so the
    frames below cannot drift from the solver or from each other.
    """
    circuit = validate_multibranch_circuit(payload)
    resistors = [
        {**item, "resistanceOhms": float(value_ohms)}
        if str(item["id"]) == resistor_id
        else item
        for item in circuit["resistors"]
    ]
    result = build_circuit_boundary({**circuit, "resistors": resistors})
    if result["status"] != STATUS_VALID:
        return {"status": result["status"], "reasonCode": result["reasonCode"]}
    return {"status": STATUS_VALID, "readings": result["readings"]}


def _frames(
    circuit: Mapping[str, Any], sweep: Mapping[str, Any]
) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    resistor_id = str(sweep["resistorId"])
    for value in sweep["valuesOhms"]:
        result = circuit_readings(circuit, resistor_id, float(value))
        readings = result.get("readings")
        if readings is None:
            raise CircuitTemplateError(
                f"sweep value {float(value)!r} leaves the valid state: "
                f"{result['status']} ({result.get('reasonCode')})"
            )
        frames.append(
            {
                "valueOhms": float(value),
                "label": readings["resistors"][resistor_id]["resistance"],
                "status": result["status"],
                "reasonCode": result.get("reasonCode"),
                "readings": readings,
            }
        )
    return frames


def _normalized(
    payload: Any, *, with_frames: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    data = _closed(payload, _INPUT_KEYS, "input")
    if data["schema"] != INPUT_SCHEMA:
        raise CircuitTemplateError(f"schema must be {INPUT_SCHEMA!r}")
    capability = _capability()
    normalized: dict[str, Any] = {
        "schema": INPUT_SCHEMA,
        "title": _bounded_text(data["title"], "title", MAX_TITLE_CHARS),
        "summaryMarkdown": _bounded_text(
            data["summaryMarkdown"], "summaryMarkdown", MAX_SUMMARY_CHARS
        ),
        "activity": _activity(data["activity"]),
        "revision": _revision(data["revision"]),
        "learnerAction": _learner_action(data["answerComponentId"]),
        "fallback": _fallback(capability),
        "computation": _computation(capability),
        "circuit": _circuit(data["circuit"]),
        "sweep": _sweep_shape(data["sweep"]),
    }
    boundary = build_circuit_boundary(normalized["circuit"])
    if boundary["status"] == STATUS_VALID:
        normalized["circuit"] = validate_multibranch_circuit(normalized["circuit"])
        _sweep_start(normalized["circuit"], normalized["sweep"])
        if with_frames:
            normalized["frames"] = _frames(normalized["circuit"], normalized["sweep"])
    return normalized, boundary


def validate_controlled_circuit_input(payload: Any) -> dict[str, Any]:
    """Validate the versioned template input and return its normalized form.

    The sweep frames are built only for a ``valid`` circuit: an unsolvable
    network has no declared resistance for the slider to sit on.
    """
    return _normalized(payload, with_frames=False)[0]


def validate_controlled_circuit_data_node(data: Any) -> None:
    """Validate one rendered ``explainer-data`` node against this contract."""
    parsed = _mapping(data, "explainer-data")
    status = parsed.get("status")
    if status not in STATUSES:
        raise CircuitTemplateError("explainer-data status is unsupported")
    expected = _DATA_KEYS if status == STATUS_VALID else _DEGRADED_DATA_KEYS
    if frozenset(parsed) != expected:
        raise CircuitTemplateError("explainer-data fields are not the template's")
    if parsed["template"] != DOCUMENT_SCHEMA:
        raise CircuitTemplateError("explainer-data template version is unsupported")
    if parsed["contractVersion"] != INPUT_SCHEMA:
        raise CircuitTemplateError("explainer-data contract version is unsupported")
    if parsed["capabilityId"] != CAPABILITY_ID:
        raise CircuitTemplateError("explainer-data capability is not this template's")
    for key in ("title", "summary"):
        _bounded_text(parsed[key], f"explainer-data {key}", MAX_SUMMARY_CHARS)
    if parsed["snapshotLabel"] != SNAPSHOT_LABEL:
        raise CircuitTemplateError(
            "explainer-data snapshot label is not the template's"
        )
    if parsed["snapshotTemplate"] != SNAPSHOT_TEMPLATE:
        raise CircuitTemplateError(
            "explainer-data snapshot template is not the template's"
        )
    if status != STATUS_VALID:
        return
    frames = parsed["frames"]
    if not isinstance(frames, list) or not (
        MIN_SWEEP_VALUES <= len(frames) <= MAX_SWEEP_VALUES
    ):
        raise CircuitTemplateError("explainer-data frames are not a bounded list")
    for frame in frames:
        checked = _closed(frame, _FRAME_KEYS, "frame")
        _number(checked["valueOhms"], "frame value")
        _bounded_text(checked["label"], "frame label", MAX_SUMMARY_CHARS)
        if checked["status"] not in STATUSES:
            raise CircuitTemplateError("frame status is unsupported")
        if checked["status"] == STATUS_VALID:
            readings = _closed(checked["readings"], _READING_KEYS, "frame readings")
            for group in ("nodePotentials", "sources", "resistors"):
                if not isinstance(readings[group], Mapping):
                    raise CircuitTemplateError(
                        f"frame readings {group} is not an object"
                    )
        elif checked["readings"] is not None:
            raise CircuitTemplateError("a non-valid frame cannot carry readings")


def _reading_cell(key: str, label: str, value: Any) -> str:
    return (
        '<li class="reading">'
        f"<strong>{_text(label)}</strong>"
        f'<span id="reading-{key}">{_text(value)}</span></li>'
    )


def _readings_panel(boundary: Mapping[str, Any]) -> str:
    readings = boundary["readings"]
    solution = boundary["solution"]
    rows: list[str] = []
    for node_id in solution["nodes"]:
        rows.append(
            _reading_cell(
                f"node-{node_id}",
                f"节点 {node_id} 电势",
                readings["nodePotentials"][node_id],
            )
        )
    for source in solution["sources"]:
        source_id = str(source["id"])
        reading = readings["sources"][source_id]
        rows.append(
            _reading_cell(
                f"source-{source_id}-voltage",
                f"电压源 {source_id} 电压",
                reading["voltage"],
            )
        )
        rows.append(
            _reading_cell(
                f"source-{source_id}-current",
                f"电压源 {source_id} 输出电流",
                reading["currentOutOfPositiveTerminal"],
            )
        )
        rows.append(
            _reading_cell(
                f"source-{source_id}-power",
                f"电压源 {source_id} 输出功率",
                reading["deliveredPower"],
            )
        )
    for resistor in solution["resistors"]:
        resistor_id = str(resistor["id"])
        reading = readings["resistors"][resistor_id]
        rows.append(
            _reading_cell(
                f"resistor-{resistor_id}-resistance",
                f"电阻 {resistor_id} 阻值",
                reading["resistance"],
            )
        )
        rows.append(
            _reading_cell(
                f"resistor-{resistor_id}-current",
                f"电阻 {resistor_id} 电流",
                reading["current"],
            )
        )
        rows.append(
            _reading_cell(
                f"resistor-{resistor_id}-drop",
                f"电阻 {resistor_id} 压降",
                reading["voltageDrop"],
            )
        )
        rows.append(
            _reading_cell(
                f"resistor-{resistor_id}-power",
                f"电阻 {resistor_id} 吸收功率",
                reading["powerAbsorbed"],
            )
        )
        rows.append(
            _reading_cell(
                f"resistor-{resistor_id}-direction",
                f"电阻 {resistor_id} 实际电流方向",
                reading["actualDirection"],
            )
        )
    rows.append(_reading_cell("check-kcl", "KCL 残差", readings["kclResidual"]))
    rows.append(_reading_cell("check-kvl", "KVL 残差", readings["kvlResidual"]))
    rows.append(_reading_cell("check-power", "功率残差", readings["powerResidual"]))
    return (
        '<div class="panel"><h2>读数</h2><ul class="states">'
        + "\n".join(rows)
        + "</ul></div>"
    )


def _valid_body(inputs: Mapping[str, Any], boundary: Mapping[str, Any]) -> str:
    sweep = inputs["sweep"]
    resistor_id = str(sweep["resistorId"])
    start = inputs["frames"][0]["label"]
    caption = (
        f"网络示意图：R（{resistor_id}）= {start} "
        "的静态切面；改变滑杆位置只切换下方读数，不重画本图。"
    )
    figure = (
        '<div class="panel">'
        f'<div role="img" aria-label="多支路直流电路静态示意图">{boundary["svg"]}</div>'
        f'<p class="summary">{_text(caption)}</p>'
        "</div>"
    )
    last_index = len(sweep["valuesOhms"]) - 1
    controls = (
        '<div class="controls">'
        f'<span class="step-label">R（{_text(resistor_id)}）</span>'
        f'<input type="range" id="sweep" min="0" max="{last_index}" step="1" '
        'value="0" aria-label="电阻扫描位置">'
        f'<span class="step-label" id="sweep-value">{_text(start)}</span>'
        "</div>"
    )
    return (
        figure
        + controls
        + '<p class="range-hint" id="sweep-notice"></p>'
        + _readings_panel(boundary)
        + '<div class="actions">'
        + '<button type="button" id="snapshot">记录当前读数到笔记</button>'
        + "</div>"
    )


def _degraded_body(boundary: Mapping[str, Any]) -> str:
    steps = "".join(f"<li>{_text(step)}</li>" for step in boundary["steps"])
    return (
        '<div class="panel">'
        f'<h2>状态 {_text(boundary["status"])}：'
        f'{_text(boundary["reason"])}</h2>'
        f'<p class="page">原因码：{_text(boundary["reasonCode"])}</p>'
        '<p class="page">本页不输出节点电势、支路电流、压降或功率读数，'
        "也不以占位数字替代。</p>"
        "</div>"
        '<div class="panel" role="img" aria-label="电路边界安全降级说明">'
        f'{boundary["svg"]}</div>'
        f'<div class="panel"><h2>处理步骤</h2><ol class="states">{steps}</ol></div>'
    )


_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer circuit-template">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
__BODY__
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__SCRIPT__</script>
</body>
</html>
"""


def _data_node(
    inputs: Mapping[str, Any], boundary: Mapping[str, Any]
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "template": DOCUMENT_SCHEMA,
        "contractVersion": INPUT_SCHEMA,
        "capabilityId": CAPABILITY_ID,
        "status": boundary["status"],
        "title": inputs["title"],
        "summary": inputs["summaryMarkdown"],
        "snapshotLabel": SNAPSHOT_LABEL,
        "snapshotTemplate": SNAPSHOT_TEMPLATE,
    }
    if boundary["status"] == STATUS_VALID:
        data["frames"] = inputs["frames"]
    return data


def _render_html(inputs: Mapping[str, Any], boundary: Mapping[str, Any]) -> str:
    body = (
        _valid_body(inputs, boundary)
        if boundary["status"] == STATUS_VALID
        else _degraded_body(boundary)
    )
    data = _data_node(inputs, boundary)
    validate_controlled_circuit_data_node(data)
    values = {
        "CSP": CONTENT_SECURITY_POLICY,
        "STYLE": trusted_style(),
        "TEMPLATE": DOCUMENT_SCHEMA,
        "BODY": body,
        "DATA": _literal(data),
        "SCRIPT": CIRCUIT_SCRIPT,
    }
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], _SHELL)


def build_controlled_circuit_document(payload: Any) -> dict[str, Any]:
    """Build the template document for one versioned input.

    The document carries the existing artifact fields the explainer read path
    decodes (``html``/``summaryMarkdown``/``complexity``/``fallbackBlocks``/
    ``degraded``/``reason``/``textAlternative``) plus the contract blocks and the
    owner's readings, so no second artifact protocol is introduced.
    """
    inputs, boundary = _normalized(payload, with_frames=True)
    valid = boundary["status"] == STATUS_VALID
    text_alternative = boundary["textAlternative"]
    document: dict[str, Any] = {
        "schema": DOCUMENT_SCHEMA,
        "templateVersion": TEMPLATE_VERSION,
        "contractVersion": inputs["schema"],
        "capabilityId": CAPABILITY_ID,
        "activity": inputs["activity"],
        "learnerAction": inputs["learnerAction"],
        "revision": inputs["revision"],
        "fallback": inputs["fallback"],
        "computation": inputs["computation"],
        "title": inputs["title"],
        "summaryMarkdown": inputs["summaryMarkdown"],
        "status": boundary["status"],
        "reasonCode": boundary["reasonCode"],
        "reason": None if valid else f"circuit:{boundary['reasonCode']}",
        "degraded": not valid,
        "complexity": "interactive" if valid else "static_card",
        "html": _render_html(inputs, boundary),
        "textAlternative": text_alternative,
        "steps": list(boundary["steps"]),
        "fallbackBlocks": [] if valid else [{"kind": "text", "text": text_alternative}],
        "readings": boundary["readings"],
        "svg": boundary["svg"],
        "svgSecurity": boundary["svgSecurity"],
        "provenance": "deterministic_circuit_template",
    }
    return document


def render_controlled_circuit_html(payload: Any) -> str:
    """Render the trusted HTML for one versioned input (the capability renderer)."""
    return str(build_controlled_circuit_document(payload)["html"])


__all__ = [
    "CAPABILITY_ID",
    "CIRCUIT_ALIGNMENT",
    "COMPUTATION_FAMILY",
    "COMPUTE_ENTRY",
    "COMPUTE_OWNER",
    "DOCUMENT_SCHEMA",
    "INPUT_SCHEMA",
    "CircuitTemplateError",
    "build_controlled_circuit_document",
    "circuit_readings",
    "render_controlled_circuit_html",
    "validate_controlled_circuit_data_node",
    "validate_controlled_circuit_input",
]
