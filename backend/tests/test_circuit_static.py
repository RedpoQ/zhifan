"""Single-loop DC circuit static prototype contract, solver, SVG and demo (#1089)."""
from __future__ import annotations

import ast
import hashlib
import json
import socket
import sqlite3
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from app.services import (
    circuit_static,
    explainer_svg_visualization as svg_viz,
    model_access,
)
from evals import circuit_static_demo as demo

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = (
    REPO_ROOT
    / "backend"
    / "evals"
    / "fixtures"
    / "circuit_static"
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
        "schema": "circuit-static/v1",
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


@pytest.mark.parametrize("case_id", ["golden_cases"])
def test_golden_cases_cover_hand_calculated_values_and_direction(case_id: str) -> None:
    assert case_id == "golden_cases"
    fixture = _load_fixture()
    assert fixture["schema"] == "circuit-static-golden/v1"
    assert len(fixture["cases"]) == 3
    for case in fixture["cases"]:
        expected = case["expected"]
        presentation = circuit_static.build_circuit_static(case["payload"])
        solution = presentation["solution"]
        readings = presentation["readings"]
        svg = presentation["svg"]
        text = presentation["textAlternative"]

        assert solution["schema"] == circuit_static.SOLUTION_SCHEMA
        assert solution["nodePotentialsVolts"] == pytest.approx(
            expected["nodePotentialsVolts"]
        )
        for key, value in expected["source"].items():
            assert solution["source"][key] == pytest.approx(value)
        for key, value in expected["resistor"].items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                assert solution["resistor"][key] == pytest.approx(value)
            else:
                assert solution["resistor"][key] == value
        for key, value in expected["readings"].items():
            assert readings[key] == value
        assert solution["checks"]["kvlResidualVolts"] == pytest.approx(0.0, abs=1e-12)
        assert solution["checks"]["powerResidualWatts"] == pytest.approx(0.0, abs=1e-12)

        for phrase in expected["textMustContain"]:
            assert phrase in text
        assert svg_viz.validate_inline_svg(svg) == svg
        assert presentation["svgSecurity"] == {
            "validator": "explainer_svg_visualization.validate_inline_svg",
            "passed": True,
        }
        expected_arrow = (
            demo.DOWN_ARROW_POINT
            if expected["readings"]["arrowDirection"] == "down"
            else demo.UP_ARROW_POINT
        )
        other_arrow = (
            demo.UP_ARROW_POINT
            if expected_arrow == demo.DOWN_ARROW_POINT
            else demo.DOWN_ARROW_POINT
        )
        assert expected_arrow in svg
        assert other_arrow not in svg
        for marker in FORBIDDEN_SVG_MARKERS:
            assert marker not in svg
        assert "参考地" in svg
        assert solution["source"]["id"] in svg
        assert solution["resistor"]["id"] in svg


def test_golden_invalid_cases_are_explicitly_rejected_with_closed_set_codes() -> None:
    fixture = _load_fixture()
    assert len(fixture["invalidCases"]) >= 20
    for case in fixture["invalidCases"]:
        with pytest.raises(circuit_static.CircuitContractError) as exc_info:
            circuit_static.build_circuit_static(case["payload"])
        assert exc_info.value.code == case["expectedCode"], case["id"]
        assert str(exc_info.value).startswith(f"{case['expectedCode']}: ")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("voltageVolts", float("nan")),
        ("voltageVolts", float("inf")),
        ("voltageVolts", float("-inf")),
        ("voltageVolts", "12"),
        ("voltageVolts", None),
        ("voltageVolts", -5),
        ("voltageVolts", 1000.0001),
        ("resistanceOhms", float("nan")),
        ("resistanceOhms", float("inf")),
        ("resistanceOhms", True),
        ("resistanceOhms", -4),
        ("resistanceOhms", 1000000.0001),
    ],
)
def test_non_finite_or_wrong_numeric_types_are_rejected(
    field: str, value: Any
) -> None:
    payload = _base_payload()
    if field == "voltageVolts":
        payload["source"][field] = value
        expected_code = "INVALID_VOLTAGE"
    else:
        payload["resistor"][field] = value
        expected_code = "INVALID_RESISTANCE"
    with pytest.raises(circuit_static.CircuitContractError) as exc_info:
        circuit_static.solve_single_loop_circuit(payload)
    assert exc_info.value.code == expected_code


def test_negative_node_potential_and_negative_signed_current() -> None:
    payload = _base_payload()
    payload["referenceNodeId"] = "A"
    payload["resistor"]["fromNodeId"] = "B"
    payload["resistor"]["toNodeId"] = "A"
    solution = circuit_static.solve_single_loop_circuit(payload)
    assert solution["nodePotentialsVolts"] == {"A": 0.0, "B": -12.0}
    assert solution["resistor"]["voltageDropVolts"] == pytest.approx(-12.0)
    assert solution["resistor"]["currentAmps"] == pytest.approx(-3.0)
    assert solution["resistor"]["powerAbsorbedWatts"] == pytest.approx(36.0)
    assert solution["resistor"]["actualCurrentFromNodeId"] == "A"
    assert solution["resistor"]["actualCurrentToNodeId"] == "B"
    assert solution["source"]["currentOutOfPositiveTerminalAmps"] == pytest.approx(3.0)
    assert solution["source"]["deliveredPowerWatts"] == pytest.approx(36.0)


def test_solver_is_deterministic_for_repeating_decimal_fixture() -> None:
    payload = _base_payload()
    payload["source"]["voltageVolts"] = 10
    payload["resistor"]["resistanceOhms"] = 3
    first = circuit_static.build_circuit_static(payload)
    second = circuit_static.build_circuit_static(payload)
    assert first == second
    assert first["solution"]["resistor"]["currentAmps"] == pytest.approx(10 / 3)
    assert first["solution"]["resistor"]["powerAbsorbedWatts"] == pytest.approx(100 / 3)
    assert first["solution"]["source"]["deliveredPowerWatts"] == pytest.approx(100 / 3)
    assert first["readings"]["resistorCurrent"] == "+3.333333 A"


def test_text_fallback_carries_reference_signs_and_direction() -> None:
    payload = _base_payload()
    text = circuit_static.render_circuit_text(
        circuit_static.solve_single_loop_circuit(payload)
    )
    assert "节点电势：A = 12 V；B = 0 V（参考地）。" in text
    assert "理想电压源 V1：电压 12 V，正极 A，负极 B" in text
    assert (
        "电阻 R1：阻值 4 Ω，电流 +3 A（约定 A → B），压降 +12 V，吸收功率 36 W。"
        in text
    )
    assert "实际电流方向：A → B（向下）。" in text
    assert "KVL 残差 0 V；功率残差 0 W。" in text


def test_offline_demo_replays_golden_and_invalid_cases_with_zero_side_effects(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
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
    assert report["issue"] == 1089
    assert report["status"] == "PASS"
    assert report["summary"]["validPassed"] == 3
    assert report["summary"]["validTotal"] == 3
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
    assert report["fixture"]["validCaseCount"] == 3
    assert report["boundaries"] == {
        "singleClosedLoopOnly": True,
        "multiBranchSupported": False,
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
    module_path = REPO_ROOT / "backend" / "app" / "services" / "circuit_static.py"
    runner_path = REPO_ROOT / "backend" / "evals" / "circuit_static_demo.py"
    module_tree = ast.parse(module_path.read_text(encoding="utf-8"))
    runner_tree = ast.parse(runner_path.read_text(encoding="utf-8"))
    module_imports = {
        node.module
        for node in ast.walk(module_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name
        for node in ast.walk(module_tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    runner_imports = {
        node.module
        for node in ast.walk(runner_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name
        for node in ast.walk(runner_tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert module_imports <= allowed_stdlib | {
        "app.services.explainer_svg_visualization"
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
    assert not (module_imports | runner_imports) & forbidden
