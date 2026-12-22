"""Versioned input and trusted HTML template for a multi-branch DC circuit (#1174).

The activity this module renders is the first *controlled complex visualization*:
a learner drags one branch resistance and reads the node potentials, branch
currents and KCL/KVL residuals that the circuit owners already compute. What is
owned where:

* the electrical quantities and the valid/invalid/unknown boundary status are
  :func:`app.services.circuit_boundary.build_circuit_boundary`'s output; this
  template never re-solves a network to draw a number, it only renders the
  strings the owner returns, and it hands the owner's validated SVG through
  unchanged;
* identity (activity + Objective), revision, learner action and fallback come
  from :mod:`app.services.learning_ui_contract` records and constants, so a
  circuit card cannot describe a different submission owner or fallback chain
  than a parameter card does. The document this module builds is the same
  ``contractVersion`` / ``activity`` / ``learnerAction`` / ``revision`` /
  ``fallback`` shape, not a second protocol;
* the capability entry, its ``needs``, its renderer, its compute owner and its
  fallback ids are :mod:`app.services.visual_capability_routing`'s facts; this
  module reads the registered entry instead of restating it, and the import-time
  alignment below refuses a renamed capability, a non-local interaction or a
  compute owner without the boundary entry point;
* the HTML shell, the style block and the CSP meta are the existing trusted ones
  from :mod:`app.services.explainer_demo_templates`; the executable bytes are the
  frozen constant of :mod:`app.services.controlled_circuit_script`. Model text
  never becomes markup: only ``title`` and ``summaryMarkdown`` reach the page,
  escaped, and everything else is either the owner's allowlisted SVG or the JSON
  data node.

Failure semantics: the input contract is closed and versioned
(:data:`INPUT_SCHEMA`), so a missing, unknown or wrongly typed field is refused
with :class:`CircuitTemplateError` rather than half-rendered. A payload the owner
classifies as ``invalid`` or ``unknown`` renders the status card, the owner's
reason and repair steps and **no reading at all** — no node potential, current,
drop or power, and no placeholder number. A valid payload renders the readings
plus one slider whose browser arithmetic is the frozen twin
``controlled_circuit_script.circuitReadings``; when that twin cannot solve, the
page shows dashes and a sentence instead of the last numbers it had.

The module writes nothing: no storage import, no connection, no model call. A
drag is local state, the learner action names the existing submission owner
rather than performing the write, and no reading is ever a learning fact.
"""
from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from typing import Any

from app.services.circuit_boundary import STATUS_VALID, build_circuit_boundary
from app.services.circuit_network import (
    MAX_RESISTANCE_OHMS,
    MIN_RESISTANCE_OHMS,
    validate_multibranch_circuit,
)
from app.services.controlled_circuit_script import CIRCUIT_SCRIPT
from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    trusted_style,
)
from app.services.learning_ui_contract import (
    ANSWER_SCHEMA_REF,
    SUBMISSION_ENTRY,
    SUBMISSION_OWNER,
    SUBMIT_ACTION,
    TEXT_FALLBACK_ID,
    ActivityIdentity,
    DeterministicComputation,
    FallbackPlan,
    LearnerAction,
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
_CIRCUIT_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
_REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")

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
_SWEEP_KEYS = frozenset({"resistorId", "minOhms", "maxOhms", "stepOhms"})


class CircuitTemplateError(ValueError):
    """An input outside the closed controlled-circuit template contract."""


CIRCUIT_ALIGNMENT = validate_param_contract_alignment(
    (
        ParamContractAlignment(
            family=COMPUTATION_FAMILY,
            capability_id=CAPABILITY_ID,
            entry_point=COMPUTE_ENTRY,
        ),
    )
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


def _decimal(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _capability() -> Any:
    capability = capability_by_id(CAPABILITY_ID)
    if capability is None:
        raise CircuitTemplateError(f"capability is not registered: {CAPABILITY_ID}")
    if capability.compute_owner != COMPUTE_OWNER:
        raise CircuitTemplateError(
            f"capability {CAPABILITY_ID} does not name {COMPUTE_OWNER} as its owner"
        )
    return capability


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


def _activity(value: Any) -> dict[str, str]:
    data = _closed(value, _ACTIVITY_KEYS, "activity")
    identity = ActivityIdentity(
        activity_id=_reference(data["activityId"], "activity id"),
        activity_kind=_reference(
            data["activityKind"], "activity kind", MAX_COMPONENT_ID_CHARS
        ),
        objective_id=_reference(data["objectiveId"], "objective id"),
    )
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
    binding = RevisionBinding(
        artifact_id=_reference(data["artifactId"], "artifact id"),
        revision=data["revision"],
    )
    return {"artifactId": binding.artifact_id, "revision": binding.revision}


def _learner_action(answer_component_id: Any) -> dict[str, str]:
    action = LearnerAction(
        action=SUBMIT_ACTION,
        component_id=_reference(
            answer_component_id, "answer component", MAX_COMPONENT_ID_CHARS
        ),
        component_schema_ref=ANSWER_SCHEMA_REF,
        submission_owner=SUBMISSION_OWNER,
        submission_entry=SUBMISSION_ENTRY,
    )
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
    plan = FallbackPlan(
        capability_ids=capability.fallback_ids,
        text_capability_id=TEXT_FALLBACK_ID,
    )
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
    minimum = _number(data["minOhms"], "sweep.minOhms")
    maximum = _number(data["maxOhms"], "sweep.maxOhms")
    step = _number(data["stepOhms"], "sweep.stepOhms")
    if minimum <= 0 or minimum >= maximum:
        raise CircuitTemplateError("sweep range must be increasing and positive")
    if step <= 0 or step > maximum - minimum:
        raise CircuitTemplateError("sweep.stepOhms must fit inside the range")
    if minimum < MIN_RESISTANCE_OHMS or maximum > MAX_RESISTANCE_OHMS:
        raise CircuitTemplateError(
            "sweep range must stay inside the declared resistance bounds"
        )
    return {
        "resistorId": resistor_id,
        "minOhms": minimum,
        "maxOhms": maximum,
        "stepOhms": step,
    }


def _sweep_target(circuit: Mapping[str, Any], sweep: Mapping[str, Any]) -> Any:
    resistors = {str(item["id"]): item for item in circuit["resistors"]}
    target = resistors.get(str(sweep["resistorId"]))
    if target is None:
        raise CircuitTemplateError("sweep.resistorId must name a declared resistor")
    value = float(target["resistanceOhms"])
    if value < float(sweep["minOhms"]) or value > float(sweep["maxOhms"]):
        raise CircuitTemplateError("sweep range must contain the declared resistance")
    return value


def _normalized(payload: Any) -> tuple[dict[str, Any], dict[str, Any]]:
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
        "circuit": dict(_mapping(data["circuit"], "circuit")),
        "sweep": _sweep_shape(data["sweep"]),
    }
    boundary = build_circuit_boundary(normalized["circuit"])
    if boundary["status"] == STATUS_VALID:
        normalized["circuit"] = validate_multibranch_circuit(normalized["circuit"])
        value = _sweep_target(normalized["circuit"], normalized["sweep"])
        normalized["sweep"] = {**normalized["sweep"], "valueOhms": value}
    return normalized, boundary


def validate_controlled_circuit_input(payload: Any) -> dict[str, Any]:
    """Validate the versioned template input and return its normalized form.

    The sweep axis gains its ``valueOhms`` only for a ``valid`` circuit: an
    unsolvable network has no declared resistance for the slider to sit on.
    """
    return _normalized(payload)[0]


def circuit_readings(
    payload: Any, resistor_id: str, value_ohms: float
) -> dict[str, Any]:
    """One sweep position's readings, produced by the circuit owners.

    The Python half of the browser twin in
    :mod:`app.services.controlled_circuit_script`: the same boundary entry point
    decides the status, so a parity test can hold the two implementations equal.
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


def _reading_cell(key: str, label: str, value: Any) -> str:
    return (
        f"<li><strong>{_text(label)}</strong>"
        f'<span id="reading-{key}" data-reading="{_text(label)}">'
        f"{_text(value)}</span></li>"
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
    caption = (
        f"网络示意图：R（{resistor_id}）= {_decimal(sweep['valueOhms'])} Ω "
        "的静态切面；拖动滑杆只重算下方读数，不重画本图。"
    )
    figure = (
        '<figure class="panel">'
        f'<div role="img" aria-label="多支路直流电路静态示意图">{boundary["svg"]}</div>'
        f'<figcaption class="summary">{_text(caption)}</figcaption>'
        "</figure>"
    )
    controls = (
        '<div class="controls">'
        f'<span class="step-label">R（{_text(resistor_id)}）</span>'
        f'<input type="range" id="sweep" min="{_decimal(sweep["minOhms"])}" '
        f'max="{_decimal(sweep["maxOhms"])}" step="{_decimal(sweep["stepOhms"])}" '
        f'value="{_decimal(sweep["valueOhms"])}" '
        f'aria-label="电阻 R（{_text(resistor_id)}）">'
        f'<span class="step-label" id="sweep-value">'
        f"{_decimal(sweep['valueOhms'])} Ω</span>"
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
        f'<h2 data-tone="warn">状态 {_text(boundary["status"])}：'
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
<div class="explainer" data-circuit-template="__TEMPLATE__">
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
        "limits": {
            "minResistanceOhms": MIN_RESISTANCE_OHMS,
            "maxResistanceOhms": MAX_RESISTANCE_OHMS,
        },
    }
    if boundary["status"] == STATUS_VALID:
        data["circuit"] = inputs["circuit"]
        data["sweep"] = inputs["sweep"]
        data["readings"] = boundary["readings"]
    return data


def _render_html(inputs: Mapping[str, Any], boundary: Mapping[str, Any]) -> str:
    body = (
        _valid_body(inputs, boundary)
        if boundary["status"] == STATUS_VALID
        else _degraded_body(boundary)
    )
    return (
        _SHELL.replace("__CSP__", CONTENT_SECURITY_POLICY)
        .replace("__STYLE__", trusted_style())
        .replace("__TEMPLATE__", DOCUMENT_SCHEMA)
        .replace("__BODY__", body)
        .replace("__DATA__", _literal(_data_node(inputs, boundary)))
        .replace("__SCRIPT__", CIRCUIT_SCRIPT)
    )


def build_controlled_circuit_document(payload: Any) -> dict[str, Any]:
    """Build the template document for one versioned input.

    The document carries the existing artifact fields the explainer read path
    decodes (``html``/``summaryMarkdown``/``complexity``/``fallbackBlocks``/
    ``degraded``/``reason``/``textAlternative``) plus the contract blocks and the
    owner's readings, so no second artifact protocol is introduced.
    """
    inputs, boundary = _normalized(payload)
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
    "validate_controlled_circuit_input",
]
