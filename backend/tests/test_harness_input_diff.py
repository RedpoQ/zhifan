"""Offline input difference check between Legacy and Adaptive harness (#1025).

Pure local: no model call, no network, no formal database. The tests pin the
scenario denominator and required teaching categories, the six recorded input
components, explicit collapse detection, tool/write-authorization equivalence,
the auditable JSON/Markdown CLI outputs, and the docs index pointers.
"""

from __future__ import annotations

import json
from pathlib import Path

from evals import harness_input_diff as diff

ROOT = Path(__file__).resolve().parents[2]
DOCS_INDEX = ROOT / "docs" / "README.md"
EVALS_README = ROOT / "backend" / "evals" / "README.md"
PROTOCOL_DOC = ROOT / "docs" / "LEARNING_EVALUATION_PROTOCOL.md"
CONTRACT_DOC = (
    ROOT / "docs" / "architecture" / "ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md"
)
MODULE = ROOT / "backend" / "evals" / "harness_input_diff.py"


def test_report_records_denominators_required_categories_and_all_inputs() -> None:
    report = diff.build_report()
    assert report["schema"] == diff.SCHEMA
    assert report["issue"] == 1025
    assert report["contractIssue"] == 1024
    assert report["status"] == "PASS"
    denominators = report["denominators"]
    assert denominators["scenarioTotal"] >= 12
    assert denominators["completed"] == denominators["scenarioTotal"]
    assert denominators["failed"] == 0
    assert denominators["missing"] == 0
    assert denominators["notRun"] == 0
    assert report["missingRequiredCategories"] == []
    assert set(diff.REQUIRED_CATEGORIES) <= set(report["categories"])
    assert report["budget"]["providerCallsAuthorized"] == 0
    assert report["budget"]["providerCallsMade"] == 0
    assert report["budget"]["networkCallsMade"] == 0
    assert report["budget"]["formalDatabaseWrites"] == 0
    assert report["modelInvocation"] == "NOT RUN"
    assert report["evidenceLevels"]["L3"]["status"] == "NOT RUN"
    assert report["evidenceLevels"]["L4"]["status"] == "NOT RUN"

    for row in report["scenarios"]:
        assert row["status"] == "COMPLETED"
        assert row["missing"] == []
        assert "L3_real_model_behavior" in row["notRun"]
        assert "L4_human_learning_outcome" in row["notRun"]
        for arm_key in ("c1", "c2"):
            arm = row[arm_key]
            for field in (
                "systemPrompt",
                "userPrompt",
                "history",
                "learningFacts",
                "skillDirectory",
                "toolSnapshot",
            ):
                assert field in arm, (row["id"], arm_key, field)
            assert arm["systemPrompt"].strip()
            assert arm["userPrompt"].strip()
            assert isinstance(arm["history"]["messages"], list)
            assert arm["learningFacts"]["envelopes"]
            assert "skillIds" in arm["skillDirectory"]
            assert arm["toolSnapshot"]["allowedTools"]
            assert arm["toolSnapshot"]["decisions"]


def test_collapse_is_explicit_with_field_and_count() -> None:
    report = diff.build_report()
    collapse = report["collapse"]
    assert collapse["field"] == "inputCollapsed"
    assert collapse["count"] == len(collapse["scenarioIds"])
    assert collapse["count"] >= 1
    assert "no_skill_directory_plain_qa" in collapse["scenarioIds"]

    collapsed = next(
        row for row in report["scenarios"] if row["id"] == "no_skill_directory_plain_qa"
    )
    assert collapsed["inputCollapsed"] is True
    assert collapsed["differingFields"] == []
    assert collapsed["identicalFields"] == list(diff.MODEL_INPUT_FIELDS)
    assert collapsed["c1"]["userPrompt"] == collapsed["c2"]["userPrompt"]
    assert collapsed["c1"]["skillDirectory"]["skillIds"] == []
    assert collapsed["c2"]["skillDirectory"]["skillIds"] == []

    non_collapsed = next(row for row in report["scenarios"] if row["id"] == "plain_qa")
    assert non_collapsed["inputCollapsed"] is False
    assert "userPrompt" in non_collapsed["differingFields"]
    assert "skillDirectory" in non_collapsed["differingFields"]
    assert non_collapsed["c1"]["skillDirectory"]["skillIds"] == []
    assert non_collapsed["c2"]["skillDirectory"]["skillIds"]
    assert non_collapsed["c1"]["userPrompt"] != non_collapsed["c2"]["userPrompt"]


def test_differences_are_classified_and_permissions_are_equivalent() -> None:
    report = diff.build_report()
    checked = 0
    for row in report["scenarios"]:
        assert row["factDifferences"] == []
        assert row["permissionDifferences"] == []
        assert row["permissionAssertionPassed"] is True
        assert row["toolPermissionEquivalent"] is True
        assert row["writeAuthorizationEquivalent"] is True
        assert row["permissionWideningError"] is None
        assert row["c1"]["permissions"] == row["c2"]["permissions"]
        assert row["c1"]["writeAuthorization"] == row["c2"]["writeAuthorization"]
        assert (
            row["c1"]["teachingStrategy"]["decision"]
            == row["c2"]["teachingStrategy"]["decision"]
        )
        if not row["inputCollapsed"]:
            assert row["teachingStrategyDifferences"]
        checked += 1
    assert checked == report["denominators"]["scenarioTotal"]
    assertion = report["toolPermissionEquivalence"]
    assert assertion["status"] == "PASS"
    assert assertion["passedScenarios"] == assertion["checkedScenarios"] == checked
    assert assertion["failedScenarioIds"] == []
    assert "require_no_permission_widening" in assertion["assertion"]


def test_missing_scenarios_stay_in_denominator_and_fail_visibly() -> None:
    report = diff.build_report(scenarios=())
    assert report["status"] == "FAIL"
    assert report["denominators"]["scenarioTotal"] == 0
    assert report["denominators"]["completed"] == 0
    assert set(report["missingRequiredCategories"]) == set(diff.REQUIRED_CATEGORIES)
    assert report["failedReasons"]


def test_cli_writes_json_and_markdown_and_records_no_model_calls(
    tmp_path: Path,
) -> None:
    json_out = tmp_path / "report.json"
    markdown_out = tmp_path / "report.md"
    exit_code = diff.main(["--out", str(json_out), "--markdown", str(markdown_out)])
    assert exit_code == 0
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["schema"] == diff.SCHEMA
    assert report["status"] == "PASS"
    assert (
        report["denominators"]["completed"] == report["denominators"]["scenarioTotal"]
    )
    assert report["budget"]["providerCallsMade"] == 0
    assert report["budget"]["formalDatabaseWrites"] == 0
    markdown = markdown_out.read_text(encoding="utf-8")
    for phrase in (
        "# Legacy / Adaptive Harness 离线输入差异报告（#1025）",
        "L3 | NOT RUN",
        "L4 | NOT RUN",
        "输入塌缩",
        "inputCollapsed=True",
        "工具权限与写入授权等价",
    ):
        assert phrase in markdown, phrase


def test_module_reuses_production_owners_and_contract_without_prompt_copy() -> None:
    source = MODULE.read_text(encoding="utf-8")
    for owner_symbol in (
        "prompt_owner.build_prompt",
        "prompt_owner.build_system_prompt",
        "prompt_owner.render_procedure_directory",
        "decide_from_learning_context",
        "render_teaching_decision",
        "route_skill",
        "published_run_skill_ids",
        "tools_for_turn",
        "create_tool_policy_snapshot",
        "require_no_permission_widening",
        "learning_context_facts",
        "history_facts",
        "request_fact",
        "permission_fact",
    ):
        assert owner_symbol in source, owner_symbol
    for forbidden in (
        "PRODUCT_PERSONA =",
        "ADAPTIVE_TEACHING_CONTRACT =",
        "sqlite3",
        "httpx",
        "urllib",
        "requests",
    ):
        assert forbidden not in source, forbidden


def test_docs_index_links_the_offline_diff_entry() -> None:
    docs_index = DOCS_INDEX.read_text(encoding="utf-8")
    assert "harness_input_diff" in docs_index
    assert "backend/evals/README.md" in docs_index

    evals_readme = EVALS_README.read_text(encoding="utf-8")
    assert "evals.harness_input_diff" in evals_readme
    assert "#1025" in evals_readme
    assert "inputCollapsed" in evals_readme
    assert "NOT RUN" in evals_readme

    protocol = PROTOCOL_DOC.read_text(encoding="utf-8")
    assert "evals.harness_input_diff" in protocol

    contract = CONTRACT_DOC.read_text(encoding="utf-8")
    assert "#1025" in contract
    assert "NOT RUN" in contract
