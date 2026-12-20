"""Offline deterministic emitter for the single-loop DC circuit prototype (#1089).

Run from the repository root:

    scripts/backend-python.sh -m evals.circuit_static_demo

The emitter replays the golden fixture through the pure circuit owner, checks
hand-calculated node potentials, signed currents, power and direction readings,
replays every invalid case as an explicit refusal, validates every generated SVG
through ``explainer_svg_visualization.validate_inline_svg`` and keeps zero
Provider, network and formal database writes. The output report is written
under the ignored ``backend/evals/out/circuit-static/`` directory by default.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services import circuit_static

SCHEMA = "circuit-static-demo/v1"
MODULE_DIR = Path(__file__).resolve().parent
REPO_ROOT = MODULE_DIR.parents[1]
FIXTURE_PATH = MODULE_DIR / "fixtures" / "circuit_static" / "golden_cases.json"
DEFAULT_OUT_PATH = MODULE_DIR / "out" / "circuit-static" / "report.json"
NUMERIC_TOLERANCE = 1e-9
DOWN_ARROW_POINT = "482,257"
UP_ARROW_POINT = "482,183"


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_fixture() -> tuple[dict[str, Any], dict[str, Any]]:
    raw = FIXTURE_PATH.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("golden fixture must be a JSON object")
    if payload.get("schema") != "circuit-static-golden/v1":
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
    actual: Mapping[str, Any],
    expected: Mapping[str, Any],
) -> None:
    for key, expected_value in expected.items():
        actual_value = actual.get(key)
        if isinstance(expected_value, (int, float)) and not isinstance(
            expected_value, bool
        ):
            if not _close(actual_value, expected_value):
                failures.append(
                    f"{prefix}.{key}: expected {expected_value!r}, got {actual_value!r}"
                )
        elif actual_value != expected_value:
            failures.append(
                f"{prefix}.{key}: expected {expected_value!r}, got {actual_value!r}"
            )


def _verify_valid_case(case: Mapping[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    case_id = str(case.get("id") or "")
    expected = case["expected"]
    presentation = circuit_static.build_circuit_static(case["payload"])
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
    _compare_block(
        failures, "solution.source", solution["source"], expected["source"]
    )
    _compare_block(
        failures, "solution.resistor", solution["resistor"], expected["resistor"]
    )
    _compare_block(
        failures, "readings", readings, expected["readings"]
    )
    for phrase in expected.get("textMustContain", []):
        if phrase not in text:
            failures.append(f"text fallback missing phrase: {phrase!r}")
    canonical = circuit_static.validate_inline_svg(svg)
    if canonical != svg:
        failures.append("svg is not in canonical validated form")
    expected_arrow_point = (
        DOWN_ARROW_POINT
        if expected["readings"]["arrowDirection"] == "down"
        else UP_ARROW_POINT
    )
    if expected_arrow_point not in svg:
        failures.append(f"svg missing arrow point {expected_arrow_point}")
    other_arrow_point = (
        UP_ARROW_POINT
        if expected_arrow_point == DOWN_ARROW_POINT
        else DOWN_ARROW_POINT
    )
    if other_arrow_point in svg:
        failures.append(f"svg contains opposite arrow point {other_arrow_point}")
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
        circuit_static.build_circuit_static(case["payload"])
        accepted = True
    except circuit_static.CircuitContractError as exc:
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
    valid_results = [
        _verify_valid_case(case) for case in fixture["cases"]
    ]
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
        "issue": 1089,
        "status": status,
        "evidenceLevels": {
            "L1": {
                "label": "确定性载荷校验、求解、静态 SVG 安全校验与文字回退",
                "status": status,
                "validCases": len(valid_results),
                "validPassed": valid_passed,
                "invalidCases": len(invalid_results),
                "invalidRejected": invalid_passed,
            },
            "L2": {
                "label": "合成黄金夹具走真实纯模块与 SVG 白名单入口",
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
                "reason": "本原型只验证确定性电路求解与静态呈现，不测学习效果。",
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
            "singleClosedLoopOnly": True,
            "multiBranchSupported": False,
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
