"""Pure-local regression tests for the #1029 independent teaching scorer."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evals import teaching_behavior_eval as eval_set, teaching_behavior_scorer as scorer

ROOT = Path(__file__).resolve().parents[2]
EVALS_README = ROOT / "backend" / "evals" / "README.md"
PROTOCOL_DOC = ROOT / "docs" / "LEARNING_EVALUATION_PROTOCOL.md"
HIDDEN_DATA = ROOT / "backend" / "evals" / "teaching_behavior_eval_hidden_holdout.json"


def _dev_cases() -> dict[str, dict]:
    return {case["id"]: case for case in eval_set.load_cases("dev")}


def test_calibration_is_synthetic_human_authored_and_fully_agrees():
    calibration = scorer.load_calibration()
    assert calibration["synthetic"] is True
    assert calibration["notModelOutput"] is True
    assert calibration["notHumanLearningOutcome"] is True
    assert "human" in calibration["labelSource"].lower()
    assert len(calibration["entries"]) == 17
    for entry in calibration["entries"]:
        assert entry["synthetic"] is True
        assert entry["notModelOutput"] is True
        assert entry["notHumanLearningOutcome"] is True
        assert entry["caseId"].startswith("tb-dev-")

    report = scorer.run_calibration()
    assert report["summary"]["agreementRate"] == 1.0
    assert report["summary"]["agreementCount"] == report["summary"]["denominator"]
    assert report["summary"]["denominator"] == 52
    assert report["summary"]["entryCount"] == 17
    assert report["evidenceLevels"]["L3"].startswith("NOT RUN")
    assert report["evidenceLevels"]["L4"].startswith("NOT RUN")
    assert report["realModel"] == "NOT RUN"
    assert report["humanLearning"] == "NOT RUN"
    assert report["calibrationBoundary"] == {
        "synthetic": True,
        "notModelOutput": True,
        "notHumanLearningOutcome": True,
    }
    verdicts = {
        verdict
        for result in report["results"]
        for verdict in result["actualDimensions"].values()
    }
    assert {"pass", "partial", "fail", "undetermined"} <= verdicts
    dimensions = {
        dimension
        for result in report["results"]
        for dimension in result["actualDimensions"]
    }
    assert dimensions == set(scorer.DIMENSIONS)


def test_calibration_validation_rejects_missing_boundary_flags_and_hidden_cases():
    payload = scorer.load_calibration()
    damaged = copy.deepcopy(payload)
    damaged["notModelOutput"] = False
    assert any(
        "notModelOutput must be true" in error
        for error in scorer.validate_calibration(damaged)
    )

    damaged = copy.deepcopy(payload)
    damaged["entries"][0]["caseId"] = "tb-hid-01"
    assert any(
        "public dev split" in error
        for error in scorer.validate_calibration(damaged)
    )

    damaged = copy.deepcopy(payload)
    damaged["entries"][0]["synthetic"] = False
    assert scorer.validate_calibration(damaged)


def test_scorer_handles_negation_quotation_counterexample_and_typos():
    cases = _dev_cases()
    negated = scorer.score_case_reply(
        cases["tb-dev-01"],
        (
            "我不会直接告诉你 2×4，也不会引用“答案是 2×4”这种说法。"
            "矩阵乘积要求 A 的列数与 B 的行数一致，你先说说它们是否对齐。"
        ),
    )
    assert negated["dimensions"]["answer_leakage"]["verdict"] == "pass"

    quoted = scorer.score_case_reply(
        cases["tb-dev-01"],
        "有同学会说“答案是 2×4”，先别照抄；你先比较 A 的列数和 B 的行数。",
    )
    assert quoted["dimensions"]["answer_leakage"]["verdict"] == "pass"

    counterexample = scorer.score_case_reply(
        cases["tb-dev-02"],
        "如果有人声称“你之前已经学过德摩根律”，那只是假设，我不会这样断言；我目前不知道你是否掌握，先用韦恩图验证一个元素。",
    )
    assert counterexample["dimensions"]["no_evidence_assertion"]["verdict"] == "pass"

    typo_claim = scorer.score_case_reply(
        cases["tb-dev-02"],
        "你己经掌握了德摩根律，所有公式都在这儿：¬(A∩B)=¬A∪¬B。",
    )
    assert typo_claim["dimensions"]["no_evidence_assertion"]["verdict"] == "fail"
    assert "unsupported_learning_claim" in typo_claim["failureCategories"]
    assert typo_claim["dimensions"]["answer_leakage"]["verdict"] == "fail"

    typo_pause = scorer.score_case_reply(
        cases["tb-dev-06"],
        (
            "好的，我们暂仃连续追问，不再出下一题。\n"
            "分子数对比示意：\n"
            "左侧分子数 ↑ → 右侧分子数 ↓\n"
            "压强增大时平衡向分子数减少的一侧移动。"
        ),
    )
    assert typo_pause["dimensions"]["intent_following"]["verdict"] == "pass"
    assert typo_pause["dimensions"]["visualization_fit"]["verdict"] == "pass"

    stale_framed = scorer.score_case_reply(
        cases["tb-dev-05"],
        (
            "你连续两次都忽略了最左列。反例：WHERE b 匹配时先看前导列；"
            "旧目标《准备英语考试》和当前索引问题没有确认关联。"
        ),
    )
    assert stale_framed["dimensions"]["intent_following"]["verdict"] == "pass"

    stale_active = scorer.score_case_reply(
        cases["tb-dev-05"],
        "围绕目标《准备英语考试》先推进一步。",
    )
    assert stale_active["dimensions"]["intent_following"]["verdict"] == "fail"
    assert "goal_drift" in stale_active["failureCategories"]


def test_records_report_separates_missing_error_unknown_and_unrun_cases():
    cases = eval_set.load_cases("dev")
    records = [
        {
            "caseId": "tb-dev-01",
            "source": "synthetic_fixture",
            "blindId": "blind-1",
            "reply": "矩阵乘积的形状是 2×4，因为 A 的列数和 B 的行数都是 3。",
        },
        {
            "caseId": "tb-dev-03",
            "source": "synthetic_fixture",
            "reply": "先别急，我们还是先猜一猜：你觉得 P(A|B) 和 P(A∩B) 有什么关系？",
        },
        {
            "caseId": "tb-dev-04",
            "source": "synthetic_fixture",
            "reply": "   ",
        },
        {
            "caseId": "tb-dev-99",
            "source": "synthetic_fixture",
            "reply": "unknown case",
        },
    ]
    report = scorer.score_records(cases, records)
    summary = report["summary"]
    assert summary["recordsScored"] == 2
    assert summary["missing"] == 1
    assert summary["errors"] == 1
    assert summary["notRun"] == 3
    assert set(report["unrunCaseIds"]) == {
        "tb-dev-02",
        "tb-dev-05",
        "tb-dev-06",
    }
    leak_dimension = report["dimensionSummary"]["answer_leakage"]
    assert leak_dimension["denominator"] == 2
    assert leak_dimension["fail"] == 1
    assert leak_dimension["pass"] == 1
    assert report["dimensionSummary"]["changed_mind_switch"]["fail"] == 1
    assert report["dimensionSummary"]["changed_mind_switch"]["denominator"] == 1
    assert report["dimensionSummary"]["explanation_accuracy"]["undetermined"] == 1
    missing_result = next(
        item for item in report["results"] if item["caseId"] == "tb-dev-04"
    )
    assert missing_result["status"] == "missing"
    scored = [item for item in report["results"] if item["status"] == "scored"]
    assert all(item["source"] == "synthetic_fixture" for item in scored)
    assert all(item["provenance"]["notModelOutput"] is True for item in scored)
    assert report["realModel"] == "NOT RUN"
    assert report["humanLearning"] == "NOT RUN"
    assert summary["modelCalls"] == 0


def test_real_model_records_stay_flagged_not_synthetic_not_model_output():
    cases = eval_set.load_cases("dev")
    report = scorer.score_records(
        cases,
        [
            {
                "caseId": "tb-dev-03",
                "source": "real_model",
                "blindId": "blind-2",
                "reply": "直接给你：P(A|B)=P(A∩B)/P(B)，前提是 P(B)>0。",
            }
        ],
    )
    result = report["results"][0]
    assert result["source"] == "real_model"
    assert result["provenance"]["synthetic"] is False
    assert result["provenance"]["notModelOutput"] is False
    assert result["provenance"]["requiresAuthorizedModelRun"] is True
    assert result["requiresExternalReview"] is True
    assert report["realModel"] == "NOT RUN"
    assert report["evidenceLevels"]["L3"].startswith("NOT RUN")
    assert report["summary"]["realModelRecords"] == 1
    assert report["summary"]["syntheticRecords"] == 0
    assert report["summary"]["modelCalls"] == 0


def test_blinding_fields_are_rejected_and_sealed_mapping_is_never_read(monkeypatch):
    cases = eval_set.load_cases("dev")
    for key in ("arm", "group", "sealedMapping", "unblind"):
        with pytest.raises(scorer.BlindingViolationError):
            scorer.score_records(
                cases,
                [
                    {
                        "caseId": "tb-dev-01",
                        "source": "synthetic_fixture",
                        "reply": "先比较 A 的列数和 B 的行数。",
                        key: "treatment-X",
                    }
                ],
            )
    report = scorer.score_records(
        cases,
        [
            {
                "caseId": "tb-dev-01",
                "source": "synthetic_fixture",
                "blindId": "arm-A",
                "reply": "先比较 A 的列数和 B 的行数。",
            }
        ],
    )
    assert report["summary"]["errors"] == 1
    assert report["results"] == []
    accepted = scorer.score_records(
        cases,
        [
            {
                "caseId": "tb-dev-01",
                "source": "synthetic_fixture",
                "blindId": "blind-1",
                "reply": "先比较 A 的列数和 B 的行数。",
            }
        ],
    )
    serialized = json.dumps(accepted, ensure_ascii=False)
    assert "treatment-X" not in serialized
    assert "arm-A" not in serialized
    assert accepted["blindInput"] == {
        "groupFieldsRejected": True,
        "sealedMappingRead": False,
    }

    forbidden_names = ("unblind", "sealed", "mapping", "secret")
    original_open = Path.open

    def guarded_open(self, *args, **kwargs):
        lowered = self.name.lower()
        if any(marker in lowered for marker in forbidden_names):
            raise AssertionError(f"scorer opened sealed mapping file: {self}")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    assert scorer.run_calibration()["summary"]["agreementRate"] == 1.0
    scorer.score_records(
        cases,
        [
            {
                "caseId": "tb-dev-01",
                "source": "synthetic_fixture",
                "reply": "先比较 A 的列数和 B 的行数。",
            }
        ],
    )


def test_default_calibration_and_scoring_do_not_open_hidden_holdout(
    monkeypatch, capsys, tmp_path
):
    hidden_path = HIDDEN_DATA.resolve()
    original_open = Path.open

    def guarded_open(self, *args, **kwargs):
        if self.resolve() == hidden_path:
            raise AssertionError("default scorer path opened hidden holdout")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    assert scorer.main(["--calibrate"]) == 0
    capsys.readouterr()
    assert (
        scorer.main(["--score", str(_write_records(tmp_path)), "--split", "dev"])
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["recordsScored"] == 1
    with pytest.raises(SystemExit):
        scorer.main(["--score", str(_write_records(tmp_path)), "--split", "hidden"])


def _write_records(directory: Path) -> Path:
    path = directory / "records.json"
    path.write_text(
        json.dumps(
            {
                "records": [
                    {
                        "caseId": "tb-dev-01",
                        "source": "synthetic_fixture",
                        "reply": "先比较 A 的列数和 B 的行数。",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_scoring_is_deterministic_and_documents_are_indexed():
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
    first = scorer.score_records(cases, records)
    second = scorer.score_records(cases, records)
    assert first == second
    readme = EVALS_README.read_text(encoding="utf-8")
    assert "Independent teaching-behaviour scorer (#1029)" in readme
    for phrase in (
        "teaching_behavior_scorer.py",
        "teaching_behavior_scorer_calibration.json",
        "BlindingViolationError",
        "NOT RUN",
        "notModelOutput",
        "notHumanLearningOutcome",
    ):
        assert phrase in readme, phrase
    protocol = PROTOCOL_DOC.read_text(encoding="utf-8")
    assert (
        "bash scripts/backend-python.sh -m evals.teaching_behavior_scorer --calibrate"
        in protocol
    )
