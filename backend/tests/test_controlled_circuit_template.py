"""Controlled circuit template: versioned input, safe degradation, read path (#1174).

What these cases hold down, and why each one exists:

* the input contract is **closed and versioned**, names one payload schema and
  one sweep grid: a missing or unknown field, a circuit that is not
  ``circuit-static/v2``, a sweep that does not start at the circuit's own
  resistance, a value outside the declared resistance bounds or a list that is
  not strictly increasing is refused before any render;
* the renderer **consumes the boundary owner's output**. It pre-solves one frame
  per sweep value and ships the owner's strings, so the frozen script selects a
  frame instead of solving or formatting one: the browser has no number
  formatter, which is what keeps ``122.0703125`` from printing ``122.070313``
  (JavaScript) where the owner prints ``122.070312`` (Python half-to-even);
* an ``invalid`` or ``unknown`` status renders **no reading at all** — no node
  potential, current, drop or power, no slider and no snapshot button, only the
  status card, the reason code and the owner's repair steps;
* the document reuses the Learning UI Contract records for identity, revision,
  learner action and fallback, and the registry entry for the capability, the
  compute owner and the fallback chain: each is compared against its owner, not
  restated, and the circuit family must stay out of the parameter family join;
* the HTML survives the **read path**: ``validate_interactive_html`` accepts the
  registered frozen script and ``project_known_script`` keeps the document
  instead of dropping it to an empty string.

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
    explainer_document,
    explainer_projection,
    learning_ui_contract,
    visual_capability_routing,
)
from app.services.explainer_demo_templates import CONTENT_SECURITY_POLICY

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_DIR = REPO_ROOT / "backend" / "app" / "services"
TEMPLATE_PATH = SERVICE_DIR / "controlled_circuit_template.py"
SCRIPT_PATH = SERVICE_DIR / "controlled_circuit_script.py"
READING_ID_RE = re.compile(r'id="reading-[A-Za-z0-9:-]+"')
DATA_NODE_RE = re.compile(
    r'<script type="application/json" id="explainer-data">(.*?)</script>',
    re.DOTALL,
)
FORBIDDEN_SCRIPT_TOKENS = (
    "toFixed",
    "Math.",
    "circuitReadings",
    "solve",
    "parseFloat",
    "parseInt",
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

#: A resistance whose exact decimal expansion ends in a tie at six places, so
#: ``f"{value:.6f}"`` (half to even) and ``toFixed(6)`` (half away from zero)
#: disagree. The template must show the owner's string, not a second formatter's.
TIE_RESISTANCE = 122.0703125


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
    return {"resistorId": "R1", "valuesOhms": [10, 20, 40]}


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


def _data_node(html: str) -> dict[str, Any]:
    match = DATA_NODE_RE.search(html)
    assert match is not None
    return json.loads(match.group(1))


def _rendered_readings(html: str) -> dict[str, str]:
    return dict(
        re.findall(
            r'id="reading-([A-Za-z0-9:-]+)">([^<]*)</span>',
            html,
        )
    )


def _body_of(html: str) -> str:
    _, _, rest = html.partition("<body>")
    body, _, _ = rest.partition('<script type="application/json"')
    return body


def test_valid_input_is_normalized_and_keeps_the_version() -> None:
    normalized = template.validate_controlled_circuit_input(_input())

    assert normalized["schema"] == template.INPUT_SCHEMA
    assert template.INPUT_SCHEMA == "controlled-circuit-input/v1"
    assert normalized["circuit"]["schema"] == circuit_network.PAYLOAD_SCHEMA
    assert normalized["sweep"]["valuesOhms"] == [10, 20, 40]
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
        {"sweep": {**_sweep(), "valuesOhms": [20, 30]}},
        {"sweep": {**_sweep(), "valuesOhms": [10, 10, 20]}},
        {"sweep": {**_sweep(), "valuesOhms": [10, 40, 20]}},
        {"sweep": {**_sweep(), "valuesOhms": [10]}},
        {"sweep": {**_sweep(), "valuesOhms": [10, 2000000]}},
        {"sweep": {**_sweep(), "valuesOhms": [10, "20"]}},
        {"sweep": {"resistorId": "R1", "minOhms": 5, "maxOhms": 100, "stepOhms": 5}},
        {"activity": {"activityId": "a", "activityKind": "nope", "objectiveId": "o"}},
        {"revision": {"artifactId": "artifact-1", "revision": -1}},
        {"answerComponentId": ""},
        {"circuit": []},
    ],
)
def test_out_of_contract_inputs_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(template.CircuitTemplateError):
        template.validate_controlled_circuit_input(_input(**overrides))


def test_missing_circuit_field_is_refused_before_rendering() -> None:
    payload = _input()
    del payload["circuit"]

    with pytest.raises(template.CircuitTemplateError):
        template.build_controlled_circuit_document(payload)


def test_a_single_loop_payload_is_refused_before_any_solve() -> None:
    """``circuit-static/v1`` is a valid boundary payload but not this contract's."""
    single_loop = {
        "schema": "circuit-static/v1",
        "nodes": [{"id": "A"}, {"id": "B"}],
        "referenceNodeId": "B",
        "source": {
            "id": "V1",
            "positiveNodeId": "A",
            "negativeNodeId": "B",
            "voltageVolts": 9,
        },
        "resistor": {
            "id": "R1",
            "fromNodeId": "A",
            "toNodeId": "B",
            "resistanceOhms": 10,
        },
    }
    assert circuit_boundary.build_circuit_boundary(single_loop)["status"] == (
        circuit_boundary.STATUS_VALID
    )

    with pytest.raises(template.CircuitTemplateError) as captured:
        template.build_controlled_circuit_document(_input(circuit=single_loop))
    assert "circuit-static/v2" in str(captured.value)


def test_the_sweep_must_start_at_the_declared_resistance() -> None:
    with pytest.raises(template.CircuitTemplateError) as captured:
        template.build_controlled_circuit_document(
            _input(sweep={"resistorId": "R1", "valuesOhms": [12, 20, 40]})
        )
    assert "declared resistance" in str(captured.value)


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
    assert 'class="explainer circuit-template"' in html
    assert html.count('type="range"') == 1
    assert 'id="sweep" min="0" max="2" step="1" value="0"' in html
    assert 'id="sweep-value">10 Ω</span>' in html
    assert 'id="snapshot"' in html
    assert boundary["textAlternative"] not in html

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


def test_placeholder_literals_in_the_input_cannot_be_expanded() -> None:
    """A text that spells a shell placeholder must not be replaced by its bytes."""
    hostile = {
        "title": "__SCRIPT__ and __DATA__ and __BODY__",
        "summaryMarkdown": "__SCRIPT__ __CSP__ __STYLE__ __TEMPLATE__",
    }
    document = template.build_controlled_circuit_document(_input(**hostile))
    html = document["html"]

    assert html.count("<script") == 2
    assert html.count(controlled_circuit_script.CIRCUIT_SCRIPT) == 1
    data = _data_node(html)
    assert data["title"] == "__SCRIPT__ and __DATA__ and __BODY__"
    assert data["summary"] == "__SCRIPT__ __CSP__ __STYLE__ __TEMPLATE__"
    explainer_document.validate_interactive_html(html)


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
    body = _body_of(html)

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
    assert READING_ID_RE.search(body) is None
    assert 'class="reading"' not in body
    assert 'type="range"' not in body
    assert 'id="snapshot"' not in body
    assert "<ul" not in body
    assert boundary["reason"] in html
    assert reason_code in html
    for step in boundary["steps"]:
        assert step.replace("'", "&#x27;") in html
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
    assert 'class="explainer circuit-template"' in html
    explainer_document.validate_interactive_html(html)


def test_degraded_data_node_declares_the_status_and_no_frames() -> None:
    open_circuit = _degraded_cases()[0][1]["circuit"]
    document = template.build_controlled_circuit_document(_input(circuit=open_circuit))
    data = _data_node(document["html"])

    assert data["status"] == circuit_boundary.STATUS_INVALID
    assert data["template"] == template.DOCUMENT_SCHEMA
    assert "frames" not in data
    assert data["capabilityId"] == template.CAPABILITY_ID


def test_every_frame_carries_the_owner_readings() -> None:
    payload = _input()
    document = template.build_controlled_circuit_document(payload)
    data = _data_node(document["html"])

    assert len(data["frames"]) == 3
    for frame in data["frames"]:
        expected = template.circuit_readings(
            payload["circuit"], "R1", frame["valueOhms"]
        )
        assert frame["status"] == expected["status"]
        assert frame["readings"] == expected["readings"]
        assert frame["label"] == frame["readings"]["resistors"]["R1"]["resistance"]
    assert data["frames"][0]["readings"] == document["readings"]
    assert [frame["label"] for frame in data["frames"]] == ["10 Ω", "20 Ω", "40 Ω"]


def test_the_label_and_the_reading_row_are_the_same_characters() -> None:
    """One formatter, not two: the slider label is the owner's resistance string."""
    rounded = 12.3456789
    circuit = _circuit()
    circuit["resistors"][0]["resistanceOhms"] = rounded
    payload = _input(
        circuit=circuit,
        sweep={"resistorId": "R1", "valuesOhms": [rounded, 200]},
    )
    document = template.build_controlled_circuit_document(payload)
    data = _data_node(document["html"])
    frame = data["frames"][0]
    owner_row = frame["readings"]["resistors"]["R1"]["resistance"]
    html = document["html"]

    assert owner_row == "12.345679 Ω"
    assert frame["label"] == owner_row
    assert frame["label"] == document["readings"]["resistors"]["R1"]["resistance"]
    assert f'id="sweep-value">{owner_row}</span>' in html
    assert _rendered_readings(html)["resistor-R1-resistance"] == owner_row
    assert f"= {owner_row} 的静态切面" in html
    assert "12.3456789 Ω" not in html


def test_a_tie_prone_resistance_keeps_the_owner_strings() -> None:
    """The half-to-even string is the label too, not a lost extra digit."""
    circuit = _circuit()
    circuit["resistors"][0]["resistanceOhms"] = TIE_RESISTANCE
    payload = _input(
        circuit=circuit,
        sweep={"resistorId": "R1", "valuesOhms": [TIE_RESISTANCE, 200]},
    )
    document = template.build_controlled_circuit_document(payload)
    data = _data_node(document["html"])
    tie_frame = data["frames"][0]
    owner_row = tie_frame["readings"]["resistors"]["R1"]["resistance"]

    assert tie_frame["readings"] == template.circuit_readings(
        circuit, "R1", TIE_RESISTANCE
    )["readings"]
    assert document["readings"] == tie_frame["readings"]
    assert f"{TIE_RESISTANCE:.6f}" == "122.070312"
    assert owner_row == "122.070312 Ω"
    assert tie_frame["label"] == owner_row
    assert f'id="sweep-value">{owner_row}</span>' in document["html"]


def test_the_frozen_script_formats_and_solves_nothing() -> None:
    """The two formatters disagree on a tie, so the script must not own one."""
    node = shutil.which("node")
    script = controlled_circuit_script.CIRCUIT_SCRIPT

    for token in FORBIDDEN_SCRIPT_TOKENS:
        assert token not in script, token
    assert "data.frames" in script
    assert 'type: "zhifan:explainer-height"' in script
    if node is None:
        pytest.skip("Node is required to show the formatter divergence")
    result = subprocess.run(
        [
            node,
            "-e",
            "console.log((122.0703125).toFixed(6))",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() != f"{TIE_RESISTANCE:.6f}"


def test_the_two_family_joins_cannot_shadow_each_other() -> None:
    row = template.CIRCUIT_ALIGNMENT[template.COMPUTATION_FAMILY]
    capability = visual_capability_routing.capability_by_id(template.CAPABILITY_ID)
    assert capability is not None

    assert (
        learning_ui_contract.PARAM_CONTRACT_ALIGNMENT.get(template.COMPUTATION_FAMILY)
        is None
    )
    assert set(learning_ui_contract.PARAM_CONTRACT_ALIGNMENT) == set(
        learning_ui_contract.FAMILY_PARAM_IDS
    )
    for alignment in (
        learning_ui_contract.PARAM_CONTRACT_ALIGNMENT,
        template.CIRCUIT_ALIGNMENT,
    ):
        for entry in alignment.values():
            assert isinstance(entry, learning_ui_contract.ParamContractAlignment)
            assert visual_capability_routing.capability_by_id(entry.capability_id)
    assert row.capability_id == template.CAPABILITY_ID
    assert row.entry_point == template.COMPUTE_ENTRY
    assert capability.compute_owner == template.COMPUTE_OWNER
    with pytest.raises(ValueError):
        learning_ui_contract.validate_param_contract_alignment(
            (
                learning_ui_contract.ParamContractAlignment(
                    family="drifted",
                    capability_id="explainer.missing",
                    entry_point="missing",
                ),
            )
        )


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
    assert (
        document["learnerAction"]["componentSchemaRef"]
        in learning_ui_contract.submit_component_schemas()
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

    submission_gap = visual_capability_routing.route_visual(
        visual_capability_routing.VisualRequest(
            need="multibranch_dc_circuit", requires_submission=True
        )
    )
    assert submission_gap.capability_id == "explainer.static_svg"
    assert "requires_submission" in submission_gap.unmet_requirements


def test_the_read_path_keeps_the_rendered_template() -> None:
    document = template.build_controlled_circuit_document(_input())
    html = document["html"]

    explainer_document.validate_interactive_html(html)
    assert explainer_projection.project_known_script(html) == html

    wired = explainer_projection.wire_document(
        {"document": {**document, "kind": "interactive_html"}}
    )
    assert wired["html"] == html
    assert wired["complexity"] == "interactive"
    assert wired["degraded"] is False

    degraded = template.build_controlled_circuit_document(
        _input(circuit=_degraded_cases()[0][1]["circuit"])
    )
    assert explainer_projection.project_known_script(degraded["html"]) == (
        degraded["html"]
    )


def test_an_unregistered_script_is_still_projected_away() -> None:
    document = template.build_controlled_circuit_document(_input())
    html = document["html"].replace(
        controlled_circuit_script.CIRCUIT_SCRIPT, "(function () { })();"
    )

    assert explainer_projection.project_known_script(html) == ""
    with pytest.raises(ValueError):
        explainer_document.validate_interactive_html(html)


def test_the_frozen_script_is_byte_stable() -> None:
    script = controlled_circuit_script.CIRCUIT_SCRIPT

    assert (
        hashlib.sha256(script.encode("utf-8")).hexdigest()
        == controlled_circuit_script.CIRCUIT_SCRIPT_SHA256
    )
    assert script.count("postMessage") >= 1


def test_the_data_node_validator_refuses_a_shape_change() -> None:
    document = template.build_controlled_circuit_document(_input())
    data = _data_node(document["html"])

    template.validate_controlled_circuit_data_node(data)
    for mutated in (
        {**data, "capabilityId": "explainer.other"},
        {**data, "status": "bogus"},
        {**data, "frames": data["frames"][:1]},
        {**data, "frames": []},
        {key: value for key, value in data.items() if key != "frames"},
    ):
        with pytest.raises(template.CircuitTemplateError):
            template.validate_controlled_circuit_data_node(mutated)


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
