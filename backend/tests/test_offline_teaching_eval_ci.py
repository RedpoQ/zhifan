"""Regression tests for the zero-cost offline teaching-eval CI entry (#1030)."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRY = REPO_ROOT / "scripts" / "ci" / "offline-teaching-eval.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "offline-teaching-eval.yml"
EVALS_README = REPO_ROOT / "backend" / "evals" / "README.md"
TEST_GATE = REPO_ROOT / "docs" / "TEST_GATE.md"
HIDDEN_DATA = (
    REPO_ROOT / "backend" / "evals" / "teaching_behavior_eval_hidden_holdout.json"
).resolve()


def _load_entry():
    spec = importlib.util.spec_from_file_location("offline_teaching_eval_ci", ENTRY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ci = _load_entry()


def test_report_has_per_case_denominators_failures_and_four_evidence_layers() -> None:
    report = ci.build_report()

    assert report["schema"] == "offline-teaching-eval-ci/v1"
    assert report["issue"] == 1030
    assert report["status"] == "PASS"
    assert report["modelInvocation"] == "NOT RUN"
    assert report["budget"]["providerCallsAuthorized"] == 0
    assert report["budget"]["providerCallsMade"] == 0
    assert report["budget"]["networkCallsMade"] == 0
    assert report["budget"]["formalDatabaseWrites"] == 0
    assert report["failures"] == []

    levels = report["evidenceLevels"]
    assert levels["L1"]["status"] == "PASS"
    assert levels["L2"]["status"] == "PASS"
    assert levels["L3"]["status"] == "NOT RUN"
    assert levels["L4"]["status"] == "NOT RUN"

    sections = report["sections"]
    assert {name: section["status"] for name, section in sections.items()} == {
        "evalSet": "PASS",
        "inputDiff": "PASS",
        "fixedReplyReplay": "PASS",
        "scorerRegression": "PASS",
    }
    assert sections["evalSet"]["denominator"] == 12
    assert sections["evalSet"]["hidden"] == "NOT LOADED (explicit-only)"
    assert sections["inputDiff"]["denominators"]["scenarioTotal"] >= 12
    assert sections["inputDiff"]["denominators"]["toolPermissionFailed"] == 0
    assert len(sections["inputDiff"]["cases"]) == sections["inputDiff"]["denominators"][
        "scenarioTotal"
    ]
    assert all(case["caseId"] for case in sections["inputDiff"]["cases"])
    assert all(case["permissionAssertionPassed"] for case in sections["inputDiff"]["cases"])
    assert sections["fixedReplyReplay"]["denominator"] == 17
    assert sections["fixedReplyReplay"]["modelCalls"] == 0
    assert len(sections["fixedReplyReplay"]["cases"]) == 17
    for case in sections["fixedReplyReplay"]["cases"]:
        assert case["caseId"].startswith("tb-dev-")
        assert case["source"] == "synthetic_calibration"
        assert case["synthetic"] is True
        assert case["notModelOutput"] is True
        assert case["notHumanLearningOutcome"] is True
    assert sections["scorerRegression"]["denominator"] == 52
    assert sections["scorerRegression"]["agreementCount"] == 52
    assert sections["scorerRegression"]["entryCount"] == 17

    markdown = ci.render_markdown(report)
    for phrase in (
        "合成回放与分层边界",
        "L3 真实模型质量：`NOT RUN`",
        "L4 真人学习效果：`NOT RUN`",
        "notModelOutput",
        "notHumanLearningOutcome",
        "固定回复回放（L2 合成，非模型输出）",
        "tb-dev-01",
        "分母",
        "失败报告",
        "无失败",
    ):
        assert phrase in markdown, phrase


def test_failure_report_names_case_id_denominator_and_failure_type(monkeypatch) -> None:
    original = ci.input_diff.build_report()

    def damaged_report():
        report = copy.deepcopy(original)
        row = report["scenarios"][0]
        row["status"] = "ERROR"
        row["permissionAssertionPassed"] = False
        row["permissionWideningError"] = "permission widened in fixture"
        report["status"] = "FAIL"
        report["denominators"]["failed"] = 1
        report["denominators"]["completed"] -= 1
        report["denominators"]["toolPermissionFailed"] = 1
        report["failedReasons"] = [f"{row['id']}: fixture failure"]
        return report

    monkeypatch.setattr(ci.input_diff, "build_report", damaged_report)
    report = ci.build_report()

    assert report["status"] == "FAIL"
    assert report["evidenceLevels"]["L1"]["status"] == "FAIL"
    assert report["evidenceLevels"]["L3"]["status"] == "NOT RUN"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"
    failures = report["failures"]
    assert failures
    by_type = {failure["failureType"]: failure for failure in failures}
    assert "scenario_not_assembled" in by_type
    assert "permission_or_write_authorization_mismatch" in by_type
    for failure in failures:
        assert failure["caseId"]
        assert failure["failureType"]
        assert failure["denominator"] > 0
    markdown = ci.render_markdown(report)
    assert failures[0]["caseId"] in markdown
    assert failures[0]["failureType"] in markdown
    assert "| 分区 | 案例 ID | 失败类型 | 分母 | 详情 |" in markdown


def test_cli_writes_downloadable_json_and_markdown(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "backend-python.sh"),
            "../scripts/ci/offline-teaching-eval.py",
            "--out-dir",
            str(tmp_path / "report"),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert "offline_teaching_eval status=PASS L1=PASS L2=PASS" in result.stdout
    assert "L3=NOT RUN L4=NOT RUN" in result.stdout
    json_path = tmp_path / "report" / "report.json"
    markdown_path = tmp_path / "report" / "report.md"
    assert json_path.is_file()
    assert markdown_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["status"] == "PASS"
    assert payload["modelInvocation"] == "NOT RUN"
    assert "L3 真实模型质量：`NOT RUN`" in markdown_path.read_text(encoding="utf-8")


def test_default_entry_never_opens_hidden_holdout(monkeypatch) -> None:
    original_open = Path.open

    def guarded_open(self, *args, **kwargs):
        if self.resolve() == HIDDEN_DATA:
            raise AssertionError("offline eval entry opened hidden holdout")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    report = ci.build_report()
    assert report["status"] == "PASS"
    assert report["sections"]["evalSet"]["hidden"] == "NOT LOADED (explicit-only)"


def test_ci_workflow_stays_zero_cost_and_uploads_report_artifact() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" in text
    assert "backend/evals/**" in text
    assert "scripts/ci/offline-teaching-eval.py" in text
    assert "upload-artifact@v4" in text
    assert "if: always()" in text
    assert "offline-teaching-eval-report" in text
    assert "backend/evals/out/offline-teaching-eval/" in text
    for forbidden in (
        "MAGPIE_JUDGE_KEY",
        "secrets.",
        "--live",
        "live_judge",
        "OPENAI_API_KEY",
    ):
        assert forbidden not in text, forbidden


def test_docs_index_the_ci_entry_and_gate_note() -> None:
    readme = EVALS_README.read_text(encoding="utf-8")
    for phrase in (
        "Offline teaching-eval CI entry (#1030)",
        "scripts/ci/offline-teaching-eval.py",
        "backend/tests/test_offline_teaching_eval_ci.py",
        "offline-teaching-eval-report",
        "NOT RUN",
        "notModelOutput",
    ):
        assert phrase in readme, phrase
    gate = TEST_GATE.read_text(encoding="utf-8")
    for phrase in (
        "tests/test_offline_teaching_eval_ci.py",
        "offline-teaching-eval.yml",
        "offline-teaching-eval-report",
        "zero-cost",
        "NOT RUN",
    ):
        assert phrase in gate, phrase
