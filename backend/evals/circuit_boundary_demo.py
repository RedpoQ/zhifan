"""Offline deterministic emitter for the DC circuit boundary prototype (#1091).

Run from the repository root:

    scripts/backend-python.sh -m evals.circuit_boundary_demo

The emitter replays the boundary golden fixture through the pure boundary
owner, verifies that valid v1/v2 payloads still produce the exact existing
presentation, verifies every invalid or unknown boundary case returns its
declared status, reason code and safe text/step fallback without any readings,
validates every degraded static status card through
``explainer_svg_visualization.validate_inline_svg`` and keeps zero Provider,
network and formal database writes. The output report is written under the
ignored ``backend/evals/out/circuit-boundary/`` directory by default.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services import (
    circuit_boundary,
    circuit_network_presentation,
    circuit_static,
    explainer_svg_visualization,
)

SCHEMA = "circuit-boundary-demo/v1"
MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parents[1]
FIXTURE_PATH = (
    MODULE_DIR / "fixtures" / "circuit_boundary" / "golden_cases.json"
)
DEFAULT_OUT_PATH = MODULE_DIR / "out" / "circuit-boundary" / "report.json"
NUMERIC_TOLERANCE = 1e-9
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
READING_PATTERN = re.compile(r"\d+(?:\.\d+)?\s*(?:V|A|W|Ω)")
READING_LABELS = (
    "节点电势：",
    "输出电流 ",
    "输出功率 ",
    "吸收功率 ",
    "实际电流方向：",
    "KCL 残差 ",
    "KVL 残差 ",
)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_fixture() -> tuple[dict[str, Any], dict[str, Any]]:
    raw = FIXTURE_PATH.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("golden fixture must be a JSON object")
    if payload.get("schema") != "circuit-boundary-golden/v1":
        raise ValueError("golden fixture schema mismatch")
    cases = payload.get("cases")
    boundary_cases = payload.get("boundaryCases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("golden fixture must contain at least one valid case")
    if not isinstance(boundary_cases, list) or not boundary_cases:
        raise ValueError(
            "golden fixture must contain at least one boundary case"
        )
    invalid_count = sum(
        1
        for case in boundary_cases
        if case.get("expectedStatus") == circuit_boundary.STATUS_INVALID
    )
    unknown_count = sum(
        1
        for case in boundary_cases
        if case.get("expectedStatus") == circuit_boundary.STATUS_UNKNOWN
    )
    meta = {
        "path": FIXTURE_PATH.relative_to(REPO_ROOT).as_posix(),
        "sha256": sha256_bytes(raw),
        "validCaseCount": len(cases),
        "boundaryCaseCount": len(boundary_cases),
        "invalidCaseCount": invalid_count,
        "unknownCaseCount": unknown_count,
    }
    return payload, meta


def _close(actual: Any, expected: Any) -> bool:
    if isinstance(actual, bool) or not isinstance(actual, (int, float)):
        return False
    if isinstance(expected, bool) or not isinstance(expected, (int, float)):
        return False
    return abs(float(actual) - float(expected)) <= NUMERIC_TOLERANCE


def _compare_potentials(
    failures: list[str],
    actual: Mapping[str, Any],
    expected: Mapping[str, Any],
) -> None:
    for node_id, value in expected.items():
        if node_id not in actual or not _close(actual[node_id], value):
            failures.append(
                f"nodePotentialsVolts.{node_id}: expected {value!r}, "
                f"got {actual.get(node_id)!r}"
            )


def _direct_presentation(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if payload.get("schema") == circuit_static.PAYLOAD_SCHEMA:
        return circuit_static.build_circuit_static(payload)
    return circuit_network_presentation.build_circuit_network(payload)


def _verify_valid_case(case: Mapping[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    case_id = str(case.get("id") or "")
    payload = case["payload"]
    expected = case["expected"]
    result = circuit_boundary.build_circuit_boundary(payload)
    direct = _direct_presentation(payload)
    if result["schema"] != circuit_boundary.RESULT_SCHEMA:
        failures.append("result schema mismatch")
    if result["status"] != circuit_boundary.STATUS_VALID:
        failures.append(f"expected status valid, got {result['status']!r}")
    if result["degraded"] is not False:
        failures.append("valid result marked degraded")
    if result["reasonCode"] is not None or result["detailCode"] is not None:
        failures.append("valid result carries a boundary reason")
    if result["steps"] != []:
        failures.append("valid result carries degradation steps")
    if result["circuitSchema"] != expected["circuitSchema"]:
        failures.append(
            f"expected circuitSchema {expected['circuitSchema']!r}, "
            f"got {result['circuitSchema']!r}"
        )
    if result["solution"] != direct["solution"]:
        failures.append("valid solution differs from existing prototype")
    if result["readings"] != direct["readings"]:
        failures.append("valid readings differ from existing prototype")
    if result["svg"] != direct["svg"]:
        failures.append("valid svg differs from existing prototype")
    if result["textAlternative"] != direct["textAlternative"]:
        failures.append("valid text fallback differs from existing prototype")
    _compare_potentials(
        failures,
        result["solution"]["nodePotentialsVolts"],
        expected["nodePotentialsVolts"],
    )
    svg = result["svg"]
    if explainer_svg_visualization.validate_inline_svg(svg) != svg:
        failures.append("valid svg is not in canonical validated form")
    for marker in FORBIDDEN_SVG_MARKERS:
        if marker in svg:
            failures.append(f"valid svg contains forbidden marker {marker!r}")
    if result["svgSecurity"] != {
        "validator": "explainer_svg_visualization.validate_inline_svg",
        "passed": True,
        "degraded": False,
    }:
        failures.append("valid svgSecurity mismatch")
    return {
        "id": case_id,
        "passed": not failures,
        "failures": failures,
        "status": result["status"],
        "circuitSchema": result["circuitSchema"],
        "svgSha256": sha256_text(svg),
        "svgCharCount": len(svg),
    }


def _verify_boundary_case(case: Mapping[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    case_id = str(case.get("id") or "")
    expected_status = str(case.get("expectedStatus") or "")
    expected_reason = str(case.get("expectedReasonCode") or "")
    expected_detail = case.get("expectedDetailCode")
    result = circuit_boundary.build_circuit_boundary(case["payload"])
    status = result["status"]
    reason_code = result["reasonCode"]
    detail_code = result["detailCode"]
    text = result["textAlternative"]
    svg = result["svg"]
    steps = result["steps"]
    if result["schema"] != circuit_boundary.RESULT_SCHEMA:
        failures.append("result schema mismatch")
    if status != expected_status:
        failures.append(
            f"expected status {expected_status!r}, got {status!r}"
        )
    if reason_code != expected_reason:
        failures.append(
            f"expected reasonCode {expected_reason!r}, got {reason_code!r}"
        )
    if expected_detail is not None and detail_code != expected_detail:
        failures.append(
            f"expected detailCode {expected_detail!r}, got {detail_code!r}"
        )
    if result["degraded"] is not True:
        failures.append("boundary result not marked degraded")
    if result["solution"] is not None:
        failures.append("boundary result fabricated a solution")
    if result["readings"] is not None:
        failures.append("boundary result fabricated readings")
    if not isinstance(steps, list) or not steps:
        failures.append("boundary result has no fallback steps")
    elif not all(isinstance(step, str) and step for step in steps):
        failures.append("boundary steps must be non-empty strings")
    expected_status_line = f"状态：{status}"
    expected_reason_line = f"原因码：{reason_code}"
    if expected_status_line not in text:
        failures.append("text fallback missing status line")
    if expected_reason_line not in text:
        failures.append("text fallback missing reason code line")
    if "处理步骤：" not in text:
        failures.append("text fallback missing steps heading")
    for step in steps if isinstance(steps, list) else []:
        if step not in text:
            failures.append(f"text fallback missing step: {step!r}")
    if READING_PATTERN.search(text):
        failures.append("text fallback contains a numeric circuit reading")
    for label in READING_LABELS:
        if label in text:
            failures.append(f"text fallback contains reading label {label!r}")
    if explainer_svg_visualization.validate_inline_svg(svg) != svg:
        failures.append("degraded svg is not in canonical validated form")
    for marker in FORBIDDEN_SVG_MARKERS:
        if marker in svg:
            failures.append(f"degraded svg contains forbidden marker {marker!r}")
    if expected_status_line not in svg:
        failures.append("degraded svg missing status line")
    if expected_reason_line not in svg:
        failures.append("degraded svg missing reason code line")
    if READING_PATTERN.search(svg):
        failures.append("degraded svg contains a numeric circuit reading")
    for label in READING_LABELS:
        if label in svg:
            failures.append(f"degraded svg contains reading label {label!r}")
    if result["svgSecurity"] != {
        "validator": "explainer_svg_visualization.validate_inline_svg",
        "passed": True,
        "degraded": True,
    }:
        failures.append("degraded svgSecurity mismatch")
    return {
        "id": case_id,
        "passed": not failures,
        "failures": failures,
        "expectedStatus": expected_status,
        "observedStatus": status,
        "expectedReasonCode": expected_reason,
        "observedReasonCode": reason_code,
        "expectedDetailCode": expected_detail,
        "observedDetailCode": detail_code,
        "degraded": result["degraded"],
        "solutionPresent": result["solution"] is not None,
        "readingsPresent": result["readings"] is not None,
        "stepCount": len(steps) if isinstance(steps, list) else 0,
        "textAlternative": text,
        "svgSha256": sha256_text(svg),
        "svgCharCount": len(svg),
    }


def run_demo() -> dict[str, Any]:
    fixture, fixture_meta = load_fixture()
    valid_results = [_verify_valid_case(case) for case in fixture["cases"]]
    boundary_results = [
        _verify_boundary_case(case) for case in fixture["boundaryCases"]
    ]
    failures: list[str] = []
    for result in valid_results:
        failures.extend(f"{result['id']}: {item}" for item in result["failures"])
    for result in boundary_results:
        failures.extend(f"{result['id']}: {item}" for item in result["failures"])
    valid_passed = sum(1 for item in valid_results if item["passed"])
    invalid_results = [
        item
        for item in boundary_results
        if item["expectedStatus"] == circuit_boundary.STATUS_INVALID
    ]
    unknown_results = [
        item
        for item in boundary_results
        if item["expectedStatus"] == circuit_boundary.STATUS_UNKNOWN
    ]
    invalid_passed = sum(1 for item in invalid_results if item["passed"])
    unknown_passed = sum(1 for item in unknown_results if item["passed"])
    boundary_passed = sum(1 for item in boundary_results if item["passed"])
    status = "PASS" if not failures else "FAIL"
    return {
        "schema": SCHEMA,
        "issue": 1091,
        "status": status,
        "evidenceLevels": {
            "L1": {
                "label": (
                    "边界状态、原因码、安全降级文字/步骤与静态状态卡安全校验"
                ),
                "status": status,
                "validCases": len(valid_results),
                "validPassed": valid_passed,
                "invalidCases": len(invalid_results),
                "invalidPassed": invalid_passed,
                "unknownCases": len(unknown_results),
                "unknownPassed": unknown_passed,
            },
            "L2": {
                "label": (
                    "开路/短路/零阻/负值/越界/悬空/断开/冲突理想源合成夹具"
                    "走真实纯模块与 SVG 白名单入口"
                ),
                "status": status,
                "cases": len(valid_results) + len(boundary_results),
            },
            "L3": {
                "label": "真实模型质量",
                "status": "NOT RUN",
                "reason": "零模型预算；本离线原型不调用 Provider。",
            },
            "L4": {
                "label": "真人学习效果",
                "status": "NOT RUN",
                "reason": "本原型只验证确定性边界状态与安全降级，不测学习效果。",
            },
        },
        "budget": {
            "providerCallsAuthorized": 0,
            "providerCallsMade": 0,
            "networkCallsMade": 0,
            "formalDatabaseWrites": 0,
        },
        "fixture": fixture_meta,
        "cases": valid_results,
        "boundaryCases": boundary_results,
        "summary": {
            "validPassed": valid_passed,
            "validTotal": len(valid_results),
            "invalidPassed": invalid_passed,
            "invalidTotal": len(invalid_results),
            "unknownPassed": unknown_passed,
            "unknownTotal": len(unknown_results),
            "boundaryPassed": boundary_passed,
            "boundaryTotal": len(boundary_results),
            "failed": len(failures),
            "failureReasons": failures,
        },
        "boundaries": {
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
        },
    }


def summary_line(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    budget = report["budget"]
    return (
        f"status={report['status']} "
        f"valid={summary['validPassed']}/{summary['validTotal']} "
        f"invalid={summary['invalidPassed']}/{summary['invalidTotal']} "
        f"unknown={summary['unknownPassed']}/{summary['unknownTotal']} "
        f"boundary={summary['boundaryPassed']}/{summary['boundaryTotal']} "
        f"providerCalls={budget['providerCallsMade']} "
        f"networkCalls={budget['networkCallsMade']} "
        f"databaseWrites={budget['formalDatabaseWrites']}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT_PATH),
        help="write the structured JSON report to this path",
    )
    args = parser.parse_args(argv)
    report = run_demo()
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(summary_line(report))
    print(f"report={output.resolve()}")
    for failure in report["summary"]["failureReasons"]:
        print(f"FAIL {failure}", file=sys.stderr)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
