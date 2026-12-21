"""Offline deterministic emitter for the multi-branch DC circuit prototype (#1090).

Run from the repository root:

    scripts/backend-python.sh -m evals.circuit_multibranch_demo

The emitter replays the golden fixture through the pure multi-branch circuit
owner, checks hand-calculated node potentials, signed currents, direction
readings, power balance, KCL/KVL residuals and text fallback, replays every
invalid case as an explicit refusal, validates every generated SVG through
``explainer_svg_visualization.validate_inline_svg`` and keeps zero Provider,
network and formal database writes. The output report is written under the
ignored ``backend/evals/out/circuit-multibranch/`` directory by default.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services import (
    circuit_network,
    circuit_network_presentation,
    explainer_svg_visualization,
)

SCHEMA = "circuit-multibranch-demo/v1"
MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parents[1]
FIXTURE_PATH = (
    MODULE_DIR / "fixtures" / "circuit_multibranch" / "golden_cases.json"
)
DEFAULT_OUT_PATH = MODULE_DIR / "out" / "circuit-multibranch" / "report.json"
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


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_fixture() -> tuple[dict[str, Any], dict[str, Any]]:
    raw = FIXTURE_PATH.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("golden fixture must be a JSON object")
    if payload.get("schema") != "circuit-multibranch-golden/v1":
        raise ValueError("golden fixture schema mismatch")
    cases = payload.get("cases")
    invalid_cases = payload.get("invalidCases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("golden fixture must contain at least one valid case")
    if not isinstance(invalid_cases, list) or not invalid_cases:
        raise ValueError("golden fixture must contain at least one invalid case")
    meta = {
        "path": FIXTURE_PATH.relative_to(REPO_ROOT).as_posix(),
        "sha256": sha256_bytes(raw),
        "validCaseCount": len(cases),
        "invalidCaseCount": len(invalid_cases),
    }
    return payload, meta


def _close(actual: Any, expected: Any) -> bool:
    if isinstance(actual, bool) or not isinstance(actual, (int, float)):
        return False
    if isinstance(expected, bool) or not isinstance(expected, (int, float)):
        return False
    return abs(float(actual) - float(expected)) <= NUMERIC_TOLERANCE


def _compare_block(
    failures: list[str],
    prefix: str,
    actual: Any,
    expected: Any,
) -> None:
    if isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            failures.append(
                f"{prefix}: expected object, got {type(actual).__name__}"
            )
            return
        for key, expected_value in expected.items():
            if key not in actual:
                failures.append(f"{prefix}.{key}: missing")
                continue
            _compare_block(
                failures,
                f"{prefix}.{key}",
                actual[key],
                expected_value,
            )
        return
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if not _close(actual, expected):
            failures.append(
                f"{prefix}: expected {expected!r}, got {actual!r}"
            )
        return
    if actual != expected:
        failures.append(f"{prefix}: expected {expected!r}, got {actual!r}")


def _verify_valid_case(case: Mapping[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    case_id = str(case.get("id") or "")
    expected = case["expected"]
    presentation = circuit_network_presentation.build_circuit_network(
        case["payload"]
    )
    solution = presentation["solution"]
    readings = presentation["readings"]
    svg = presentation["svg"]
    text = presentation["textAlternative"]

    _compare_block(
        failures,
        "solution.nodePotentialsVolts",
        solution["nodePotentialsVolts"],
        expected["nodePotentialsVolts"],
    )
    sources_by_id = {
        str(item["id"]): item for item in solution["sources"]
    }
    resistors_by_id = {
        str(item["id"]): item for item in solution["resistors"]
    }
    _compare_block(
        failures, "solution.sources", sources_by_id, expected["sources"]
    )
    _compare_block(
        failures, "solution.resistors", resistors_by_id, expected["resistors"]
    )
    _compare_block(failures, "readings", readings, expected["readings"])
    checks = solution["checks"]
    for key in (
        "kclResidualAmps",
        "kvlResidualVolts",
        "powerResidualWatts",
    ):
        if abs(float(checks[key])) > NUMERIC_TOLERANCE:
            failures.append(f"solution.checks.{key}: expected 0, got {checks[key]!r}")
    delivered_total = sum(
        float(item["deliveredPowerWatts"]) for item in solution["sources"]
    )
    absorbed_total = sum(
        float(item["powerAbsorbedWatts"]) for item in solution["resistors"]
    )
    if abs(delivered_total - absorbed_total) > NUMERIC_TOLERANCE:
        failures.append(
            "power balance mismatch: "
            f"delivered {delivered_total!r}, absorbed {absorbed_total!r}"
        )
    for phrase in expected.get("textMustContain", []):
        if phrase not in text:
            failures.append(f"text fallback missing phrase: {phrase!r}")
    canonical = explainer_svg_visualization.validate_inline_svg(svg)
    if canonical != svg:
        failures.append("svg is not in canonical validated form")
    for marker in FORBIDDEN_SVG_MARKERS:
        if marker in svg:
            failures.append(f"svg contains forbidden marker {marker!r}")
    for node_id, display in readings["nodePotentials"].items():
        if str(node_id) not in svg:
            failures.append(f"svg missing node id {node_id!r}")
        if str(display) not in svg:
            failures.append(f"svg missing node reading {display!r}")
    for source_id in sources_by_id:
        if source_id not in svg:
            failures.append(f"svg missing source id {source_id!r}")
    for resistor_id, reading in readings["resistors"].items():
        if resistor_id not in svg:
            failures.append(f"svg missing resistor id {resistor_id!r}")
        if reading["current"] not in svg:
            failures.append(f"svg missing resistor current for {resistor_id!r}")
        if reading["actualDirection"] not in svg:
            failures.append(
                f"svg missing actual direction for {resistor_id!r}"
            )
    forward_count = sum(
        1 for item in readings["resistors"].values()
        if item["arrowDirection"] == "forward"
    )
    reverse_count = sum(
        1 for item in readings["resistors"].values()
        if item["arrowDirection"] == "reverse"
    )
    zero_count = sum(
        1 for item in readings["resistors"].values()
        if item["arrowDirection"] == "zero"
    )
    if svg.count('points="798,') != forward_count:
        failures.append("svg forward arrow count mismatch")
    if svg.count('points="742,') != reverse_count:
        failures.append("svg reverse arrow count mismatch")
    if svg.count('stroke="#64748b"') != zero_count:
        failures.append("svg zero-current marker count mismatch")
    if "参考地" not in svg:
        failures.append("svg missing reference ground marker")
    if "参考地" not in text:
        failures.append("text fallback missing reference ground marker")
    if presentation["svgSecurity"]["passed"] is not True:
        failures.append("svgSecurity.passed is not true")

    return {
        "id": case_id,
        "passed": not failures,
        "failures": failures,
        "solution": solution,
        "readings": readings,
        "svgSha256": sha256_text(svg),
        "svgCharCount": len(svg),
        "textAlternative": text,
    }


def _verify_invalid_case(case: Mapping[str, Any]) -> dict[str, Any]:
    case_id = str(case.get("id") or "")
    expected_code = str(case.get("expectedCode") or "")
    observed_code: str | None = None
    message = ""
    accepted = False
    try:
        circuit_network_presentation.build_circuit_network(case["payload"])
        accepted = True
    except circuit_network.CircuitContractError as exc:
        observed_code = exc.code
        message = exc.message
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
    passed = (not accepted) and observed_code == expected_code
    failure = None
    if accepted:
        failure = "invalid payload was accepted and produced readings"
    elif observed_code != expected_code:
        failure = (
            f"expected refusal code {expected_code!r}, "
            f"got {observed_code!r} ({message})"
        )
    return {
        "id": case_id,
        "expectedCode": expected_code,
        "observedCode": observed_code,
        "rejected": not accepted,
        "passed": passed,
        "failure": failure,
        "message": message,
    }


def run_demo() -> dict[str, Any]:
    fixture, fixture_meta = load_fixture()
    valid_results = [_verify_valid_case(case) for case in fixture["cases"]]
    invalid_results = [
        _verify_invalid_case(case) for case in fixture["invalidCases"]
    ]
    failures: list[str] = []
    for result in valid_results:
        for failure in result["failures"]:
            failures.append(f"{result['id']}: {failure}")
    for result in invalid_results:
        if result["failure"]:
            failures.append(f"{result['id']}: {result['failure']}")
    valid_passed = sum(1 for item in valid_results if item["passed"])
    invalid_passed = sum(1 for item in invalid_results if item["passed"])
    status = "PASS" if not failures else "FAIL"
    return {
        "schema": SCHEMA,
        "issue": 1090,
        "status": status,
        "evidenceLevels": {
            "L1": {
                "label": (
                    "多支路载荷校验、确定性求解、KCL/KVL、"
                    "静态 SVG 安全校验与文字回退"
                ),
                "status": status,
                "validCases": len(valid_results),
                "validPassed": valid_passed,
                "invalidCases": len(invalid_results),
                "invalidRejected": invalid_passed,
            },
            "L2": {
                "label": (
                    "串并联/分压/多源/桥式合成黄金夹具走真实纯模块"
                    "与 SVG 白名单入口"
                ),
                "status": status,
                "cases": len(valid_results) + len(invalid_results),
            },
            "L3": {
                "label": "真实模型质量",
                "status": "NOT RUN",
                "reason": "零模型预算；本离线原型不调用 Provider。",
            },
            "L4": {
                "label": "真人学习效果",
                "status": "NOT RUN",
                "reason": "本原型只验证确定性多支路电路求解与静态呈现，不测学习效果。",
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
        "invalidCases": invalid_results,
        "summary": {
            "validPassed": valid_passed,
            "validTotal": len(valid_results),
            "invalidRejected": invalid_passed,
            "invalidTotal": len(invalid_results),
            "failed": len(failures),
            "failureReasons": failures,
        },
        "boundaries": {
            "multiBranchSupported": True,
            "referenceNodeRequired": True,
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
        f"invalid={summary['invalidRejected']}/{summary['invalidTotal']} "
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
