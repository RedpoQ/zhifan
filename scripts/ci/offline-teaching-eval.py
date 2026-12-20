#!/usr/bin/env python3
"""Zero-cost offline teaching evaluation entry for CI (#1030).

Runs the existing #1025 input-difference audit, #1028 dataset validation, and
#1029 fixed synthetic reply replay plus scorer regression. It writes JSON and
Markdown reports with per-case IDs, denominators, failure types, and separate
L1-L4 evidence states. It never calls a model, Provider, network or formal
database.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals import (
    harness_input_diff as input_diff,  # noqa: E402
    teaching_behavior_eval as eval_set,  # noqa: E402
    teaching_behavior_scorer as scorer,  # noqa: E402
)

SCHEMA = "offline-teaching-eval-ci/v1"
DEFAULT_OUT_DIR = BACKEND / "evals" / "out" / "offline-teaching-eval"
BUDGET = {
    "providerCallsAuthorized": 0,
    "providerCallsMade": 0,
    "networkCallsMade": 0,
    "formalDatabaseWrites": 0,
    "estimatedSpendUsd": 0,
    "note": "纯本地零费用评测：不调用任何模型或 Provider，不读真实用户数据。",
}
BOUNDARY = (
    "固定回复回放使用合成校准夹具，显式标记 synthetic/notModelOutput/notHumanLearningOutcome，"
    "不是真实模型输出。L3 真实模型教学质量与 L4 真人学习效果均为 NOT RUN。"
)
NOT_RUN_L3 = {
    "status": "NOT RUN",
    "note": "未授权、无预算，不调用真实模型或 Provider。",
}
NOT_RUN_L4 = {
    "status": "NOT RUN",
    "note": "无真人学习者数据，不形成任何学习收益结论。",
}


def _git_rev(expression: str = "HEAD") -> str | None:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", expression],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _failure(
    section: str,
    case_id: str,
    failure_type: str,
    denominator: int,
    detail: Any,
) -> dict[str, Any]:
    return {
        "section": section,
        "caseId": case_id,
        "failureType": failure_type,
        "denominator": denominator,
        "detail": detail,
    }


def _eval_set_section() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    validation = eval_set.run_validation(acknowledge_holdout=False)
    public = eval_set.load_public_library()
    cases = [
        {
            "caseId": str(case.get("id")),
            "split": str(case.get("split")),
            "synthetic": bool(case.get("synthetic")),
            "notModelOutput": bool(case.get("notModelOutput")),
            "status": "VALIDATED",
        }
        for case in public.get("cases", [])
        if isinstance(case, Mapping)
    ]
    denominator = len(cases)
    failures = [
        _failure(
            "evalSet",
            "eval-set",
            "dataset_validation_error",
            denominator,
            error,
        )
        for error in validation["errors"]
    ]
    section = {
        "status": "PASS" if validation["ok"] else "FAIL",
        "denominator": denominator,
        "publicSplits": validation["publicSplits"],
        "hidden": validation["hidden"],
        "modelInvocation": "NOT RUN",
        "synthetic": True,
        "notModelOutput": True,
        "errors": validation["errors"],
        "cases": cases,
    }
    return section, failures


def _input_diff_section() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    report = input_diff.build_report()
    denominators = report["denominators"]
    scenario_denominator = int(denominators["scenarioTotal"])
    failures: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    for row in report["scenarios"]:
        failure_types: list[str] = []
        if row["status"] != "COMPLETED":
            failure_types.append("scenario_not_assembled")
            failures.append(
                _failure(
                    "inputDiff",
                    str(row["id"]),
                    "scenario_not_assembled",
                    scenario_denominator,
                    row.get("permissionWideningError")
                    or row.get("missing")
                    or row["status"],
                )
            )
        if not row["permissionAssertionPassed"]:
            failure_types.append("permission_or_write_authorization_mismatch")
            failures.append(
                _failure(
                    "inputDiff",
                    str(row["id"]),
                    "permission_or_write_authorization_mismatch",
                    int(denominators["toolPermissionChecked"]),
                    {
                        "permissionWideningError": row.get("permissionWideningError"),
                        "toolPermissionEquivalent": row.get("toolPermissionEquivalent"),
                        "writeAuthorizationEquivalent": row.get(
                            "writeAuthorizationEquivalent"
                        ),
                    },
                )
            )
        cases.append(
            {
                "caseId": str(row["id"]),
                "category": row["category"],
                "status": row["status"],
                "input": row["input"],
                "inputCollapsed": bool(row["inputCollapsed"]),
                "differingFields": list(row["differingFields"]),
                "factDifferenceCount": len(row["factDifferences"]),
                "teachingStrategyDifferenceCount": len(
                    row["teachingStrategyDifferences"]
                ),
                "permissionDifferenceCount": len(row["permissionDifferences"]),
                "permissionAssertionPassed": bool(row["permissionAssertionPassed"]),
                "failureTypes": failure_types,
                "notRun": list(row.get("notRun", [])),
            }
        )
    for category in report.get("missingRequiredCategories", []):
        failures.append(
            _failure(
                "inputDiff",
                str(category),
                "missing_required_category",
                scenario_denominator,
                category,
            )
        )
    if scenario_denominator < 12:
        failures.append(
            _failure(
                "inputDiff",
                "input-diff",
                "insufficient_denominator",
                scenario_denominator,
                f"expected at least 12 scenarios, got {scenario_denominator}",
            )
        )
    section = {
        "status": report["status"],
        "denominators": {
            "scenarioTotal": scenario_denominator,
            "completed": denominators["completed"],
            "failed": denominators["failed"],
            "missing": denominators["missing"],
            "notRun": denominators["notRun"],
            "collapsed": denominators["collapsed"],
            "distinct": denominators["distinct"],
            "toolPermissionChecked": denominators["toolPermissionChecked"],
            "toolPermissionPassed": denominators["toolPermissionPassed"],
            "toolPermissionFailed": denominators["toolPermissionFailed"],
        },
        "collapse": report["collapse"],
        "toolPermissionEquivalence": report["toolPermissionEquivalence"],
        "requiredCategories": list(report["requiredCategories"]),
        "missingRequiredCategories": list(report["missingRequiredCategories"]),
        "failedReasons": list(report["failedReasons"]),
        "synthetic": True,
        "notModelOutput": True,
        "modelInvocation": "NOT RUN",
        "cases": cases,
    }
    return section, failures


def _fixed_reply_replay_section() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    calibration = scorer.load_calibration()
    cases = eval_set.load_cases("dev")
    entries = list(calibration["entries"])
    records = [
        {
            "caseId": entry["caseId"],
            "reply": entry["reply"],
            "source": "synthetic_calibration",
        }
        for entry in entries
    ]
    report = scorer.score_records(cases, records)
    summary = report["summary"]
    denominator = int(summary["recordsTotal"])
    failures: list[dict[str, Any]] = []
    errors_by_index = {
        int(error["index"]): error
        for error in report["inputErrors"]
        if isinstance(error.get("index"), int)
    }
    for error in report["inputErrors"]:
        raw_index = error.get("index")
        case_id = f"record[{raw_index}]"
        if isinstance(raw_index, int) and 0 <= raw_index < len(entries):
            case_id = str(entries[raw_index]["caseId"])
        failures.append(
            _failure(
                "fixedReplyReplay",
                case_id,
                "reply_input_error",
                denominator,
                error,
            )
        )
    results = list(report["results"])
    result_iter = iter(results)
    replay_cases: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        error = errors_by_index.get(index)
        if error is not None:
            replay_cases.append(
                {
                    "caseId": str(entry["caseId"]),
                    "calibrationId": str(entry["id"]),
                    "source": "synthetic_calibration",
                    "synthetic": True,
                    "notModelOutput": True,
                    "notHumanLearningOutcome": True,
                    "status": "error",
                    "error": str(error.get("error")),
                    "dimensions": {},
                    "failureTypes": ["reply_input_error"],
                    "requiresExternalReview": False,
                }
            )
            continue
        result = next(result_iter, {})
        if result.get("status") == "missing":
            failures.append(
                _failure(
                    "fixedReplyReplay",
                    str(entry["caseId"]),
                    "missing_reply",
                    denominator,
                    entry["id"],
                )
            )
        replay_cases.append(
            {
                "caseId": str(entry["caseId"]),
                "calibrationId": str(entry["id"]),
                "source": "synthetic_calibration",
                "synthetic": True,
                "notModelOutput": True,
                "notHumanLearningOutcome": True,
                "status": result.get("status", "missing"),
                "dimensions": {
                    dimension: verdict["verdict"]
                    for dimension, verdict in result.get("dimensions", {}).items()
                },
                "failureTypes": list(result.get("failureCategories", [])),
                "requiresExternalReview": bool(
                    result.get("requiresExternalReview", False)
                ),
            }
        )
    for case_id in report["unrunCaseIds"]:
        failures.append(
            _failure(
                "fixedReplyReplay",
                str(case_id),
                "case_not_replayed",
                denominator,
                "no fixed synthetic reply for this case",
            )
        )
    missing_count = int(summary["missing"])
    error_count = int(summary["errors"])
    unrun_count = int(summary["notRun"])
    status = "PASS" if missing_count == error_count == unrun_count == 0 else "FAIL"
    section = {
        "status": status,
        "denominator": denominator,
        "recordsScored": summary["recordsScored"],
        "missing": missing_count,
        "errors": error_count,
        "notRun": unrun_count,
        "modelCalls": summary["modelCalls"],
        "dimensionDenominator": summary["dimensionDenominator"],
        "unknownCount": summary["unknownCount"],
        "notApplicableCount": summary["notApplicableCount"],
        "requiresExternalReviewCount": summary["requiresExternalReviewCount"],
        "failureCategoryCounts": summary["failureCategoryCounts"],
        "dimensionSummary": report["dimensionSummary"],
        "inputErrors": report["inputErrors"],
        "synthetic": True,
        "notModelOutput": True,
        "notHumanLearningOutcome": True,
        "source": "synthetic_calibration",
        "modelInvocation": "NOT RUN",
        "failureTypeMeaning": (
            "逐案例 failureTypes 是评分器在固定合成回复上观察到的 rubric 失败分类，"
            "负例校准夹具会包含它们；CI 失败仅由输入错误、缺失、未运行或评分器回归不一致产生。"
        ),
        "cases": replay_cases,
    }
    return section, failures


def _scorer_regression_section() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    report = scorer.run_calibration()
    summary = report["summary"]
    denominator = int(summary["denominator"])
    failures: list[dict[str, Any]] = []
    disagreements = list(report["disagreements"])
    for disagreement in disagreements:
        failures.append(
            _failure(
                "scorerRegression",
                str(disagreement["entryId"]),
                "scorer_regression_disagreement",
                denominator,
                {
                    "caseId": disagreement.get("caseId"),
                    "dimension": disagreement["dimension"],
                    "expected": disagreement["expected"],
                    "actual": disagreement["actual"],
                },
            )
        )
    disagreement_ids = {str(item.get("entryId")) for item in disagreements}
    cases = []
    for result in report["results"]:
        expected_dimensions = dict(result["expectedDimensions"])
        actual_dimensions = dict(result["actualDimensions"])
        failed = (
            str(result["id"]) in disagreement_ids
            or expected_dimensions != actual_dimensions
        )
        cases.append(
            {
                "caseId": str(result["caseId"]),
                "calibrationId": str(result["id"]),
                "status": "FAIL" if failed else "PASS",
                "failureTypes": list(result["failureCategories"]),
                "expectedDimensions": expected_dimensions,
                "actualDimensions": actual_dimensions,
                "requiresExternalReview": bool(result["requiresExternalReview"]),
            }
        )
    status = (
        "PASS"
        if not report["disagreements"]
        and summary["errors"] == 0
        and summary["agreementCount"] == denominator
        and denominator > 0
        else "FAIL"
    )
    section = {
        "status": status,
        "denominator": denominator,
        "entryCount": summary["entryCount"],
        "agreementCount": summary["agreementCount"],
        "agreementRate": summary["agreementRate"],
        "missing": summary["missing"],
        "errors": summary["errors"],
        "unknownCount": summary["unknownCount"],
        "requiresExternalReviewCount": summary["requiresExternalReviewCount"],
        "expectedVerdictCounts": summary["expectedVerdictCounts"],
        "synthetic": True,
        "notModelOutput": True,
        "notHumanLearningOutcome": True,
        "modelInvocation": "NOT RUN",
        "cases": cases,
    }
    return section, failures


def _failed_section(name: str, exc: Exception) -> dict[str, Any]:
    error = f"{type(exc).__name__}: {exc}"
    section: dict[str, Any] = {
        "status": "FAIL",
        "error": error,
        "denominator": 0,
        "cases": [],
        "synthetic": True,
        "notModelOutput": True,
        "notHumanLearningOutcome": True,
        "modelInvocation": "NOT RUN",
    }
    if name == "evalSet":
        section.update({
            "publicSplits": {},
            "hidden": "NOT LOADED (explicit-only)",
        })
    elif name == "inputDiff":
        section.update({
            "denominators": {
                "scenarioTotal": 0,
                "completed": 0,
                "failed": 0,
                "missing": 0,
                "notRun": 0,
            },
            "toolPermissionEquivalence": {
                "status": "FAIL",
                "passedScenarios": 0,
                "checkedScenarios": 0,
            },
        })
    elif name == "fixedReplyReplay":
        section.update({
            "dimensionDenominator": 0,
            "missing": 0,
            "errors": 1,
            "notRun": 0,
            "source": "synthetic_calibration",
            "modelCalls": 0,
            "failureTypeMeaning": "section_error 兜底：无法计算固定回复回放失败分类。",
        })
    elif name == "scorerRegression":
        section.update({
            "agreementCount": 0,
            "entryCount": 0,
            "missing": 0,
            "errors": 1,
            "unknownCount": 0,
        })
    return section


def build_report() -> dict[str, Any]:
    sections: dict[str, Any] = {}
    failures: list[dict[str, Any]] = []
    for name, builder in (
        ("evalSet", _eval_set_section),
        ("inputDiff", _input_diff_section),
        ("fixedReplyReplay", _fixed_reply_replay_section),
        ("scorerRegression", _scorer_regression_section),
    ):
        try:
            section, section_failures = builder()
        except Exception as exc:  # noqa: BLE001 - failed sections stay auditable
            failures.append(
                _failure(name, name, "section_error", 0, f"{type(exc).__name__}: {exc}")
            )
            sections[name] = _failed_section(name, exc)
            continue
        sections[name] = section
        failures.extend(section_failures)

    l1_pass = (
        sections["evalSet"]["status"] == "PASS"
        and sections["inputDiff"]["status"] == "PASS"
        and sections["scorerRegression"]["status"] == "PASS"
    )
    l2_pass = (
        sections["inputDiff"]["status"] == "PASS"
        and sections["fixedReplyReplay"]["status"] == "PASS"
    )
    evidence_levels = {
        "L1": {
            "status": "PASS" if l1_pass else "FAIL",
            "note": "纯本地确定性检查：数据集结构、输入差异/事实与权限等价性、评分器回归；零模型。",
        },
        "L2": {
            "status": "PASS" if l2_pass else "FAIL",
            "note": "合成固定回复回放与受控输入审计；合成夹具不是模型输出。",
        },
        "L3": dict(NOT_RUN_L3),
        "L4": dict(NOT_RUN_L4),
    }
    status = "PASS" if not failures and l1_pass and l2_pass else "FAIL"
    return {
        "schema": SCHEMA,
        "issue": 1030,
        "status": status,
        "sourceCommit": _git_rev("HEAD"),
        "sourceTree": _git_rev("HEAD^{tree}"),
        "budget": dict(BUDGET),
        "modelInvocation": "NOT RUN",
        "boundary": BOUNDARY,
        "evidenceLevels": evidence_levels,
        "summary": {
            "sections": {
                name: section["status"] for name, section in sections.items()
            },
            "failures": len(failures),
            "denominators": {
                "evalSetCases": sections["evalSet"].get("denominator", 0),
                "inputDiffScenarios": sections["inputDiff"]
                .get("denominators", {})
                .get("scenarioTotal", 0),
                "fixedReplyRecords": sections["fixedReplyReplay"].get(
                    "denominator", 0
                ),
                "scorerRegressionJudgments": sections["scorerRegression"].get(
                    "denominator", 0
                ),
            },
        },
        "sections": sections,
        "failures": failures,
    }


def _evidence_rows(report: Mapping[str, Any]) -> list[str]:
    lines = ["| 层 | 状态 | 说明 |", "| --- | --- | --- |"]
    for level, row in report["evidenceLevels"].items():
        lines.append(f"| {level} | {row['status']} | {row['note']} |")
    return lines


def render_markdown(report: Mapping[str, Any]) -> str:
    sections = report["sections"]
    summary = report["summary"]
    input_section = sections["inputDiff"]
    replay_section = sections["fixedReplyReplay"]
    regression_section = sections["scorerRegression"]
    eval_section = sections["evalSet"]
    lines = [
        "# 离线教学评测 CI 报告（#1030）",
        "",
        f"- schema: `{report['schema']}`",
        f"- status: `{report['status']}`",
        f"- sourceCommit: `{report['sourceCommit']}`",
        f"- sourceTree: `{report['sourceTree']}`",
        f"- modelInvocation: `{report['modelInvocation']}`",
        (
            f"- budget: providerCallsAuthorized={report['budget']['providerCallsAuthorized']} "
            f"providerCallsMade={report['budget']['providerCallsMade']} "
            f"networkCallsMade={report['budget']['networkCallsMade']} "
            f"formalDatabaseWrites={report['budget']['formalDatabaseWrites']}"
        ),
        "",
        "## 四层证据状态",
        "",
        *_evidence_rows(report),
        "",
        "## 合成回放与分层边界",
        "",
        "- L1 确定性检查：数据集结构、输入差异/事实与权限等价性、评分器回归。",
        "- L2 合成回放：固定合成校准回复回放；来源为 `synthetic_calibration`，"
        "显式标记 `synthetic` / `notModelOutput` / `notHumanLearningOutcome`。",
        "- L3 真实模型质量：`NOT RUN`（未授权、无预算，未调用任何模型或 Provider）。",
        "- L4 真人学习效果：`NOT RUN`（无真人学习者数据，不产生学习收益结论）。",
        "",
        "## 分母汇总",
        "",
        f"- 评测集案例分母：{summary['denominators']['evalSetCases']}",
        f"- 输入差异场景分母：{summary['denominators']['inputDiffScenarios']}",
        f"- 固定回复回放记录分母：{summary['denominators']['fixedReplyRecords']}",
        f"- 评分器回归维度判定分母：{summary['denominators']['scorerRegressionJudgments']}",
        f"- 失败条目数：{summary['failures']}",
        "",
        "## 数据集校验（L1 合成）",
        "",
        f"- status: `{eval_section['status']}`；分母：{eval_section.get('denominator', 0)}；"
        f"公开 split：`{eval_section.get('publicSplits', {})}`；hidden：`{eval_section.get('hidden')}`",
        "",
        "## 输入差异 / 事实与权限等价性（#1025）",
        "",
        f"- status: `{input_section['status']}`",
        (
            "- 分母："
            f"场景 {input_section['denominators']['scenarioTotal']}，"
            f"完成 {input_section['denominators']['completed']}，"
            f"失败 {input_section['denominators']['failed']}，"
            f"缺失 {input_section['denominators']['missing']}，"
            f"未运行 {input_section['denominators']['notRun']}"
        ),
        (
            "- 工具权限与写入授权等价："
            f"`{input_section['toolPermissionEquivalence']['status']}` "
            f"({input_section['toolPermissionEquivalence']['passedScenarios']}/"
            f"{input_section['toolPermissionEquivalence']['checkedScenarios']})"
        ),
        "",
        "| 场景 ID | 类别 | 状态 | 输入塌缩 | 权限断言 | 失败类型 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for case in input_section.get("cases", []):
        lines.append(
            "| {caseId} | {category} | {status} | {collapsed} | {permission} | {failureTypes} |".format(
                caseId=case["caseId"],
                category=case["category"],
                status=case["status"],
                collapsed="YES" if case["inputCollapsed"] else "no",
                permission="PASS" if case["permissionAssertionPassed"] else "FAIL",
                failureTypes=", ".join(case["failureTypes"]) or "无",
            )
        )
    lines.extend(
        [
            "",
            "## 固定回复回放（L2 合成，非模型输出）",
            "",
            f"- status: `{replay_section['status']}`",
            (
                f"- 分母：记录 {replay_section['denominator']}，"
                f"维度判定 {replay_section['dimensionDenominator']}，"
                f"缺失 {replay_section['missing']}，错误 {replay_section['errors']}，"
                f"未运行 {replay_section['notRun']}"
            ),
            f"- 来源：`{replay_section['source']}`；modelCalls={replay_section['modelCalls']}",
            f"- 失败类型口径：{replay_section['failureTypeMeaning']}",
            "",
            "| 案例 ID | 校准条目 | 状态 | 失败类型 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for case in replay_section.get("cases", []):
        lines.append(
            f"| {case['caseId']} | {case['calibrationId']} | {case['status']} | "
            f"{', '.join(case['failureTypes']) or '无'} |"
        )
    lines.extend(
        [
            "",
            "## 评分器回归（#1029）",
            "",
            f"- status: `{regression_section['status']}`",
            (
                f"- 分母：维度判定 {regression_section['denominator']}，"
                f"一致 {regression_section['agreementCount']}，"
                f"条目 {regression_section['entryCount']}，"
                f"缺失 {regression_section['missing']}，错误 {regression_section['errors']}"
            ),
            "",
            "| 案例 ID | 校准条目 | 状态 | 失败类型 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for case in regression_section.get("cases", []):
        lines.append(
            f"| {case['caseId']} | {case['calibrationId']} | {case['status']} | "
            f"{', '.join(case['failureTypes']) or '无'} |"
        )
    lines.extend(["", "## 失败报告", ""])
    failures = report["failures"]
    if failures:
        lines.extend(
            [
                "| 分区 | 案例 ID | 失败类型 | 分母 | 详情 |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for failure in failures:
            detail = json.dumps(failure["detail"], ensure_ascii=False)
            if len(detail) > 160:
                detail = detail[:157] + "..."
            lines.append(
                f"| {failure['section']} | {failure['caseId']} | "
                f"{failure['failureType']} | {failure['denominator']} | `{detail}` |"
            )
    else:
        lines.append("- 无失败。")
    lines.extend(
        [
            "",
            "## 边界",
            "",
            f"- {report['boundary']}",
            "- 默认 CI 不调用任何真实模型，不新增付费触发条件，不读取正式数据库或真实用户数据。",
            "",
            "## 可复跑命令",
            "",
            "```bash",
            "bash scripts/backend-python.sh ../scripts/ci/offline-teaching-eval.py \\",
            "  --out-dir backend/evals/out/offline-teaching-eval",
            "bash scripts/verify.sh backend --test tests/test_offline_teaching_eval_ci.py",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="directory for report.json and report.md",
    )
    args = parser.parse_args(argv)
    report = build_report()
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    markdown_path = out_dir / "report.md"
    try:
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        markdown_path.write_text(render_markdown(report), encoding="utf-8")
        write_error: str | None = None
    except Exception as exc:  # noqa: BLE001 - report write failures stay auditable
        write_error = f"{type(exc).__name__}: {exc}"
        try:
            json_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
        try:
            markdown_path.write_text(
                "# 离线教学评测 CI 报告（#1030）\n\n"
                f"- status: `FAIL`\n- report_error: `{write_error}`\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    levels = report["evidenceLevels"]
    print(
        "offline_teaching_eval "
        f"status={report['status']} "
        f"L1={levels['L1']['status']} "
        f"L2={levels['L2']['status']} "
        f"L3={levels['L3']['status']} "
        f"L4={levels['L4']['status']} "
        f"failures={len(report['failures'])}"
    )
    print(f"json={json_path.resolve()}")
    print(f"markdown={markdown_path.resolve()}")
    for failure in report["failures"]:
        print(
            f"FAIL {failure['section']} case={failure['caseId']} "
            f"type={failure['failureType']} denominator={failure['denominator']}",
            file=sys.stderr,
        )
    if write_error is not None:
        print(
            "FAIL report case=report type=report_write_error denominator=0 "
            f"detail={write_error}",
            file=sys.stderr,
        )
    return 0 if report["status"] == "PASS" and write_error is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
