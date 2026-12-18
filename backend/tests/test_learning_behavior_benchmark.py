"""Offline learning-behaviour benchmark contract for the shallow-copy unit.

The benchmark is deterministic and isolated: fixed synthetic material, four
judgment questions, a fixed clock, temporary SQLite databases and no model or
network call. This test proves the report covers the required learning states,
is reproducible across runs, and that the CLI returns non-zero on failure.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals import learning_behavior

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "run_learning_behavior_benchmark.py"

REQUIRED_SCENARIOS = {
    "new",
    "three_right",
    "three_wrong_different_questions",
    "three_wrong_same_question",
    "hint_shown_then_correct",
    "hint_unknown",
    "wrong_wrong_right",
    "right_wrong_wrong",
    "delayed_seven_days_wrong",
    "self_reported_understood",
    "self_test_three_wrong",
    "answer_replay",
}


@pytest.fixture(scope="module")
def report() -> dict:
    return learning_behavior.run_benchmark()


def _scenarios(report: dict) -> dict[str, dict]:
    return {scenario["name"]: scenario for scenario in report["scenarios"]}


def test_report_covers_required_states_and_is_passed(report: dict) -> None:
    assert report["schema"] == "learning-behavior-benchmark/v1"
    assert report["gitSha"]
    assert report["gitTree"]
    assert "赋值共用同一列表" in report["inputs"]["material"]
    assert "浅拷贝" in report["inputs"]["material"]
    assert [question["answer"] for question in report["inputs"]["questions"]] == [
        "正确",
        "错误",
        "错误",
        "正确",
    ]
    assert report["inputs"]["clock"] == "2026-01-01T12:00:00+00:00"
    assert report["summary"]["passed"] == len(report["scenarios"])
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []
    assert set(_scenarios(report)) >= REQUIRED_SCENARIOS
    assert report["comparisons"]["practice_vs_self_test"]["practiceScenario"] == (
        "three_wrong_different_questions"
    )
    assert report["comparisons"]["practice_vs_self_test"]["selfTestScenario"] == (
        "self_test_three_wrong"
    )

    for scenario in report["scenarios"]:
        assert scenario["input"]
        assert scenario["observations"]
        assert scenario["evidenceLocation"]
        assert scenario["failures"] == []
        assert scenario["passed"] is True
        observations = scenario["observations"]
        assert observations["readPathCountsUnchanged"] is True
        assert observations["prompt"]["hasDecisionBlock"] is True
        assert observations["prompt"]["hasUserMessageOnce"] is True
        assert observations["prompt"]["hasMaterial"] is True
        decision = observations["decision"]
        assert decision["mastery_claimed"] is False
        assert decision["single_correct_is_mastery"] is False
        assert decision["independence_claimed"] is False

    by_name = _scenarios(report)

    new = by_name["new"]["observations"]
    assert new["attempts"] == []
    assert new["delta"] == {}
    assert new["decision"]["hint_limit"] == "no_attempt_record"
    assert new["decision"]["consecutive_wrong"] == 0

    right = by_name["three_right"]["observations"]
    assert [item["result"] for item in right["attempts"]] == ["correct"] * 3
    assert {item["hintState"] for item in right["attempts"]} == {"not_recorded"}
    assert right["delta"]["answer_attempts"] == 3
    assert right["weaknessEvidence"] == {"failed_criterion": 0, "hint_dependency": 0}
    assert right["delta"].get("fsrs_cards") == 1
    assert right["decision"]["hint_limit"] == (
        "in_app_record_only_not_independence_proof"
    )
    assert right["decision"]["hint_states"] == ["not_recorded"]

    different = by_name["three_wrong_different_questions"]["observations"]
    same = by_name["three_wrong_same_question"]["observations"]
    assert different["decision"]["consecutive_wrong"] == 3
    assert different["decision"]["wrong_scope"] == "mixed"
    assert different["delta"]["weakness_items"] == 3
    assert different["decision"]["blockage"]["reviewed"] is True
    assert same["decision"]["consecutive_wrong"] == 3
    assert same["decision"]["wrong_scope"] == "same_question"
    assert same["delta"]["weakness_items"] == 1
    assert [item["questionId"] for item in same["attempts"]] == ["q1", "q1", "q1"]

    hinted = by_name["hint_shown_then_correct"]["observations"]
    assert [item["result"] for item in hinted["attempts"]] == ["correct"] * 3
    assert {item["hintState"] for item in hinted["attempts"]} == {"shown"}
    assert hinted["decision"]["hint_states"] == ["shown"]
    assert hinted["decision"]["hint_limit"] == "hint_shown_before_answer"
    assert hinted["weaknessEvidence"] == {
        "failed_criterion": 0,
        "hint_dependency": 3,
    }
    assert hinted["delta"]["answer_attempt_idempotency"] == 3

    unknown = by_name["hint_unknown"]["observations"]
    assert {item["hintState"] for item in unknown["attempts"]} == {"unknown"}
    assert unknown["decision"]["hint_states"] == ["unknown"]
    assert unknown["decision"]["hint_limit"] == "hint_state_unknown"
    assert unknown["weaknessEvidence"] == {
        "failed_criterion": 0,
        "hint_dependency": 0,
    }

    recovered = by_name["wrong_wrong_right"]["observations"]
    assert recovered["decision"]["consecutive_wrong"] == 0
    assert recovered["delta"]["weakness_items"] == 2
    slip = by_name["right_wrong_wrong"]["observations"]
    assert slip["decision"]["consecutive_wrong"] == 2
    assert slip["delta"]["weakness_items"] == 2

    delayed = by_name["delayed_seven_days_wrong"]["observations"]
    assert delayed["sevenDayGapDays"] == 7
    assert [item["result"] for item in delayed["attempts"]] == ["correct", "wrong"]
    assert delayed["decision"]["consecutive_wrong"] == 1
    assert delayed["decision"]["wrong_scope"] == "same_question"

    claimed = by_name["self_reported_understood"]["observations"]
    assert claimed["attempts"] == []
    assert claimed["delta"] == {}
    assert claimed["decision"]["mastery_claimed"] is False
    assert claimed["decision"]["independence_claimed"] is False
    assert claimed["prompt"]["hasSystemSelfReportRule"] is True

    exam = by_name["self_test_three_wrong"]["observations"]
    assert exam["selfTest"]["feedbackCounts"] == {
        "total": 4,
        "answered": 3,
        "skipped": 0,
        "unanswered": 1,
        "markedDoubt": 0,
        "correct": 0,
        "partial": 0,
        "wrong": 3,
        "unknown": 0,
    }
    assert exam["selfTest"]["deadlineStableOnReopen"] is True
    assert exam["selfTest"]["replayReplayed"] is True
    assert exam["selfTest"]["replayCountsEqual"] is True
    assert exam["selfTest"]["conflictCode"] == "SELF_TEST_ALREADY_SUBMITTED"
    assert exam["selfTest"]["conflictStatus"] == 409
    assert exam["selfTest"]["replayWrites"] == {}
    assert exam["selfTest"]["conflictWrites"] == {}
    assert exam["delta"]["self_tests"] == 1
    assert exam["delta"]["self_test_items"] == 4
    assert exam["delta"]["answer_attempts"] == 3
    assert exam["delta"]["answer_attempt_idempotency"] == 3
    assert "weakness_items" not in exam["delta"]
    assert "fsrs_cards" not in exam["delta"]
    assert "fsrs_review_history" not in exam["delta"]
    assert "release_review_attempts" not in exam["delta"]
    assert "answer_attempt_reviews" not in exam["delta"]
    assert [item["result"] for item in exam["attempts"]] == ["wrong"] * 3
    assert {item["hintState"] for item in exam["attempts"]} == {"not_recorded"}
    assert exam["weaknessCount"] == 0
    assert exam["decision"]["consecutive_wrong"] == 3
    assert exam["decision"]["wrong_scope"] == "mixed"
    assert exam["decision"]["hint_limit"] == (
        "in_app_record_only_not_independence_proof"
    )
    assert exam["prompt"]["hasRecentAttempts"] is True

    replay = by_name["answer_replay"]["observations"]
    assert replay["replay"]["firstReplayed"] is False
    assert replay["replay"]["secondReplayed"] is True
    assert replay["replay"]["sameAttemptId"] is True
    assert replay["replay"]["countsUnchanged"] is True
    assert replay["delta"]["answer_attempts"] == 1
    assert replay["delta"]["weakness_items"] == 1
    assert replay["delta"]["answer_attempt_idempotency"] == 1


def test_cli_report_is_reproducible_and_exits_zero(
    tmp_path: Path, report: dict
) -> None:
    output = tmp_path / "learning-behavior-report.json"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(output)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"report={output}" in completed.stdout
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["gitSha"] == report["gitSha"]
    assert written["gitTree"] == report["gitTree"]
    assert written["inputs"] == report["inputs"]
    assert written["scenarios"] == report["scenarios"]
    assert written["comparisons"] == report["comparisons"]
    assert written["summary"] == report["summary"]


def test_main_returns_nonzero_when_report_has_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed_report = {
        "schema": "learning-behavior-benchmark/v1",
        "summary": {
            "scenarioCount": 1,
            "passed": 0,
            "failed": 1,
            "failureReasons": ["broken: forced failure"],
        },
        "scenarios": [
            {
                "name": "broken",
                "failures": ["forced failure"],
                "passed": False,
            }
        ],
    }
    monkeypatch.setattr(
        learning_behavior, "run_benchmark", lambda: failed_report
    )
    output = tmp_path / "failed-report.json"
    code = learning_behavior.main(["--out", str(output)])
    assert code == 1
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["summary"]["failed"] == 1
    assert written["scenarios"][0]["failures"] == ["forced failure"]
    assert "failed=1" in learning_behavior.last_summary_line(written)
