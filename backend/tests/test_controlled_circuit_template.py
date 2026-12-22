"""Controlled circuit template: versioned input, safe degradation, twin parity (#1174).

What these cases hold down, and why each one exists:

* the input contract is **closed and versioned**: a missing field, an unknown
  field, a wrong schema, a sweep that does not name a declared resistor or a
  range outside the declared resistance bounds is refused, so a half-valid input
  cannot reach the renderer;
* the renderer **consumes the boundary owner's output**. The readings shown are
  the strings ``build_circuit_boundary`` returns, the schematic is the owner's
  allowlisted SVG, and no electrical quantity is recomputed here;
* an ``invalid`` or ``unknown`` status renders **no reading at all** — no node
  potential, current, drop or power, no slider and no snapshot button, only the
  status card, the reason code and the owner's repair steps;
* the document reuses the Learning UI Contract records for identity, revision,
  learner action and fallback, and the registry entry for the capability, the
  compute owner and the fallback chain: each is compared against its owner, not
  restated;
* the browser twin in ``controlled_circuit_script`` is executed under Node and
  compared with the Python owner for a sweep of resistance values, because two
  implementations of one solve are allowed only while a test holds them equal.

``SINGULAR_NETWORK`` is not reachable through the closed ``circuit-static/v2``
contract: a redundant or conflicting ideal-source constraint is refused by the
boundary's own source analysis before the linear solve runs, so the singular
class is covered by the two ``unknown`` cases below (``DISCONNECTED_NETWORK`` and
``FLOATING_NODE``), which reach the same no-reading degradation.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    circuit_boundary,
    circuit_network,
    controlled_circuit_script,
    controlled_circuit_template as template,
    learning_ui_contract,
    visual_capability_routing,
)
from app.services.explainer_demo_templates import CONTENT_SECURITY_POLICY

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = REPO_ROOT / "backend" / "app" / "services"
TEMPLATE_PATH = SERVICE_DIR / "controlled_circuit_template.py"
SCRIPT_PATH = SERVICE_DIR / "controlled_circuit_script.py"
READING_ID_RE = re.compile(r'id="reading-[A-Za-z0-9:-]+"')
FORBIDDEN_SCRIPT_TOKENS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "XMLHttpRequest",
    "fetch(",
    "localStorage",
    "sessionStorage",
    "importScripts",
)


def _circuit() -> dict[str, Any]:
    return {
        "schema": "circuit-static/v2",
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}],
        "referenceNodeId": "C",
        "sources": [
            {
                "id": "V1",
                "positiveNodeId": "A",
                "negativeNodeId": "C",
                "voltageVolts": 12,
            }
        ],
        "resistors": [
            {"id": "R1", "fromNodeId": "A", "toNodeId": "B", "resistanceOhms": 10},
            {"id": "R2", "fromNodeId": "B", "toNodeId": "C", "resistanceOhms": 20},
            {"id": "R3", "fromNodeId": "A", "toNodeId": "B", "resistanceOhms": 40},
        ],
    }


def _sweep() -> dict[str, Any]:
    return {"resistorId": "R1", "minOhms": 5, "maxOhms": 100, "stepOhms": 5}


def _input(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": template.INPUT_SCHEMA,
        "title": "分压网络的多支路读数",
        "summaryMarkdown": (
            "R1 与 R3 并联后与 R2 分压，R1 变化时节点 B 的电势随之变化。"
        ),
        "activity": {
            "activityId": "activity-circuit-1",
            "activityKind": "practice",
            "objectiveId": "objective-circuit-1",
        },
        "revision": {"artifactId": "artifact-circuit-1", "revision": 2},
        "answerComponentId": "answer-circuit-1",
        "circuit": _circuit(),
        "sweep": _sweep(),
    }
    payload.update(overrides)
    return payload


def _rendered_readings(html: str) -> dict[str, str]:
    return dict(
        re.findall(
            r'id="reading-([A-Za-z0-9:-]+)" data-reading="[^"]*">([^<]*)</span>',
            html,
        )
    )


def test_valid_input_is_normalized_and_keeps_the_version() -> None:
    normalized = template.validate_controlled_circuit_input(_input())

    assert normalized["schema"] == template.INPUT_SCHEMA
    assert template.INPUT_SCHEMA == "controlled-circuit-input/v1"
    assert normalized["sweep"]["valueOhms"] == 10
    assert normalized["circuit"]["schema"] == circuit_network.PAYLOAD_SCHEMA
    assert normalized["activity"]["activityKind"] == "practice"
    assert normalized["revision"] == {"artifactId": "artifact-circuit-1", "revision": 2}


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": ""},
        {"summaryMarkdown": "   "},
        {"schema": "controlled-circuit-input/v2"},
        {"unexpected": 1},
        {"sweep": {**_sweep(), "resistorId": "R9"}},
        {"sweep": {**_sweep(), "minOhms": 11}},
        {"sweep": {**_sweep(), "maxOhms": 2000000}},
        {"sweep": {**_sweep(), "stepOhms": 0}},
        {"activity": {"activityId": "a", "activityKind": "nope", "objectiveId": "o"}},
        {"revision": {"artifactId": "artifact-1", "revision": -1}},
        {"answerComponentId": ""},
        {"circuit": []},
    ],
)
def test_out_of_contract_inputs_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        template.validate_controlled_circuit_input(_input(**overrides))


def test_missing_circuit_field_is_refused_before_rendering() -> None:
    payload = _input()
    del payload["circuit"]

    with pytest.raises(template.CircuitTemplateError):
        template.build_controlled_circuit_document(payload)


def test_valid_render_carries_the_owner_readings_and_one_slider() -> None:
    payload = _input()
    boundary = circuit_boundary.build_circuit_boundary(payload["circuit"])
    document = template.build_controlled_circuit_document(payload)

    assert document["status"] == circuit_boundary.STATUS_VALID
    assert document["degraded"] is False
    assert document["complexity"] == "interactive"
    assert document["readings"] == boundary["readings"]
    assert document["svg"] == boundary["svg"]
    assert document["fallbackBlocks"] == []

    html = document["html"]
    assert CONTENT_SECURITY_POLICY in html
    assert "allow-same-origin" not in html
    assert 'data-circuit-template="controlled-circuit-template/v1"' in html
    assert html.count('type="range"') == 1
    assert 'id="sweep" min="5" max="100" step="5" value="10"' in html
    assert 'id="snapshot"' in html
    assert boundary["textAlternative"] not in html
    assert boundary["solution"]["referenceNodeId"] + " = 0 V" in boundary["svg"]

    cells = _rendered_readings(html)
    assert cells["node-A"] == boundary["readings"]["nodePotentials"]["A"]
    assert cells["node-B"] == boundary["readings"]["nodePotentials"]["B"]
    assert cells["check-kcl"] == boundary["readings"]["kclResidual"]
    assert (
        cells["resistor-R1-current"]
        == boundary["readings"]["resistors"]["R1"]["current"]
    )
    assert cells["source-V1-current"] == boundary["readings"]["sources"]["V1"][
        "currentOutOfPositiveTerminal"
    ]


def test_valid_render_is_byte_stable_for_one_input() -> None:
    first = template.build_controlled_circuit_document(_input())["html"]
    second = template.build_controlled_circuit_document(_input())["html"]

    assert first == second


def test_model_text_reaches_the_page_escaped_and_never_as_markup() -> None:
    hostile = {
        "title": "</h1><script>alert(1)</script>",
        "summaryMarkdown": '<img src=x onerror="alert(1)">',
    }
    html = template.build_controlled_circuit_document(_input(**hostile))["html"]

    assert html.count("<script") == 2
    assert "</h1><script>" not in html
    escaped_title = '\\u003c/h1\\u003e\\u003cscript\\u003ealert(1)\\u003c/script\\u003e'
    escaped_summary = '\\u003cimg src=x onerror=\\"alert(1)\\"\\u003e'
    assert escaped_title in html
    assert escaped_summary in html
    assert 'onerror="alert(1)"' not in html


def _body_of(html: str) -> str:
    _, _, rest = html.partition("<body>")
    body, _, _ = rest.partition('<script type="application/json"')
    return body


def _degraded_cases() -> list[tuple[str, dict[str, Any], str]]:
    open_circuit = _circuit()
    open_circuit["resistors"] = [
        {**open_circuit["resistors"][0], "resistanceOhms": "open"},
        open_circuit["resistors"][1],
        open_circuit["resistors"][2],
    ]
    contract_violation = _circuit()
    del contract_violation["referenceNodeId"]
    disconnected = {
        "schema": "circuit-static/v2",
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}, {"id": "D"}],
        "referenceNodeId": "C",
        "sources": [
            {
                "id": "V1",
                "positiveNodeId": "A",
                "negativeNodeId": "C",
                "voltageVolts": 9,
            }
        ],
        "resistors": [
            {"id": "R1", "fromNodeId": "B", "toNodeId": "D", "resistanceOhms": 30}
        ],
    }
    floating = {
        "schema": "circuit-static/v2",
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}, {"id": "D"}],
        "referenceNodeId": "C",
        "sources": [
            {
                "id": "V1",
                "positiveNodeId": "A",
                "negativeNodeId": "C",
                "voltageVolts": 9,
            }
        ],
        "resistors": [
            {"id": "R1", "fromNodeId": "A", "toNodeId": "B", "resistanceOhms": 30}
        ],
    }
    return [
        ("open-circuit", {"circuit": open_circuit}, "OPEN_CIRCUIT"),
        ("contract-violation", {"circuit": contract_violation}, "CONTRACT_VIOLATION"),
        ("disconnected", {"circuit": disconnected}, "DISCONNECTED_NETWORK"),
        ("floating", {"circuit": floating}, "FLOATING_NODE"),
    ]


@pytest.mark.parametrize(
    ("case_id", "overrides", "reason_code"),
    _degraded_cases(),
    ids=lambda item: str(item),
)
def test_degraded_status_renders_no_reading_at_all(
    case_id: str, overrides: dict[str, Any], reason_code: str
) -> None:
    boundary = circuit_boundary.build_circuit_boundary(overrides["circuit"])
    assert boundary["reasonCode"] == reason_code, case_id
    assert boundary["status"] in {
        circuit_boundary.STATUS_INVALID,
        circuit_boundary.STATUS_UNKNOWN,
    }

    document = template.build_controlled_circuit_document(_input(**overrides))
    html = document["html"]

    assert document["status"] == boundary["status"]
    assert document["reasonCode"] == reason_code
    assert document["reason"] == f"circuit:{reason_code}"
    assert document["degraded"] is True
    assert document["complexity"] == "static_card"
    assert document["readings"] is None
    assert document["textAlternative"] == boundary["textAlternative"]
    assert document["fallbackBlocks"] == [
        {"kind": "text", "text": boundary["textAlternative"]}
    ]
    assert READING_ID_RE.search(html) is None
    assert 'type="range"' not in html
    assert 'id="snapshot"' not in html
    assert boundary["reason"] in html
    assert reason_code in html
    for step in boundary["steps"]:
        assert step.replace("'", "&#x27;") in html
    body = _body_of(html)
    assert READING_ID_RE.search(body) is None
    assert 'data-reading=' not in body
    assert 'type="range"' not in body
    assert 'id="snapshot"' not in body
    assert "<ul" not in body
    for reading in (
        "12 V",
        "+0.428571 A",
        "8.571429 V",
        "5.142857 W",
        "（参考地）",
        "9.818182 V",
    ):
        assert reading not in body
    assert CONTENT_SECURITY_POLICY in html
    assert 'data-circuit-template="controlled-circuit-template/v1"' in html


def test_degraded_data_node_declares_the_status_and_no_circuit() -> None:
    open_circuit = _degraded_cases()[0][1]["circuit"]
    document = template.build_controlled_circuit_document(_input(circuit=open_circuit))
    data = json.loads(
        re.search(
            r'<script type="application/json" id="explainer-data">(.*?)</script>',
            document["html"],
            re.DOTALL,
        ).group(1)
    )

    assert data["status"] == circuit_boundary.STATUS_INVALID
    assert data["template"] == template.DOCUMENT_SCHEMA
    assert "circuit" not in data
    assert "readings" not in data
    assert data["capabilityId"] == template.CAPABILITY_ID


def test_document_reuses_the_learning_ui_contract_blocks() -> None:
    document = template.build_controlled_circuit_document(_input())
    capability = visual_capability_routing.capability_by_id(template.CAPABILITY_ID)
    assert capability is not None
    alignment = template.CIRCUIT_ALIGNMENT[template.COMPUTATION_FAMILY]

    assert document["capabilityId"] == capability.id == "explainer.circuit_network"
    assert document["contractVersion"] == template.INPUT_SCHEMA
    assert document["fallback"] == {
        "capabilityIds": list(capability.fallback_ids),
        "textCapabilityId": learning_ui_contract.TEXT_FALLBACK_ID,
    }
    assert document["learnerAction"] == {
        "action": learning_ui_contract.SUBMIT_ACTION,
        "componentId": "answer-circuit-1",
        "componentSchemaRef": learning_ui_contract.ANSWER_SCHEMA_REF,
        "submissionOwner": learning_ui_contract.SUBMISSION_OWNER,
        "submissionEntry": learning_ui_contract.SUBMISSION_ENTRY,
    }
    assert document["learnerAction"]["componentSchemaRef"] in (
        learning_ui_contract.submit_component_schemas()
    )
    assert document["revision"] == {"artifactId": "artifact-circuit-1", "revision": 2}
    assert document["activity"]["objectiveId"] == "objective-circuit-1"
    assert document["computation"] == {
        "family": template.COMPUTATION_FAMILY,
        "computeOwner": capability.compute_owner,
        "entryPoint": alignment.entry_point,
    }
    assert document["provenance"] == "deterministic_circuit_template"


def test_capability_entry_points_at_the_existing_circuit_owners() -> None:
    capability = visual_capability_routing.capability_by_id("explainer.circuit_network")
    assert capability is not None
    assert capability.family == "explainer_template"
    assert capability.interaction == "local"
    assert capability.needs == ("multibranch_dc_circuit",)
    assert capability.compute_owner == "app.services.circuit_boundary"
    assert capability.schema_ref == "controlled_circuit_input_v1"
    assert capability.renderer == (
        "app.services.controlled_circuit_template.render_controlled_circuit_html"
    )
    assert capability.fallback_ids == (
        "explainer.static_svg",
        "explainer.steps",
        "text.markdown",
    )
    for fallback_id in capability.fallback_ids:
        assert visual_capability_routing.capability_by_id(fallback_id) is not None
    target = visual_capability_routing.resolve_schema_ref(capability.schema_ref)
    assert target.validators[0].module == "app.services.controlled_circuit_template"
    assert target.validators[0].attribute == "validate_controlled_circuit_input"
    assert callable(template.render_controlled_circuit_html)


def test_the_request_routes_to_the_registered_capability() -> None:
    decision = visual_capability_routing.route_visual(
        visual_capability_routing.VisualRequest(
            need="multibranch_dc_circuit", requires_interaction=True
        )
    )

    assert decision.fallback_used is False
    assert decision.capability_id == "explainer.circuit_network"
    assert decision.compute_owner == "app.services.circuit_boundary"

    compute_gap = visual_capability_routing.route_visual(
        visual_capability_routing.VisualRequest(
            need="multibranch_dc_circuit", requires_submission=True
        )
    )
    assert compute_gap.capability_id == "explainer.static_svg"
    assert "requires_submission" in compute_gap.unmet_requirements


def test_the_browser_twin_matches_the_python_owner() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen circuit twin")

    payload = _circuit()
    values = [5, 10, 12.5, 33, 100, 1, 0.001]
    script = controlled_circuit_script.CIRCUIT_SCRIPT
    start = script.index("// --- circuit math")
    end = script.index("// --- end circuit math ---")
    program = (
        script[start:end]
        + "\nvar payload = "
        + json.dumps(payload)
        + ";\nvar values = "
        + json.dumps(values)
        + ";\nconsole.log(JSON.stringify(values.map(function (value) {"
        + " return circuitReadings(payload, 'R1', value); })));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr

    for value, page in zip(values, json.loads(result.stdout), strict=True):
        expected = template.circuit_readings(payload, "R1", value)
        assert page["status"] == expected["status"], value
        assert page["readings"] == json.loads(json.dumps(expected["readings"])), value


def test_the_browser_twin_refuses_values_outside_the_declared_range() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen circuit twin")

    payload = _circuit()
    values = [0.0005, 2000000]
    script = controlled_circuit_script.CIRCUIT_SCRIPT
    program = (
        script[
            script.index("// --- circuit math") : script.index(
                "// --- end circuit math ---"
            )
        ]
        + "\nvar payload = "
        + json.dumps(payload)
        + ";\nvar values = "
        + json.dumps(values)
        + ";\nconsole.log(JSON.stringify(values.map(function (value) {"
        + " return circuitReadings(payload, 'R1', value); })));\n"
    )
    result = subprocess.run(
        [node, "-e", program], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr

    for value, page in zip(values, json.loads(result.stdout), strict=True):
        expected = template.circuit_readings(payload, "R1", value)
        assert expected["status"] == circuit_boundary.STATUS_INVALID
        assert expected["reasonCode"] == circuit_boundary.REASON_RESISTANCE_OUT_OF_RANGE
        assert page["status"] == circuit_boundary.STATUS_INVALID, value
        assert "readings" not in page


def test_the_data_node_publishes_the_owner_readings_for_the_initial_value() -> None:
    payload = _input()
    boundary = circuit_boundary.build_circuit_boundary(payload["circuit"])
    document = template.build_controlled_circuit_document(payload)
    data = json.loads(
        re.search(
            r'<script type="application/json" id="explainer-data">(.*?)</script>',
            document["html"],
            re.DOTALL,
        ).group(1)
    )

    assert data["status"] == circuit_boundary.STATUS_VALID
    assert data["readings"] == boundary["readings"]
    assert data["sweep"]["valueOhms"] == 10
    assert data["limits"] == {
        "minResistanceOhms": circuit_network.MIN_RESISTANCE_OHMS,
        "maxResistanceOhms": circuit_network.MAX_RESISTANCE_OHMS,
    }
    assert data["snapshotLabel"] == template.SNAPSHOT_LABEL


def test_the_frozen_script_is_stable_and_has_no_network_or_markup_surface() -> None:
    script = controlled_circuit_script.CIRCUIT_SCRIPT

    assert (
        hashlib.sha256(script.encode("utf-8")).hexdigest()
        == controlled_circuit_script.CIRCUIT_SCRIPT_SHA256
    )
    for token in FORBIDDEN_SCRIPT_TOKENS:
        assert token not in script, token
    assert script.count("postMessage") >= 1
    assert 'type: "zhifan:explainer-height"' in script


def test_the_template_module_writes_nothing_and_calls_no_model() -> None:
    tree = ast.parse(TEMPLATE_PATH.read_text(encoding="utf-8"))
    imported = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }

    assert not any(module.startswith("app.storage") for module in imported)
    assert not any(module.startswith("app.api") for module in imported)
    for module in imported:
        assert "model_access" not in module
        assert "provider" not in module
        assert "sqlite3" not in module
        assert "urllib" not in module
        assert "socket" not in module
    assert SCRIPT_PATH.is_file()
