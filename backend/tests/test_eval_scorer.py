from evals.scorer import (
    normalize_verdict,
    score_error,
    score_generation_sample,
    score_verdict,
    summarize,
)


def test_product_wrong_maps_to_incorrect_and_unknown_stays_unknown():
    wrong = score_verdict("incorrect", "wrong")
    unknown = score_verdict("unknown", "unknown")

    assert wrong["actual"] == "incorrect"
    assert wrong["agreement"] is True
    assert unknown["actual"] == "unknown"
    assert unknown["actual"] != "incorrect"
    assert unknown["agreement"] is True


def test_invalid_verdict_is_an_error_not_incorrect():
    row = score_verdict("incorrect", "unexpected")

    assert normalize_verdict("unexpected") == "error"
    assert row["actual"] == "error"
    assert row["agreement"] is None


def test_invalid_expected_verdict_is_an_error_bucket():
    row = score_verdict("nonsense", "unknown")

    assert row["actual"] == "error"
    assert row["agreement"] is None


def test_missing_reference_failure_is_an_error_bucket():
    row = score_error("reference_points missing")
    summary = summarize([row])

    assert row["actual"] == "error"
    assert summary["verdicts"]["error"]["count"] == 1
    assert summary["verdicts"]["incorrect"]["count"] == 0
    assert summary["coverage"] == 0.0


def test_summary_keeps_unknown_and_error_out_of_incorrect_and_coverage():
    rows = [
        score_verdict("correct", "correct"),
        score_verdict("partial", "partial"),
        score_verdict("incorrect", "wrong"),
        score_verdict("unknown", "unknown"),
        score_error("bad input"),
    ]
    summary = summarize(rows)

    assert summary["sample_count"] == 5
    assert {key: item["count"] for key, item in summary["verdicts"].items()} == {
        "correct": 1, "partial": 1, "incorrect": 1, "unknown": 1, "error": 1,
    }
    assert summary["verdicts"]["unknown"]["rate"] == 0.2
    assert summary["coverage"] == 0.6
    assert summary["agreement_count"] == 4
    assert summary["agreement_rate"] == 1.0


def test_generation_coverage_is_deterministic_and_case_insensitive():
    row = score_generation_sample(["光合作用", "叶绿素"], "题目讨论光合作用")

    assert row["actual"] == "partial"
    assert row["matched_concepts"] == ["光合作用"]
    assert row["missing_concepts"] == ["叶绿素"]
    assert row["concept_coverage"] == 0.5


def test_invalid_generation_reference_is_error():
    row = score_generation_sample([], "some output")

    assert row["actual"] == "error"
    assert "expected_concepts" in row["error"]


def test_empty_summary_has_zero_counts_and_coverage():
    summary = summarize([])

    assert summary["sample_count"] == 0
    assert all(item == {"count": 0, "rate": 0.0} for item in summary["verdicts"].values())
    assert summary["coverage"] == 0.0
    assert summary["agreement_rate"] is None
