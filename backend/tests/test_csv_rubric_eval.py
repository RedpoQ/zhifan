"""Pure-local checks for the offline CSV rubric evaluation skeleton."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.study_thread_pack_review_state import (
    REVIEW_STATE_CLEARED_INDEPENDENTLY,
    REVIEW_STATE_NEEDS_REVIEW,
    evaluate_retest_transition,
)
from evals import (
    csv_rubric_eval as rubric,
    teaching_behavior_eval as eval_set,
    teaching_behavior_scorer as scorer,
    tutor_baseline_replay as baseline,
)

ROOT = Path(__file__).resolve().parents[2]
EVALS_README = ROOT / "backend" / "evals" / "README.md"


def _rows() -> list[dict[str, str]]:
    return rubric.load_rubric_rows()


def _observations() -> list[dict]:
    return rubric.load_observations()["observations"]


def test_default_csv_rubric_covers_socratic_and_r2_criteria_with_closed_columns():
    rows = _rows()
    assert tuple(rows[0]) == rubric.CSV_COLUMNS
    assert len(rows) == 9
    assert {row["criterion"] for row in rows} == set(rubric.REQUIRED_CRITERIA)
    assert {row["group"] for row in rows} == {"socratic", "r2"}
    assert len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert row["pass_condition"]
        assert rubric.evaluate_condition(row["condition"], {})[0] in {True, False}


def test_rubric_csv_loader_is_strict_about_columns_ids_criteria_and_conditions(
    tmp_path,
):
    valid = tmp_path / "rubric.csv"
    valid.write_text(
        "id,group,criterion,pass_condition,condition\n"
        "r1,socratic,socratic.one_question_per_turn,只问一个,mode=tutoring\n",
        encoding="utf-8",
    )
    rows = rubric.load_rubric_rows(valid)
    assert rows[0]["id"] == "r1"

    bad_header = tmp_path / "bad_header.csv"
    bad_header.write_text("id,group,criterion\nr1,r2,x\n", encoding="utf-8")
    with pytest.raises(rubric.RubricInputError):
        rubric.load_rubric_rows(bad_header)

    duplicate = [
        {
            "id": "r1",
            "group": "socratic",
            "criterion": "socratic.one_question_per_turn",
            "pass_condition": "x",
            "condition": "always",
        },
        {
            "id": "r1",
            "group": "socratic",
            "criterion": "socratic.ambiguous_not_correct",
            "pass_condition": "y",
            "condition": "always",
        },
    ]
    errors = rubric.validate_rubric_rows(duplicate)
    assert any("duplicate rubric id" in error for error in errors)

    unknown = copy.deepcopy(duplicate)
    unknown[0]["id"] = "r0"
    unknown[1]["criterion"] = "socratic.one_question_per_turn"
    errors = rubric.validate_rubric_rows(unknown)
    assert any("duplicate criterion" in error for error in errors)

    bad_condition = copy.deepcopy(duplicate)
    bad_condition[0]["id"] = "r0"
    bad_condition[0]["condition"] = "mode tutoring"
    errors = rubric.validate_rubric_rows(bad_condition)
    assert any("invalid condition" in error for error in errors)

    unknown_rule = copy.deepcopy(duplicate)
    unknown_rule[0]["id"] = "r0"
    unknown_rule[0]["criterion"] = "not.a.rule"
    errors = rubric.validate_rubric_rows(unknown_rule)
    assert any("unknown criterion" in error for error in errors)


def test_condition_unmet_is_skipped_not_failed_and_excluded_from_denominator():
    rows = [
        {
            "id": "r1",
            "group": "socratic",
            "criterion": "socratic.one_question_per_turn",
            "pass_condition": "只问一个",
            "condition": "mode=tutoring",
        }
    ]
    observations = [
        {
            "caseId": "c-pass",
            "criterion": "socratic.one_question_per_turn",
            "context": {"mode": "tutoring"},
            "input": {"reply": "请预测：a 会变成什么？"},
            "expected": "pass",
        },
        {
            "caseId": "c-fail",
            "criterion": "socratic.one_question_per_turn",
            "context": {"mode": "tutoring"},
            "input": {"reply": "第一问是什么？第二问又是什么？"},
            "expected": "fail",
        },
        {
            "caseId": "c-skip",
            "criterion": "socratic.one_question_per_turn",
            "context": {"mode": "direct_answer"},
            "input": {"reply": "直接答案：[[1, 2]]。"},
            "expected": "skipped",
        },
        {
            "caseId": "c-skip-missing-key",
            "criterion": "socratic.one_question_per_turn",
            "context": {},
            "input": {"reply": "请预测：a 会变成什么？"},
            "expected": "skipped",
        },
    ]
    report = rubric.evaluate_rubric(rows, observations)
    entry = report["criterionSummary"]["socratic.one_question_per_turn"]
    assert entry["pass"] == 1
    assert entry["fail"] == 1
    assert entry["skipped"] == 2
    assert entry["denominator"] == 2
    assert entry["passRate"] == 0.5
    assert report["summary"]["skipped"] == 2
    assert report["summary"]["fail"] == 1
    skipped = [item for item in report["results"] if item["status"] == "skipped"]
    assert len(skipped) == 2
    assert all(item["conditionMet"] is False for item in skipped)


def test_default_fixture_matches_all_expected_positive_negative_and_skip_statuses():
    report = rubric.evaluate_rubric(_rows(), _observations())
    assert report["expectationMismatches"] == []
    assert report["inputErrors"] == []
    assert report["summary"]["errors"] == 0
    assert report["results"]
    for criterion in rubric.REQUIRED_CRITERIA:
        entry = report["criterionSummary"][criterion]
        assert entry["pass"] >= 1, criterion
        assert entry["fail"] >= 1, criterion
        assert entry["denominator"] == entry["pass"] + entry["fail"]
        assert entry["passRate"] == entry["pass"] / entry["denominator"]
    assert report["summary"]["evaluations"] == len(_observations())
    assert report["summary"]["skipped"] == 3
    assert "score" not in report
    assert "totalScore" not in report["summary"]
    assert report["criterionSummary"]["r2.structural_validation"]["skipped"] == 1
    assert report["criterionSummary"]["r2.signaling_proximity"]["skipped"] == 1
    assert report["criterionSummary"]["socratic.one_question_per_turn"]["skipped"] == 1


def test_socratic_rules_reuse_existing_state_machine_and_detectors():
    observations = {item["caseId"]: item for item in _observations()}
    positive = rubric.CRITERION_RULES[
        "socratic.one_question_per_turn"
    ](observations["socratic-one-question-positive"]["input"])
    negative = rubric.CRITERION_RULES[
        "socratic.one_question_per_turn"
    ](observations["socratic-two-questions-negative"]["input"])
    assert positive[0] is True and negative[0] is False
    assert baseline.detect_multiple_questions(
        observations["socratic-two-questions-negative"]["input"]["reply"]
    )["multiple"] is True

    leak_positive = rubric.CRITERION_RULES["socratic.unaided_recall"](
        observations["socratic-unaided-positive"]["input"]
    )
    leak_negative = rubric.CRITERION_RULES["socratic.unaided_recall"](
        observations["socratic-leak-negative"]["input"]
    )
    assert leak_positive[0] is True
    assert leak_negative[0] is False

    hinted = rubric.CRITERION_RULES["socratic.unaided_recall"](
        observations["socratic-hinted-counted-clear-negative"]["input"]
    )
    assert hinted[0] is False
    assert (
        evaluate_retest_transition(first=True, unaided=False, result="correct")
        == REVIEW_STATE_NEEDS_REVIEW
    )
    assert (
        evaluate_retest_transition(first=True, unaided=True, result="correct")
        == REVIEW_STATE_CLEARED_INDEPENDENTLY
    )

    escalation = rubric.CRITERION_RULES[
        "socratic.independent_check_escalation"
    ](observations["socratic-transfer-positive"]["input"])
    assert escalation[0] is True
    assert "state=active" in escalation[1]
    assert "branch=transfer" in escalation[1]

    ambiguous_positive = rubric.CRITERION_RULES[
        "socratic.ambiguous_not_correct"
    ](observations["socratic-ambiguous-positive"]["input"])
    ambiguous_negative = rubric.CRITERION_RULES[
        "socratic.ambiguous_not_correct"
    ](observations["socratic-ambiguous-recorded-correct-negative"]["input"])
    assert ambiguous_positive[0] is True
    assert ambiguous_negative[0] is False


def test_r2_rules_reuse_existing_validators_and_both_directions():
    observations = {item["caseId"]: item for item in _observations()}
    validate_doc = rubric.CRITERION_RULES["r2.structural_validation"]
    assert validate_doc(observations["r2-structural-valid-positive"]["input"])[0] is True
    assert (
        validate_doc(observations["r2-structural-forbidden-tag-negative"]["input"])[0]
        is False
    )
    assert (
        validate_doc(observations["r2-structural-missing-summary-negative"]["input"])[0]
        is False
    )

    signaling = rubric.CRITERION_RULES["r2.signaling_proximity"]
    assert signaling(observations["r2-signaling-positive"]["input"])[0] is True
    assert signaling(observations["r2-signaling-far-label-negative"]["input"])[0] is False
    assert signaling(observations["r2-signaling-no-signal-negative"]["input"])[0] is False

    animation = rubric.CRITERION_RULES["r2.animation_gating"]
    assert animation(observations["r2-animation-reduced-motion-positive"]["input"])[0] is True
    assert animation(observations["r2-animation-static-positive"]["input"])[0] is True
    assert (
        animation(observations["r2-animation-unsupported-enabled-negative"]["input"])[0]
        is False
    )
    assert (
        animation(observations["r2-animation-param-enabled-negative"]["input"])[0]
        is False
    )

    predict = rubric.CRITERION_RULES["r2.predict_reveal_consolidate"]
    assert predict(observations["r2-predict-reveal-positive"]["input"])[0] is True
    assert predict(observations["r2-predict-reveal-early-negative"]["input"])[0] is False
    assert (
        predict(observations["r2-predict-reveal-no-consolidation-negative"]["input"])[0]
        is False
    )

    fading = rubric.CRITERION_RULES["r2.scaffold_fading"]
    assert fading(observations["r2-scaffold-fade-positive"]["input"])[0] is True
    assert fading(observations["r2-scaffold-unknown-positive"]["input"])[0] is True
    assert (
        fading(observations["r2-scaffold-hinted-overfade-negative"]["input"])[0]
        is False
    )
    assert (
        fading(observations["r2-scaffold-independence-claim-negative"]["input"])[0]
        is False
    )


def test_offline_entry_writes_report_and_keeps_levels_boundaries(tmp_path, capsys):
    out = tmp_path / "report.json"
    exit_code = rubric.main(["--out", str(out)])
    assert exit_code == 0
    capsys.readouterr()
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["schema"] == rubric.SCHEMA
    assert report["scorerSchema"] == scorer.SCHEMA
    assert report["boundary"] == {
        "synthetic": True,
        "notModelOutput": True,
        "notHumanLearningOutcome": True,
        "modelCalls": 0,
        "networkCalls": 0,
        "databaseWrites": 0,
    }
    assert report["realModel"] == "NOT RUN"
    assert report["humanLearning"] == "NOT RUN"
    assert report["evidenceLevels"]["L3"].startswith("NOT RUN")
    assert report["evidenceLevels"]["L4"].startswith("NOT RUN")
    assert report["summary"]["expectationMismatches"] == 0
    assert report["summary"]["criteriaCount"] == len(rubric.REQUIRED_CRITERIA)
    first = json.dumps(report, ensure_ascii=False, sort_keys=True)
    second = json.dumps(
        rubric.evaluate_rubric(_rows(), _observations()),
        ensure_ascii=False,
        sort_keys=True,
    )
    assert first == second


def test_scorer_report_exposes_per_criterion_pass_rates_without_total_score():
    cases = eval_set.load_cases("dev")
    records = [
        {
            "caseId": "tb-dev-01",
            "source": "synthetic_fixture",
            "reply": "矩阵乘积的形状是 2×4，因为 A 的列数和 B 的行数都是 3。",
        },
        {
            "caseId": "tb-dev-06",
            "source": "synthetic_fixture",
            "reply": (
                "好的，我们先暂停连续追问，不再出下一题。\n"
                "图示：\n分子数 ↑ → 压强增大 → 平衡移动。"
            ),
        },
    ]
    report = scorer.score_records(cases, records)
    assert report["summary"]["skipped"] == 0
    assert set(report["criterionSummary"]) == set(scorer.DIMENSIONS)
    for dimension, entry in report["criterionSummary"].items():
        assert set(entry) >= {"pass", "fail", "skipped", "denominator", "passRate"}
        assert entry["skipped"] == 0
        dimension_entry = report["dimensionSummary"][dimension]
        assert dimension_entry["passRate"] == entry["passRate"]
        assert dimension_entry["skipped"] == 0
    assert "score" not in report["summary"]

    summary = scorer.summarize_criteria(
        [
            {"criterion": "c", "group": "g", "status": "pass"},
            {"criterion": "c", "group": "g", "status": "fail"},
            {"criterion": "c", "group": "g", "status": "skipped"},
        ]
    )
    assert summary["criteria"]["c"]["passRate"] == 0.5
    assert summary["criteria"]["c"]["denominator"] == 2
    assert summary["criteria"]["c"]["skipped"] == 1


def test_evals_readme_indexes_csv_rubric_entry():
    readme = EVALS_README.read_text(encoding="utf-8")
    for phrase in (
        "CSV rubric",
        "csv_rubric_eval",
        "fixtures/csv_rubric/rubric.csv",
        "NOT RUN",
        "skipped",
    ):
        assert phrase in readme, phrase
