import json
from pathlib import Path

import pytest

from app.services.answer_service import _judge_answer
from evals.runner import _read_jsonl, _run_grading
from evals.scorer import summarize

DATASETS = Path(__file__).resolve().parents[1] / "evals" / "datasets"
REQUIRED_FIELDS = {
    "id",
    "question",
    "reference_points",
    "answer",
    "expected",
    "grading_requirement",
    "category",
    "split",
}
CONTRAST_CATEGORIES = {
    "correct_paraphrase",
    "negation",
    "partial",
    "concept_confusion",
    "consequence_only",
    "insufficient_information",
}


def _grading_rows():
    return _read_jsonl(DATASETS / "grading.jsonl")


def test_grade_021_reproduces_original_definition_consequence_discrepancy():
    original_reference = "抽样偏差使样本结论难以代表总体"
    original_answer = "样本代表性通常会因抽样偏差而下降"

    judgment = _judge_answer(original_answer, original_reference)

    assert judgment.result == "wrong"
    row = next(item for item in _grading_rows() if item["id"] == "grade-021")
    assert row["expected"] == "incorrect"
    assert row["category"] == "consequence_only"
    assert row["split"] == "calibration"
    assert "定义" in row["grading_requirement"]
    assert "后果" in row["grading_requirement"]
    assert (
        _judge_answer(row["answer"], "，".join(row["reference_points"])).result
        == "wrong"
    )


def test_grading_dataset_schema_covers_contrast_categories_and_splits():
    rows = _grading_rows()
    manifest = json.loads((DATASETS / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["version"] == "eval-baseline-v2"
    assert manifest["datasets"]["grading"]["sample_count"] == len(rows)
    assert len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert row.keys() >= REQUIRED_FIELDS
        assert row["expected"] in {"correct", "partial", "incorrect", "unknown"}
        assert isinstance(row["grading_requirement"], str)
        assert row["grading_requirement"].strip()
        assert row["split"] in {"calibration", "validation"}
    for category in CONTRAST_CATEGORIES:
        splits = {row["split"] for row in rows if row["category"] == category}
        assert splits == {"calibration", "validation"}, category


def test_offline_grading_has_no_false_accepts_and_only_documented_synonym_gaps():
    rows = _grading_rows()
    results = _run_grading(rows)
    summary = summarize(results)

    assert summary["sample_count"] == 36
    assert summary["verdicts"]["error"]["count"] == 0
    assert summary["verdicts"]["unknown"]["count"] == 7
    assert summary["coverage"] == pytest.approx(29 / 36)
    assert summary["agreement_count"] >= 34
    assert summary["agreement_rate"] == pytest.approx(summary["agreement_count"] / 36)
    false_accepts = [
        result["id"]
        for result in results
        if result["actual"] == "correct" and result["expected"] != "correct"
    ]
    assert false_accepts == []
    mismatches = {
        result["id"]: (result["expected"], result["actual"])
        for result in results
        if result.get("agreement") is False
    }
    assert set(mismatches) <= {"grade-025", "grade-026"}
    assert all(pair == ("correct", "incorrect") for pair in mismatches.values())
    by_id = {row["id"]: row for row in rows}
    assert all(
        by_id[item_id]["category"] == "correct_paraphrase" for item_id in mismatches
    )


def test_grading_results_keep_requirement_category_and_split_for_audit():
    results = {result["id"]: result for result in _run_grading(_grading_rows())}

    assert results["grade-021"]["grading_requirement"].startswith(
        "题目要求给出抽样偏差的定义"
    )
    assert results["grade-021"]["category"] == "consequence_only"
    assert results["grade-021"]["split"] == "calibration"
    assert results["grade-026"]["category"] == "correct_paraphrase"
    assert results["grade-026"]["split"] == "validation"
    assert results["grade-026"]["question"] == "什么是光合作用？"
