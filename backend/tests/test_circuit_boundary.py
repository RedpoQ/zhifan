"""DC circuit boundary status and safe degradation prototype (#1091)."""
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
    circuit_boundary,
    circuit_network_presentation,
    circuit_static,
    explainer_svg_visualization as svg_viz,
    model_access,
)
from evals import circuit_boundary_demo as demo

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = (
    REPO_ROOT
    / "backend"
    / "evals"
    / "fixtures"
    / "circuit_boundary"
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
READING_PATTERN = demo.READING_PATTERN
READING_LABELS = demo.READING_LABELS


def _load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _v1_payload() -> dict[str, Any]:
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


def _v2_payload() -> dict[str, Any]:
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


def _assert_safe_degraded(result: Mapping[str, Any]) -> None:
    assert result["schema"] == circuit_boundary.RESULT_SCHEMA
    assert result["status"] in {
        circuit_boundary.STATUS_INVALID,
        circuit_boundary.STATUS_UNKNOWN,
    }
    assert result["degraded"] is True
    assert result["reasonCode"] in circuit_boundary.REASON_CODES
    assert isinstance(result["reason"], str) and result["reason"]
    assert result["solution"] is None
    assert result["readings"] is None
    steps = result["steps"]
    assert isinstance(steps, list) and steps
    assert all(isinstance(step, str) and step for step in steps)
    text = result["textAlternative"]
    assert f"状态：{result['status']}" in text
    assert f"原因码：{result['reasonCode']}" in text
    assert "处理步骤：" in text
    for step in steps:
        assert step in text
    assert READING_PATTERN.search(text) is None
    for label in READING_LABELS:
        assert label not in text
    svg = result["svg"]
    assert svg_viz.validate_inline_svg(svg) == svg
    for marker in FORBIDDEN_SVG_MARKERS:
        assert marker not in svg
    assert f"状态：{result['status']}" in svg
    assert f"原因码：{result['reasonCode']}" in svg
    assert READING_PATTERN.search(svg) is None
    for label in READING_LABELS:
        assert label not in svg
    assert 'points="' not in svg
    assert 'stroke="#1d4ed8"' not in svg
    assert result["svgSecurity"] == {
        "validator": "explainer_svg_visualization.validate_inline_svg",
        "passed": True,
        "degraded": True,
    }


def test_golden_valid_cases_preserve_existing_prototype_outputs() -> None:
    fixture = _load_fixture()
    assert fixture["schema"] == "circuit-boundary-golden/v1"
    assert fixture["issue"] == 1091
    assert len(fixture["cases"]) == 2
    for case in fixture["cases"]:
        payload = case["payload"]
        result = circuit_boundary.build_circuit_boundary(payload)
        if payload["schema"] == circuit_static.PAYLOAD_SCHEMA:
            direct = circuit_static.build_circuit_static(payload)
        else:
            direct = circuit_network_presentation.build_circuit_network(payload)
        assert result["status"] == circuit_boundary.STATUS_VALID
        assert result["degraded"] is False
        assert result["reasonCode"] is None
        assert result["detailCode"] is None
        assert result["steps"] == []
        assert result["circuitSchema"] == case["expected"]["circuitSchema"]
        assert result["solution"] == direct["solution"]
        assert result["readings"] == direct["readings"]
        assert result["svg"] == direct["svg"]
        assert result["textAlternative"] == direct["textAlternative"]
        assert result["solution"]["nodePotentialsVolts"] == pytest.approx(
            case["expected"]["nodePotentialsVolts"]
        )
        assert svg_viz.validate_inline_svg(result["svg"]) == result["svg"]
        for marker in FORBIDDEN_SVG_MARKERS:
            assert marker not in result["svg"]
        assert result["svgSecurity"] == {
            "validator": "explainer_svg_visualization.validate_inline_svg",
            "passed": True,
            "degraded": False,
        }


def test_golden_boundary_cases_return_declared_status_reason_and_safe_fallback() -> (
    None
):
    fixture = _load_fixture()
    boundary_cases = fixture["boundaryCases"]
    assert len(boundary_cases) >= 20
    statuses = {case["expectedStatus"] for case in boundary_cases}
    assert statuses == {
        circuit_boundary.STATUS_INVALID,
        circuit_boundary.STATUS_UNKNOWN,
    }
    reasons = {case["expectedReasonCode"] for case in boundary_cases}
    assert reasons <= circuit_boundary.REASON_CODES
    assert {
        "OPEN_CIRCUIT",
        "IDEAL_SHORT",
        "ZERO_RESISTANCE",
        "NEGATIVE_RESISTANCE",
        "RESISTANCE_OUT_OF_RANGE",
        "FLOATING_NODE",
        "DISCONNECTED_NETWORK",
        "CONFLICTING_IDEAL_SOURCES",
        "REDUNDANT_IDEAL_SOURCES",
    } <= reasons
    for case in boundary_cases:
        result = circuit_boundary.build_circuit_boundary(case["payload"])
        assert result["status"] == case["expectedStatus"], case["id"]
        assert result["reasonCode"] == case["expectedReasonCode"], case["id"]
        if "expectedDetailCode" in case:
            assert result["detailCode"] == case["expectedDetailCode"], case["id"]
        _assert_safe_degraded(result)


@pytest.mark.parametrize(
    ("field", "value", "expected_status", "expected_reason", "expected_detail"),
    [
        (
            "resistanceOhms",
            float("nan"),
            "invalid",
            "NON_FINITE_VALUE",
            "INVALID_RESISTANCE",
        ),
        (
            "resistanceOhms",
            float("inf"),
            "invalid",
            "OPEN_CIRCUIT",
            "INVALID_RESISTANCE",
        ),
        (
            "resistanceOhms",
            float("-inf"),
            "invalid",
            "NEGATIVE_RESISTANCE",
            "INVALID_RESISTANCE",
        ),
        (
            "resistanceOhms",
            -0.0,
            "invalid",
            "ZERO_RESISTANCE",
            "INVALID_RESISTANCE",
        ),
        (
            "resistanceOhms",
            True,
            "invalid",
            "CONTRACT_VIOLATION",
            "INVALID_RESISTANCE",
        ),
        (
            "resistanceOhms",
            "4",
            "invalid",
            "CONTRACT_VIOLATION",
            "INVALID_RESISTANCE",
        ),
        (
            "voltageVolts",
            float("nan"),
            "invalid",
            "NON_FINITE_VALUE",
            "INVALID_VOLTAGE",
        ),
        (
            "voltageVolts",
            float("inf"),
            "invalid",
            "NON_FINITE_VALUE",
            "INVALID_VOLTAGE",
        ),
        (
            "voltageVolts",
            -0.0,
            "invalid",
            "ZERO_VOLTAGE",
            "INVALID_VOLTAGE",
        ),
        (
            "voltageVolts",
            True,
            "invalid",
            "CONTRACT_VIOLATION",
            "INVALID_VOLTAGE",
        ),
        (
            "voltageVolts",
            "10",
            "invalid",
            "CONTRACT_VIOLATION",
            "INVALID_VOLTAGE",
        ),
    ],
)
def test_non_finite_and_invalid_numeric_boundaries_are_classified(
    field: str,
    value: Any,
    expected_status: str,
    expected_reason: str,
    expected_detail: str,
) -> None:
    payload = _v2_payload()
    if field == "resistanceOhms":
        payload["resistors"][0][field] = value
    else:
        payload["sources"][0][field] = value
    result = circuit_boundary.build_circuit_boundary(payload)
    assert result["status"] == expected_status
    assert result["reasonCode"] == expected_reason
    assert result["detailCode"] == expected_detail
    _assert_safe_degraded(result)


def test_single_loop_boundary_inputs_are_classified_without_readings() -> None:
    open_payload = _v1_payload()
    open_payload["resistor"]["resistanceOhms"] = None
    open_result = circuit_boundary.build_circuit_boundary(open_payload)
    assert open_result["status"] == circuit_boundary.STATUS_INVALID
    assert open_result["reasonCode"] == circuit_boundary.REASON_OPEN_CIRCUIT
    _assert_safe_degraded(open_result)

    short_payload = _v1_payload()
    short_payload["source"]["negativeNodeId"] = "A"
    short_result = circuit_boundary.build_circuit_boundary(short_payload)
    assert short_result["reasonCode"] == circuit_boundary.REASON_IDEAL_SHORT
    _assert_safe_degraded(short_result)

    zero_payload = _v1_payload()
    zero_payload["resistor"]["resistanceOhms"] = 0
    zero_result = circuit_boundary.build_circuit_boundary(zero_payload)
    assert zero_result["reasonCode"] == circuit_boundary.REASON_ZERO_RESISTANCE
    _assert_safe_degraded(zero_result)


def test_boundary_evaluation_is_deterministic_for_valid_invalid_and_unknown() -> None:
    floating = _v2_payload()
    floating["nodes"].append({"id": "N2"})
    conflicting = _v2_payload()
    conflicting["sources"].append(
        {
            "id": "V2",
            "positiveNodeId": "N1",
            "negativeNodeId": "N0",
            "voltageVolts": 4,
        }
    )
    zero = _v2_payload()
    zero["resistors"][0]["resistanceOhms"] = 0
    for payload in (_v2_payload(), zero, floating, conflicting):
        first = circuit_boundary.build_circuit_boundary(payload)
        second = circuit_boundary.build_circuit_boundary(payload)
        assert first == second


def test_offline_demo_replays_fixture_with_zero_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "offline circuit boundary demo must not open network, database or model"
        )

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(model_access, "require_client", forbidden)
    monkeypatch.setattr(model_access, "resolve", forbidden)
    monkeypatch.setattr(model_access, "client_if_available", forbidden)

    report = demo.run_demo()
    fixture = _load_fixture()
    assert report["schema"] == demo.SCHEMA
    assert report["issue"] == 1091
    assert report["status"] == "PASS"
    assert report["summary"]["validPassed"] == 2
    assert report["summary"]["validTotal"] == 2
    assert report["summary"]["invalidTotal"] == sum(
        1
        for case in fixture["boundaryCases"]
        if case["expectedStatus"] == "invalid"
    )
    assert report["summary"]["unknownTotal"] == sum(
        1
        for case in fixture["boundaryCases"]
        if case["expectedStatus"] == "unknown"
    )
    assert report["summary"]["invalidPassed"] == report["summary"]["invalidTotal"]
    assert report["summary"]["unknownPassed"] == report["summary"]["unknownTotal"]
    assert (
        report["summary"]["boundaryPassed"]
        == report["summary"]["boundaryTotal"]
        == len(fixture["boundaryCases"])
    )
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
    assert report["fixture"]["validCaseCount"] == 2
    assert report["fixture"]["boundaryCaseCount"] == len(
        fixture["boundaryCases"]
    )
    assert report["boundaries"] == {
        "boundaryStatusesSupported": True,
        "safeDegradationSupported": True,
        "invalidReadingsSuppressed": True,
        "openCircuitSupported": True,
        "idealShortSupported": True,
        "zeroAndNegativeAndOutOfRangeSupported": True,
        "floatingAndDisconnectedSupported": True,
        "conflictingIdealSourcesSupported": True,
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
        "dataclasses",
        "hashlib",
        "json",
        "math",
        "pathlib",
        "re",
        "sys",
        "typing",
    }
    module_path = (
        REPO_ROOT / "backend" / "app" / "services" / "circuit_boundary.py"
    )
    runner_path = (
        REPO_ROOT / "backend" / "evals" / "circuit_boundary_demo.py"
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
    runner_imports = imports_of(runner_path)
    assert module_imports <= allowed_stdlib | {
        "app.services",
        "app.services.circuit_static",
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
    assert not (module_imports | runner_imports) & forbidden
