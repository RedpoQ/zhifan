"""Multi-branch DC circuit static contract, solver, SVG and demo (#1090)."""
from __future__ import annotations

import ast
import hashlib
import json
import socket
import sqlite3
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    circuit_network,
    circuit_network_presentation,
    circuit_static,
    explainer_svg_visualization as svg_viz,
    model_access,
)
from evals import circuit_multibranch_demo as demo

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = (
    REPO_ROOT
    / "backend"
    / "evals"
    / "fixtures"
    / "circuit_multibranch"
    / "golden_cases.json"
)
FORBIDDEN_SVG_MARKERS = (
    "<script",
    "<foreignObject",
    "style=",
    "href=",
    "url(",
    "http://",
    "https://",
    "data:",
    "<!--",
    "<?",
)


def _load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _base_payload() -> dict[str, Any]:
    return {
        "schema": "circuit-static/v2",
        "nodes": [{"id": "N0"}, {"id": "N1"}],
        "referenceNodeId": "N0",
        "sources": [
            {
                "id": "V1",
                "positiveNodeId": "N1",
                "negativeNodeId": "N0",
                "voltageVolts": 10,
            }
        ],
        "resistors": [
            {
                "id": "R1",
                "fromNodeId": "N1",
                "toNodeId": "N0",
                "resistanceOhms": 5,
            }
        ],
    }


def _assert_subset(actual: Any, expected: Any, path: str = "") -> None:
    if isinstance(expected, Mapping):
        assert isinstance(actual, Mapping), path
        for key, value in expected.items():
            assert key in actual, f"{path}.{key}"
            _assert_subset(actual[key], value, f"{path}.{key}")
    elif isinstance(expected, (int, float)) and not isinstance(expected, bool):
        assert actual == pytest.approx(expected), path
    else:
        assert actual == expected, path


def test_golden_cases_cover_hand_calculated_multibranch_values() -> None:
    fixture = _load_fixture()
    assert fixture["schema"] == "circuit-multibranch-golden/v1"
    assert fixture["issue"] == 1090
    assert len(fixture["cases"]) == 5
    for case in fixture["cases"]:
        expected = case["expected"]
        presentation = circuit_network_presentation.build_circuit_network(
            case["payload"]
        )
        solution = presentation["solution"]
        readings = presentation["readings"]
        svg = presentation["svg"]
        text = presentation["textAlternative"]

        assert presentation["schema"] == (
            circuit_network_presentation.PRESENTATION_SCHEMA
        )
        assert solution["schema"] == circuit_network.SOLUTION_SCHEMA
        assert solution["nodePotentialsVolts"] == pytest.approx(
            expected["nodePotentialsVolts"]
        )
        assert solution["nodePotentialsVolts"][solution["referenceNodeId"]] == 0.0
        sources_by_id = {item["id"]: item for item in solution["sources"]}
        resistors_by_id = {item["id"]: item for item in solution["resistors"]}
        _assert_subset(sources_by_id, expected["sources"], "sources")
        _assert_subset(resistors_by_id, expected["resistors"], "resistors")
        _assert_subset(readings, expected["readings"], "readings")
        checks = solution["checks"]
        assert checks["kclResidualAmps"] == pytest.approx(0.0, abs=1e-12)
        assert checks["kvlResidualVolts"] == pytest.approx(0.0, abs=1e-12)
        assert checks["powerResidualWatts"] == pytest.approx(0.0, abs=1e-12)
        assert max(
            abs(value) for value in checks["nodeCurrentResidualsAmps"].values()
        ) == pytest.approx(0.0, abs=1e-12)
        delivered_total = sum(
            item["deliveredPowerWatts"] for item in solution["sources"]
        )
        absorbed_total = sum(
            item["powerAbsorbedWatts"] for item in solution["resistors"]
        )
        assert delivered_total == pytest.approx(absorbed_total)

        for phrase in expected["textMustContain"]:
            assert phrase in text
        assert svg_viz.validate_inline_svg(svg) == svg
        assert presentation["svgSecurity"] == {
            "validator": "explainer_svg_visualization.validate_inline_svg",
            "passed": True,
        }
        for marker in FORBIDDEN_SVG_MARKERS:
            assert marker not in svg
        assert "参考地" in svg
        assert "参考地" in text
        for node_id, display in readings["nodePotentials"].items():
            assert node_id in svg
            assert display in svg
        for source_id in sources_by_id:
            assert source_id in svg
        forward_count = 0
        reverse_count = 0
        zero_count = 0
        for resistor_id, reading in readings["resistors"].items():
            assert resistor_id in svg
            assert reading["current"] in svg
            assert reading["actualDirection"] in svg
            if reading["arrowDirection"] == "forward":
                forward_count += 1
            elif reading["arrowDirection"] == "reverse":
                reverse_count += 1
            else:
                zero_count += 1
        assert svg.count('points="798,') == forward_count
        assert svg.count('points="742,') == reverse_count
        assert svg.count('stroke="#64748b"') == zero_count


def test_golden_invalid_cases_are_explicitly_rejected_with_closed_set_codes() -> None:
    fixture = _load_fixture()
    assert len(fixture["invalidCases"]) >= 20
    for case in fixture["invalidCases"]:
        with pytest.raises(circuit_network.CircuitContractError) as exc_info:
            circuit_network_presentation.build_circuit_network(case["payload"])
        assert exc_info.value.code == case["expectedCode"], case["id"]
        assert str(exc_info.value).startswith(f"{case['expectedCode']}: ")


def test_missing_or_unknown_reference_node_is_refused_not_guessed() -> None:
    payload = _base_payload()
    payload.pop("referenceNodeId")
    with pytest.raises(circuit_network.CircuitContractError) as missing:
        circuit_network.solve_circuit_network(payload)
    assert missing.value.code == "MISSING_FIELD"
    for value in (None, "NX", 0):
        payload = _base_payload()
        payload["referenceNodeId"] = value
        with pytest.raises(circuit_network.CircuitContractError) as invalid:
            circuit_network.solve_circuit_network(payload)
        assert invalid.value.code == "INVALID_REFERENCE_NODE"
    v1_payload = {
        "schema": circuit_static.PAYLOAD_SCHEMA,
        "nodes": [{"id": "A"}, {"id": "B"}],
        "referenceNodeId": "B",
        "source": {
            "id": "V1",
            "positiveNodeId": "A",
            "negativeNodeId": "B",
            "voltageVolts": 12,
        },
        "resistor": {
            "id": "R1",
            "fromNodeId": "A",
            "toNodeId": "B",
            "resistanceOhms": 4,
        },
    }
    assert circuit_network.PAYLOAD_SCHEMA != circuit_static.PAYLOAD_SCHEMA
    with pytest.raises(circuit_network.CircuitContractError) as v1:
        circuit_network.solve_circuit_network(v1_payload)
    assert v1.value.code == "MISSING_FIELD"


@pytest.mark.parametrize(
    ("field", "value", "expected_code"),
    [
        ("voltageVolts", float("nan"), "INVALID_VOLTAGE"),
        ("voltageVolts", float("inf"), "INVALID_VOLTAGE"),
        ("voltageVolts", True, "INVALID_VOLTAGE"),
        ("voltageVolts", -5, "INVALID_VOLTAGE"),
        ("voltageVolts", 1000.0001, "INVALID_VOLTAGE"),
        ("resistanceOhms", float("nan"), "INVALID_RESISTANCE"),
        ("resistanceOhms", float("inf"), "INVALID_RESISTANCE"),
        ("resistanceOhms", False, "INVALID_RESISTANCE"),
        ("resistanceOhms", -1, "INVALID_RESISTANCE"),
        ("resistanceOhms", 1000000.0001, "INVALID_RESISTANCE"),
    ],
)
def test_non_finite_or_wrong_numeric_types_are_rejected(
    field: str, value: Any, expected_code: str
) -> None:
    payload = _base_payload()
    if field == "voltageVolts":
        payload["sources"][0][field] = value
    else:
        payload["resistors"][0][field] = value
    with pytest.raises(circuit_network.CircuitContractError) as exc_info:
        circuit_network.solve_circuit_network(payload)
    assert exc_info.value.code == expected_code


def test_singular_networks_are_refused_instead_of_guessing() -> None:
    floating = _base_payload()
    floating["nodes"].append({"id": "N2"})
    with pytest.raises(circuit_network.CircuitContractError) as floating_error:
        circuit_network.solve_circuit_network(floating)
    assert floating_error.value.code == "SINGULAR_NETWORK"

    conflicting = _base_payload()
    conflicting["sources"].append(
        {
            "id": "V2",
            "positiveNodeId": "N1",
            "negativeNodeId": "N0",
            "voltageVolts": 4,
        }
    )
    conflicting["resistors"].append(
        {
            "id": "R2",
            "fromNodeId": "N1",
            "toNodeId": "N0",
            "resistanceOhms": 2,
        }
    )
    with pytest.raises(circuit_network.CircuitContractError) as conflict_error:
        circuit_network.solve_circuit_network(conflicting)
    assert conflict_error.value.code == "SINGULAR_NETWORK"

    equal_parallel = _base_payload()
    equal_parallel["sources"].append(
        {
            "id": "V2",
            "positiveNodeId": "N1",
            "negativeNodeId": "N0",
            "voltageVolts": 10,
        }
    )
    with pytest.raises(circuit_network.CircuitContractError) as equal_error:
        circuit_network.solve_circuit_network(equal_parallel)
    assert equal_error.value.code == "SINGULAR_NETWORK"


def test_signed_current_and_source_power_flip_with_direction_and_reference() -> None:
    reversed_branch = _base_payload()
    reversed_branch["resistors"] = [
        {
            "id": "R1",
            "fromNodeId": "N1",
            "toNodeId": "N0",
            "resistanceOhms": 5,
        },
        {
            "id": "R2",
            "fromNodeId": "N0",
            "toNodeId": "N1",
            "resistanceOhms": 10,
        },
    ]
    presentation = circuit_network_presentation.build_circuit_network(
        reversed_branch
    )
    resistors = {item["id"]: item for item in presentation["solution"]["resistors"]}
    assert resistors["R1"]["currentAmps"] == pytest.approx(2.0)
    assert resistors["R2"]["currentAmps"] == pytest.approx(-1.0)
    assert resistors["R2"]["voltageDropVolts"] == pytest.approx(-10.0)
    assert resistors["R2"]["actualCurrentFromNodeId"] == "N1"
    assert resistors["R2"]["actualCurrentToNodeId"] == "N0"
    assert presentation["readings"]["resistors"]["R2"]["arrowDirection"] == "reverse"

    two_source = {
        "schema": "circuit-static/v2",
        "nodes": [{"id": "N0"}, {"id": "A"}, {"id": "B"}],
        "referenceNodeId": "N0",
        "sources": [
            {
                "id": "V1",
                "positiveNodeId": "A",
                "negativeNodeId": "N0",
                "voltageVolts": 12,
            },
            {
                "id": "V2",
                "positiveNodeId": "B",
                "negativeNodeId": "N0",
                "voltageVolts": 5,
            },
        ],
        "resistors": [
            {
                "id": "R1",
                "fromNodeId": "A",
                "toNodeId": "B",
                "resistanceOhms": 7,
            },
            {
                "id": "R2",
                "fromNodeId": "B",
                "toNodeId": "N0",
                "resistanceOhms": 10,
            },
        ],
    }
    solution = circuit_network.solve_circuit_network(two_source)
    sources = {item["id"]: item for item in solution["sources"]}
    assert sources["V1"]["currentOutOfPositiveTerminalAmps"] == pytest.approx(1.0)
    assert sources["V2"]["currentOutOfPositiveTerminalAmps"] == pytest.approx(-0.5)
    assert sources["V2"]["deliveredPowerWatts"] == pytest.approx(-2.5)
    assert solution["checks"]["powerResidualWatts"] == pytest.approx(0.0, abs=1e-12)

    shifted_reference = json.loads(json.dumps(_base_payload()))
    shifted_reference["nodes"] = [
        {"id": "N0"},
        {"id": "N1"},
        {"id": "N2"},
    ]
    shifted_reference["referenceNodeId"] = "N2"
    shifted_reference["resistors"] = [
        {
            "id": "R1",
            "fromNodeId": "N1",
            "toNodeId": "N2",
            "resistanceOhms": 4,
        },
        {
            "id": "R2",
            "fromNodeId": "N2",
            "toNodeId": "N0",
            "resistanceOhms": 8,
        },
    ]
    shifted_reference["sources"][0]["voltageVolts"] = 12
    shifted = circuit_network.solve_circuit_network(shifted_reference)
    assert shifted["nodePotentialsVolts"] == pytest.approx(
        {"N0": -8.0, "N1": 4.0, "N2": 0.0}
    )


def test_solver_is_deterministic_for_repeating_decimal_network() -> None:
    payload = _base_payload()
    payload["nodes"] = [{"id": "N0"}, {"id": "N1"}, {"id": "N2"}]
    payload["sources"][0]["voltageVolts"] = 10
    payload["resistors"] = [
        {
            "id": "R1",
            "fromNodeId": "N1",
            "toNodeId": "N2",
            "resistanceOhms": 1,
        },
        {
            "id": "R2",
            "fromNodeId": "N2",
            "toNodeId": "N0",
            "resistanceOhms": 2,
        },
    ]
    first = circuit_network_presentation.build_circuit_network(payload)
    second = circuit_network_presentation.build_circuit_network(payload)
    assert first == second
    assert first["solution"]["nodePotentialsVolts"]["N2"] == pytest.approx(20 / 3)
    assert first["solution"]["resistors"][0]["currentAmps"] == pytest.approx(10 / 3)
    assert first["readings"]["resistors"]["R1"]["current"] == "+3.333333 A"
    assert first["readings"]["resistors"]["R2"]["voltageDrop"] == "+6.666667 V"


def test_text_fallback_and_svg_replay_reference_signs_and_zero_branch() -> None:
    fixture = _load_fixture()
    bridge = next(
        case
        for case in fixture["cases"]
        if case["id"] == "balanced-bridge-zero-bridge-current-reference-b"
    )
    presentation = circuit_network_presentation.build_circuit_network(
        bridge["payload"]
    )
    text = presentation["textAlternative"]
    svg = presentation["svg"]
    assert "N0 = -8 V" in text
    assert "B = 0 V（参考地）" in text
    assert "实际电流方向：B 与 C 等电势（零电流）" in text
    assert "KCL 残差 0 A；KVL 残差 0 V；功率残差 0 W" in text
    assert svg_viz.validate_inline_svg(svg) == svg
    assert 'stroke="#64748b"' in svg
    assert svg.count('stroke="#64748b"') == 1
    assert "B 与 C 等电势（零电流）" in svg
    for marker in FORBIDDEN_SVG_MARKERS:
        assert marker not in svg


def test_offline_demo_replays_golden_and_invalid_cases_with_zero_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "offline circuit demo must not open network, database or model"
        )

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(model_access, "require_client", forbidden)
    monkeypatch.setattr(model_access, "resolve", forbidden)
    monkeypatch.setattr(model_access, "client_if_available", forbidden)

    report = demo.run_demo()
    assert report["schema"] == demo.SCHEMA
    assert report["issue"] == 1090
    assert report["status"] == "PASS"
    assert report["summary"]["validPassed"] == 5
    assert report["summary"]["validTotal"] == 5
    assert report["summary"]["invalidRejected"] == report["summary"]["invalidTotal"]
    assert report["summary"]["invalidTotal"] == len(_load_fixture()["invalidCases"])
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []
    assert report["budget"] == {
        "providerCallsAuthorized": 0,
        "providerCallsMade": 0,
        "networkCallsMade": 0,
        "formalDatabaseWrites": 0,
    }
    assert report["evidenceLevels"]["L1"]["status"] == "PASS"
    assert report["evidenceLevels"]["L2"]["status"] == "PASS"
    assert report["evidenceLevels"]["L3"]["status"] == "NOT RUN"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    assert report["fixture"]["sha256"] == hashlib.sha256(
        FIXTURE_PATH.read_bytes()
    ).hexdigest()
    assert report["fixture"]["validCaseCount"] == 5
    assert report["boundaries"] == {
        "multiBranchSupported": True,
        "referenceNodeRequired": True,
        "interactiveSupported": False,
        "productPathWired": False,
        "trustedTemplateOrCspModified": False,
        "modelComputesNumbers": False,
    }

    out_path = tmp_path / "report.json"
    assert demo.main(["--out", str(out_path)]) == 0
    captured = capsys.readouterr()
    assert "status=PASS" in captured.out
    assert "providerCalls=0 networkCalls=0 databaseWrites=0" in captured.out
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert written["status"] == "PASS"
    assert written["fixture"] == report["fixture"]


def test_new_modules_have_no_network_database_or_model_imports() -> None:
    allowed_stdlib = {
        "__future__",
        "argparse",
        "collections",
        "collections.abc",
        "hashlib",
        "json",
        "math",
        "pathlib",
        "re",
        "sys",
        "typing",
    }
    module_path = (
        REPO_ROOT / "backend" / "app" / "services" / "circuit_network.py"
    )
    presentation_path = (
        REPO_ROOT
        / "backend"
        / "app"
        / "services"
        / "circuit_network_presentation.py"
    )
    runner_path = (
        REPO_ROOT / "backend" / "evals" / "circuit_multibranch_demo.py"
    )

    def imports_of(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        } | {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }

    module_imports = imports_of(module_path)
    presentation_imports = imports_of(presentation_path)
    runner_imports = imports_of(runner_path)
    assert module_imports <= allowed_stdlib | {"app.services.circuit_static"}
    assert presentation_imports <= allowed_stdlib | {
        "app.services.circuit_network",
        "app.services.explainer_svg_visualization",
    }
    assert runner_imports <= allowed_stdlib | {"app.services"}
    forbidden = {
        "sqlite3",
        "socket",
        "urllib",
        "httpx",
        "requests",
        "app.storage",
        "app.services.model_access",
        "app.services.llm_client",
    }
    combined = module_imports | presentation_imports | runner_imports
    assert not combined & forbidden
