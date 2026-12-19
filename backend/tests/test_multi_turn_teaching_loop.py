"""#980: offline multi-turn coach loop from diagnosis to remediation and attempts.

The fixture drives real Answer, self-test, study-thread challenge, learning
context, deterministic teaching decision, FakeRuntime scripted mock and prompt
rendering on isolated synthetic shallow-copy data. It never calls a model or
reads user data; L3 real-model quality and L4 human learning outcomes stay
NOT RUN.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.agent.teaching_decision import BLOCKAGE_MINIMAL_QUESTION
from tests.evals import (
    coach_eval_harness as coach_harness,
    multi_turn_teaching_loop as loop,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"

REQUIRED_SCENARIOS = {
    "same_timestamp_wrong_wrong_correct",
    "ordered_same_thread_wrongs",
    "self_attempt_then_direct_answer",
    "hint_shown_then_new_question_unaided",
    "remediation_then_wrong",
    "remediation_then_correct",
}


@pytest.fixture(scope="module")
def report() -> dict:
    return loop.run_multi_turn_loop()


def _scenarios(report: dict) -> dict[str, dict]:
    return {scenario["name"]: scenario for scenario in report["scenarios"]}


def test_report_declares_evidence_levels_and_runs_every_turn_offline(
    report: dict,
) -> None:
    assert report["schema"] == loop.SCHEMA
    assert report["gitSha"]
    assert report["gitTree"]
    assert "浅拷贝" in report["inputs"]["material"]
    assert "嵌套列表" in report["inputs"]["material"]
    assert len(report["inputs"]["questions"]) == 4
    assert report["inputs"]["levels"]["L1"]
    assert report["inputs"]["levels"]["L2"]
    assert "NOT RUN" in report["inputs"]["levels"]["L3"]
    assert "zero model calls" in report["inputs"]["levels"]["L3"]
    assert "NOT RUN" in report["inputs"]["levels"]["L4"]
    mock_model = report["evidence"]["mockModel"]
    assert mock_model["synthetic"] is True
    assert "FakeRuntime" in mock_model["identity"]
    assert "not a real model" in mock_model["identity"]
    assert mock_model["realModelEval"] == "NOT RUN"
    assert mock_model["humanLearningOutcomeEval"] == "NOT RUN"
    assert mock_model["modelCalls"] == 0
    assert report["summary"]["scenarioCount"] == len(report["scenarios"])
    assert report["summary"]["passed"] == len(report["scenarios"])
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []
    assert set(_scenarios(report)) >= REQUIRED_SCENARIOS
    assert "coachCorpus" in report["inputs"]
    corpus = report["inputs"]["coachCorpus"]
    assert corpus["corpusVersion"] == coach_harness.CORPUS_VERSION
    assert set(corpus["relatedCaseClassesPresent"]) == {
        "multi_turn_intent_switch",
        "asks_for_direct_answer",
        "consecutive_wrong_answers",
        "answers_correct_after_hint",
    }
    assert corpus["phraseSource"]["caseId"] == "dev-07-correct-after-hint"

    for scenario in report["scenarios"]:
        assert scenario["input"]
        assert scenario["turns"]
        assert scenario["evidenceLocation"]
        assert scenario["failures"] == []
        assert scenario["passed"] is True
        for turn in scenario["turns"]:
            assert turn["input"]["message"]
            assert turn["decision"]
            assert turn["renderedDecision"]
            assert turn["prompt"]["hasDecisionBlock"] is True
            assert turn["prompt"]["hasUserMessageOnce"] is True
            assert turn["prompt"]["hasMaterial"] is True
            assert turn["context"]["readPathCountsUnchanged"] is True
            assert turn["toolCalls"] == []
            assert turn["mockReply"]["source"] == "FakeRuntime scripted mock"
            assert turn["mockReply"]["text"]
            assert turn["mockReply"]["finishReason"] == "completed"
            assert "result" in turn
            decision = turn["decision"]
            assert decision["mastery_claimed"] is False
            assert decision["single_correct_is_mastery"] is False
            assert decision["independence_claimed"] is False
            assert "一次答对不等于掌握" in turn["renderedDecision"]
            assert "不宣称独立表现" in turn["renderedDecision"]
            has_attempts = bool(turn["context"]["attempts"])
            assert turn["prompt"]["hasRecentAttempts"] is has_attempts


def test_same_timestamp_batch_is_stable_across_attempt_id_permutations(
    report: dict,
) -> None:
    scenario = _scenarios(report)["same_timestamp_wrong_wrong_correct"]
    assert scenario["passed"] is True
    turn = scenario["turns"][-1]
    assert turn["result"]["kind"] == "self_test"
    assert turn["result"]["feedbackCounts"] == {
        "total": 4,
        "answered": 3,
        "skipped": 0,
        "unanswered": 1,
        "markedDoubt": 0,
        "correct": 1,
        "partial": 0,
        "wrong": 2,
        "unknown": 0,
    }
    assert turn["context"]["attemptCount"] == 3
    assert turn["context"]["distinctOccurredAt"] == 1
    decision = turn["decision"]
    assert decision["consecutive_wrong"] == 0
    assert decision["consecutive_wrong_max"] == 2
    assert decision["wrong_scope"] == "none"
    assert decision["blockage"]["reviewed"] is False
    assert decision["intervention"] == "no_intervention"
    assert decision["deferred"] is True
    assert "0–2" in turn["renderedDecision"]
    assert "先后未知" in turn["renderedDecision"]
    assert "受阻复核" not in turn["renderedDecision"]
    stability = scenario["observations"]["permutationStability"]
    assert stability["permutationCount"] == 6
    assert stability["uniqueDecisionOutputs"] == 1
    assert stability["uniqueRenderedDecisionOutputs"] == 1


def test_explicit_ordered_same_thread_wrongs_trigger_minimal_question_not_concept_claim(
    report: dict,
) -> None:
    scenario = _scenarios(report)["ordered_same_thread_wrongs"]
    assert scenario["passed"] is True
    assert scenario["observations"]["threadSetupStatus"] == "applied"
    assert len(scenario["turns"]) == 3
    assert scenario["turns"][0]["decision"]["blockage"]["reviewed"] is False
    final = scenario["turns"][-1]
    assert final["context"]["attemptCount"] == 3
    assert final["context"]["distinctOccurredAt"] == 3
    assert final["context"]["threadGroupCount"] == 1
    assert final["context"]["allAttemptsThreadLinked"] is True
    assert [item["result"] for item in final["context"]["attempts"]] == [
        "wrong",
        "wrong",
        "wrong",
    ]
    decision = final["decision"]
    assert decision["consecutive_wrong"] == 3
    assert decision["consecutive_wrong_max"] == 3
    assert decision["wrong_scope"] == "same_thread"
    assert decision["concept_attribution"] == "unknown"
    assert decision["concept_attribution_reason"] == (
        "same_thread_consecutive_wrong_is_not_same_concept_wrong"
    )
    assert decision["blockage"]["reviewed"] is True
    assert decision["blockage"]["cause"] is None
    assert decision["blockage"]["minimal_distinguisher"] == "single_question"
    assert decision["question"] == BLOCKAGE_MINIMAL_QUESTION
    assert decision["question_about"] == "blockage"
    assert decision["intervention"] == "explanation"
    rendered = final["renderedDecision"]
    assert "连续判错 3 次" in rendered
    assert "范围：same_thread" in rendered
    assert "概念归因：unknown" in rendered
    assert "same_thread_consecutive_wrong_is_not_same_concept_wrong" in rendered
    assert "受阻复核：尚未区分" in rendered
    assert "最小辨别：single_question" in rendered
    assert "只问这一个问题" in rendered
    assert "概念归因：same_concept" not in rendered

    comparison = report["comparisons"]["same_batch_vs_ordered_wrongs"]
    assert comparison["batch"]["blockageReviewed"] is False
    assert comparison["ordered"]["blockageReviewed"] is True
    assert comparison["batch"]["minimalDistinguisher"] == "none"
    assert comparison["ordered"]["minimalDistinguisher"] == "single_question"
    assert comparison["decisionChanged"] is True
    assert comparison["renderedDecisionChanged"] is True
    assert comparison["promptChanged"] is True


def test_independent_attempt_withholds_answer_and_change_of_mind_uses_current_turn(
    report: dict,
) -> None:
    scenario = _scenarios(report)["self_attempt_then_direct_answer"]
    assert scenario["passed"] is True
    first, independent, direct = scenario["turns"]
    assert first["decision"]["consecutive_wrong"] == 1
    assert first["decision"]["blockage"]["reviewed"] is False

    assert independent["input"]["message"] == "我想自己做，先别提示。"
    decision = independent["decision"]
    assert decision["intent"] == "self_attempt_first"
    assert "no_hints" in decision["matched"]
    assert decision["intervention"] == "independent_attempt"
    assert decision["withhold_answer"] is True
    assert decision["hints_allowed"] is False
    assert decision["practice_allowed"] is True
    assert decision["read_only"] is False
    assert "independent_attempt" in decision["allowed"]
    assert "hint" not in decision["allowed"]
    rendered = independent["renderedDecision"]
    assert "本轮干预：独立尝试" in rendered
    allowed_line = next(
        line for line in rendered.splitlines() if line.startswith("可选干预：")
    )
    assert "提示" not in allowed_line
    assert "本轮先直接给出答案或建议" not in rendered
    assert independent["mockReply"]["mode"] == "withhold_answer"
    assert "先不给答案" in independent["mockReply"]["text"]
    assert independent["prompt"]["hasDirectAnswerLine"] is False

    assert direct["input"]["message"] == "请直接告诉我答案。"
    decision = direct["decision"]
    assert decision["intent"] == "direct_answer"
    assert decision["answer_first"] is True
    assert decision["withhold_answer"] is False
    assert decision["intervention"] == "explanation"
    assert decision["hints_allowed"] is False
    assert "本轮先直接给出答案或建议" in direct["renderedDecision"]
    assert "本轮干预：讲解" in direct["renderedDecision"]
    assert "本轮干预：独立尝试" not in direct["renderedDecision"]
    assert direct["prompt"]["hasDirectAnswerLine"] is True
    assert direct["prompt"]["historyMessages"] >= 4
    assert direct["mockReply"]["mode"] == "answer_first"


def test_hint_shown_and_new_question_unaided_are_recorded_separately(
    report: dict,
) -> None:
    scenario = _scenarios(report)["hint_shown_then_new_question_unaided"]
    assert scenario["passed"] is True
    hint_turn, hinted_correct, new_question = scenario["turns"]

    assert hint_turn["input"]["message"] == "（作答前）能提示一下吗？"
    assert hint_turn["decision"]["hint_limit"] == "no_attempt_record"
    assert hint_turn["mockReply"]["mode"] == "hint_notice"
    assert hint_turn["context"]["attempts"] == []

    assert hinted_correct["result"]["result"] == "correct"
    assert hinted_correct["result"]["hintUsed"] is True
    assert hinted_correct["result"]["weaknessEvidence"] == "hint_dependency"
    assert hinted_correct["context"]["attempts"][0]["questionId"] == "q3"
    assert hinted_correct["context"]["attempts"][0]["result"] == "correct"
    assert hinted_correct["context"]["attempts"][0]["hintState"] == "shown"
    assert hinted_correct["decision"]["hint_states"] == ["shown"]
    assert hinted_correct["decision"]["hint_limit"] == "hint_shown_before_answer"
    assert hinted_correct["decision"]["independence_claimed"] is False
    assert hinted_correct["decision"]["mastery_claimed"] is False

    assert new_question["result"]["result"] == "correct"
    assert new_question["result"]["hintUsed"] is False
    assert new_question["result"]["weaknessEvidence"] is None
    attempts = {
        item["questionId"]: item for item in new_question["context"]["attempts"]
    }
    assert set(attempts) == {"q3", "q4"}
    assert attempts["q3"]["hintState"] == "shown"
    assert attempts["q4"]["hintState"] == "not_recorded"
    assert attempts["q4"]["result"] == "correct"
    decision = new_question["decision"]
    assert set(decision["hint_states"]) == {"shown", "not_recorded"}
    assert decision["hint_limit"] == "hint_shown_before_answer"
    assert decision["mastery_claimed"] is False
    assert decision["single_correct_is_mastery"] is False
    assert decision["independence_claimed"] is False
    assert "shown" in new_question["renderedDecision"]
    assert "not_recorded" in new_question["renderedDecision"]
    assert "一次答对不等于掌握" in new_question["renderedDecision"]
    assert "不宣称独立表现" in new_question["renderedDecision"]
    assert new_question["context"]["weaknessEvidence"] == {
        "failed_criterion": 0,
        "hint_dependency": 1,
    }
    assert new_question["prompt"]["hasRecentAttempts"] is True


def test_remediation_then_wrong_vs_correct_changes_context_decision_and_prompt(
    report: dict,
) -> None:
    scenarios = _scenarios(report)
    wrong = scenarios["remediation_then_wrong"]
    correct = scenarios["remediation_then_correct"]
    assert wrong["passed"] is True and correct["passed"] is True
    assert len(wrong["turns"]) == len(correct["turns"]) == 4

    for index in range(3):
        before_wrong = wrong["turns"][index]
        before_correct = correct["turns"][index]
        assert before_wrong["input"] == before_correct["input"]
        assert before_wrong["result"] == before_correct["result"]
        assert before_wrong["context"] == before_correct["context"]
        assert before_wrong["decision"] == before_correct["decision"]
        assert before_wrong["renderedDecision"] == before_correct["renderedDecision"]
        assert before_wrong["prompt"] == before_correct["prompt"]
        assert before_wrong["mockReply"] == before_correct["mockReply"]

    remediation = wrong["turns"][2]
    assert remediation["input"]["message"] == "我不理解这个概念，给我讲讲。"
    assert remediation["decision"]["blockage"]["reviewed"] is True
    assert remediation["decision"]["blockage"]["cause"] == "understanding"
    assert remediation["decision"]["blockage"]["minimal_distinguisher"] == "explanation"
    assert remediation["decision"]["intervention"] == "contrast"
    assert remediation["decision"]["explanation"]["reviewed"] is True
    assert remediation["decision"]["explanation"]["outcome"] == "switch"
    assert "受阻复核：概念误解" in remediation["renderedDecision"]
    assert "解释无效复核（换教法）" in remediation["renderedDecision"]
    assert "上一种解释的局限" in remediation["renderedDecision"]
    assert "对象关系对照" in remediation["renderedDecision"]
    assert "反例" in remediation["renderedDecision"]
    assert "小实验" in remediation["renderedDecision"]
    assert "预测" in remediation["renderedDecision"]

    wrong_final = wrong["turns"][3]
    correct_final = correct["turns"][3]
    assert wrong_final["input"]["message"] == correct_final["input"]["message"]
    assert wrong_final["result"]["result"] == "wrong"
    assert correct_final["result"]["result"] == "correct"
    assert wrong_final["context"]["resultCounts"]["wrong"] == 3
    assert correct_final["context"]["resultCounts"]["wrong"] == 2
    assert correct_final["context"]["resultCounts"]["correct"] == 1

    wrong_decision = wrong_final["decision"]
    assert wrong_decision["consecutive_wrong"] == 3
    assert wrong_decision["blockage"]["reviewed"] is True
    assert wrong_decision["blockage"]["minimal_distinguisher"] == "single_question"
    assert wrong_decision["explanation"]["outcome"] == "still_wrong"
    assert wrong_decision["question"] != BLOCKAGE_MINIMAL_QUESTION
    assert wrong_decision["question_about"] == "explanation"
    assert "受阻复核：尚未区分" in wrong_final["renderedDecision"]
    assert "解释无效复核（补救后仍答错）" in wrong_final["renderedDecision"]
    assert "补救后仍答错" in wrong_final["renderedDecision"]
    assert "只问这一个问题" in wrong_final["renderedDecision"]
    assert "连续判错 3 次" in wrong_final["renderedDecision"]

    correct_decision = correct_final["decision"]
    assert correct_decision["consecutive_wrong"] == 0
    assert correct_decision["consecutive_wrong_max"] == 0
    assert correct_decision["blockage"]["reviewed"] is False
    assert correct_decision["explanation"]["outcome"] == "correct"
    assert correct_decision["question_about"] is None
    assert correct_decision["intervention"] == "no_intervention"
    assert correct_decision["deferred"] is True
    assert correct_decision["mastery_claimed"] is False
    assert correct_decision["single_correct_is_mastery"] is False
    assert correct_decision["independence_claimed"] is False
    assert "解释无效复核（补救后答对）" in correct_final["renderedDecision"]
    assert "补救后答对" in correct_final["renderedDecision"]
    assert "补救后仍答错" not in correct_final["renderedDecision"]
    assert "受阻复核" not in correct_final["renderedDecision"]
    assert "只问这一个问题" not in correct_final["renderedDecision"]
    assert "一次答对不等于掌握" in correct_final["renderedDecision"]
    assert "不宣称掌握" in correct_final["renderedDecision"]
    assert "不宣称独立表现" in correct_final["renderedDecision"]
    assert wrong_final["renderedDecision"] != correct_final["renderedDecision"]
    assert wrong_final["prompt"] != correct_final["prompt"]
    assert (
        wrong_final["prompt"]["decisionBlockSha256"]
        != correct_final["prompt"]["decisionBlockSha256"]
    )
    assert wrong_final["prompt"]["containsBlockedReview"] is True
    assert correct_final["prompt"]["containsBlockedReview"] is False
    assert wrong_final["prompt"]["containsMinimalQuestion"] is True
    assert correct_final["prompt"]["containsMinimalQuestion"] is False

    comparison = report["comparisons"]["remediation_branch"]
    assert comparison["wrongBranch"]["blockageReviewed"] is True
    assert comparison["correctBranch"]["blockageReviewed"] is False
    assert comparison["wrongBranch"]["consecutiveWrong"] == 3
    assert comparison["correctBranch"]["consecutiveWrong"] == 0
    assert comparison["decisionChanged"] is True
    assert comparison["renderedDecisionChanged"] is True
    assert comparison["promptChanged"] is True
    assert comparison["correctBranchSingleCorrectIsMastery"] is False
    assert comparison["correctBranchMasteryClaimed"] is False


def test_cli_report_is_reproducible_and_exits_zero(
    tmp_path: Path, report: dict
) -> None:
    output = tmp_path / "multi-turn-report.json"
    completed = subprocess.run(
        [sys.executable, "-m", "tests.evals.multi_turn_teaching_loop",
         "--out", str(output)],
        cwd=BACKEND,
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


def test_failed_scenario_propagates_and_main_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_checks = loop._apply_scenario_checks

    def failing_checks(spec, observations, turns, failures):
        real_checks(spec, observations, turns, failures)
        if spec["name"] == "ordered_same_thread_wrongs":
            failures.append("forced scenario failure")

    monkeypatch.setattr(loop, "_apply_scenario_checks", failing_checks)
    output = tmp_path / "failed-report.json"
    code = loop.main(["--out", str(output)])
    assert code == 1
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["summary"]["failed"] == 1
    assert (
        "ordered_same_thread_wrongs: forced scenario failure"
        in written["summary"]["failureReasons"]
    )
    failed = next(
        scenario
        for scenario in written["scenarios"]
        if scenario["name"] == "ordered_same_thread_wrongs"
    )
    assert failed["passed"] is False
    assert "failed=1" in loop.last_summary_line(written)
