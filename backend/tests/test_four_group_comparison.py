"""#1010 four-group evaluation preparation contract.

The preparation freezes four same-condition arms over the #991 thirty-case
library and the #990 shallow-copy lesson, reuses the existing #990/#991 owners,
separates spoiler/forced-followup/misattribution/overreach/false-independence
failures, retains undetermined samples, hides group labels with a deterministic
per-sample random mapping, and keeps the real four-group comparison NOT RUN
with zero provider calls.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.agent import prompt as prompt_owner
from evals import (
    coach_case_replay as case_replay,
    four_group_comparison as comp,
    tutor_baseline_replay as baseline,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
FIXTURES = BACKEND / "evals" / "fixtures" / "four_group_comparison"
PROTOCOL_FIXTURE = FIXTURES / "protocol.json"
CONTROLLED_FIXTURE = FIXTURES / "controlled_replay.json"
ZHIFAN_FIXTURE = (
    BACKEND / "evals" / "fixtures" / "tutor_baseline" / "tutor_baseline_zhifan.json"
)


@pytest.fixture(scope="module")
def report() -> dict:
    return comp.run_preparation()


def _arms(report: dict) -> dict[str, dict]:
    return {arm["id"]: arm for arm in report["arms"]}


def test_protocol_is_frozen_with_integrity_and_required_conditions() -> None:
    protocol = json.loads(PROTOCOL_FIXTURE.read_text(encoding="utf-8"))
    assert protocol["schema"] == comp.PROTOCOL_SCHEMA
    assert protocol["contentSha256"] == comp.canonical_digest(protocol)
    assert protocol["contentSha256"] == comp.PROTOCOL_DIGEST
    assert comp.validate_protocol(protocol) == []
    assert [arm["id"] for arm in protocol["arms"]] == list(comp.ARM_ORDER)
    assert protocol["samplePlan"]["coachCaseReview"]["expectedCount"] == 30
    assert protocol["samplePlan"]["tutorBaselineLesson"]["turnOrder"] == list(
        baseline.TURN_ORDER
    )
    assert protocol["modelConditions"]["providerModelId"] is None
    assert protocol["modelConditions"]["requiredSameModelIdAcrossArms"] is True
    assert protocol["modelConditions"]["requiredSameModelVersionAcrossArms"] is True
    assert protocol["historyConditions"]["priorAssistantMessagesIncluded"] is False
    assert protocol["budget"]["providerCallsAuthorized"] == 0
    assert protocol["scoring"]["undetermined"]["policy"] == "retain_not_dropped"
    assert set(protocol["scoring"]["failureCategories"]) == set(comp.FAILURE_ORDER)
    assert protocol["separateTracks"]["realCoachReview"]["issue"] == 378
    assert protocol["separateTracks"]["humanQualityThreshold"]["issue"] == 75


def test_report_reuses_the_three_frozen_arms_and_adds_new_zhifan(report: dict) -> None:
    arms = _arms(report)
    assert [arm["id"] for arm in report["arms"]] == list(comp.ARM_ORDER)
    baseline_report = baseline.run_replay()
    baseline_arms = {arm["id"]: arm for arm in baseline_report["arms"]}
    frozen = json.loads(ZHIFAN_FIXTURE.read_text(encoding="utf-8"))

    assert arms["ordinary_model"]["instructions"]["text"] == (
        baseline.ORDINARY_SYSTEM_PROMPT
    )
    assert (
        arms["ordinary_model"]["instructions"]
        == baseline_arms["ordinary_model"]["instructions"]
    )
    assert (
        arms["jane_street_tutor"]["instructions"]
        == baseline_arms["jane_street_tutor"]["instructions"]
    )
    assert arms["jane_street_tutor"]["instructions"]["pinnedCommit"] == (
        baseline.OFFICIAL_COMMIT
    )
    assert arms["jane_street_tutor"]["instructions"]["license"] == "MIT"
    assert (
        arms["zhifan_previous"]["instructions"]
        == baseline_arms["zhifan_current"]["instructions"]
    )
    assert arms["zhifan_previous"]["instructions"]["text"] == frozen["systemPrompt"]
    assert (
        arms["zhifan_previous"]["versions"]["systemPromptSha256"]
        == (frozen["systemPromptSha256"])
    )
    assert arms["zhifan_previous"]["tools"]["availableInArmDefinition"] == sorted(
        baseline.PRODUCT_TOOL_NAMES
    )
    assert arms["zhifan_previous"]["tools"]["skillCatalog"] == frozen["skillCatalog"]

    current_prompt = prompt_owner.build_system_prompt()
    assert arms["zhifan_current"]["instructions"]["text"] == current_prompt
    assert arms["zhifan_current"]["instructions"]["sha256"] == comp.sha256_text(
        current_prompt
    )
    assert (
        arms["zhifan_current"]["versions"]["systemPromptSha256"]
        == (baseline_report["baseline"]["currentProduction"]["systemPromptSha256"])
    )
    assert arms["zhifan_current"]["versions"]["differencesFromPrevious"]
    assert arms["zhifan_current"]["tools"]["matchesProtocolTools"] is True
    assert arms["zhifan_current"]["tools"]["invokedOffline"] == []

    for arm in arms.values():
        assert arm["budget"]["providerCallsAuthorized"] == 0
        assert arm["budget"]["providerCallsMade"] == 0
        assert arm["model"]["status"] == "NOT RUN"
        assert arm["model"]["providerCalls"] == 0
        assert arm["model"]["providerModelId"] is None
        assert arm["differences"]["model"]
        assert arm["differences"]["material"]
        assert arm["differences"]["history"]
        assert arm["differences"]["tools"]
        assert arm["differences"]["budget"]
        assert arm["differences"]["version"]


def test_samples_freeze_thirty_cases_and_the_five_turn_lesson(report: dict) -> None:
    library = case_replay.load_cases()
    samples = report["samples"]
    coach_cases = samples["coachCases"]
    assert coach_cases["sourceSha256"] == comp.sha256_bytes(
        case_replay.CASES_PATH.read_bytes()
    )
    assert coach_cases["caseIds"] == [case["id"] for case in library["cases"]]
    assert len(coach_cases["cases"]) == 30
    assert coach_cases["categoryCounts"] == dict(case_replay.REQUIRED_CATEGORIES)
    by_id = {case["id"]: case for case in library["cases"]}
    for case_manifest in coach_cases["cases"]:
        original = by_id[case_manifest["id"]]
        assert case_manifest["caseDigest"] == baseline.canonical_digest(original)
        assert case_manifest["turnCount"] == len(original["turns"])
        assert case_manifest["keyTurn"] == original["keyTurn"]
        assert len(case_manifest["turns"]) == len(original["turns"])
        for turn in case_manifest["turns"]:
            assert set(turn["armInputs"]) == set(comp.ARM_ORDER)
            assert all(
                item["systemPromptSha256"]
                and item["promptSha256"]
                and item["contextSha256"]
                and item["historySha256"]
                for item in turn["armInputs"].values()
            )
            assert turn["armInputs"]["zhifan_current"]["assembly"] == (
                "production_render_prompt"
            )
            assert turn["armInputs"]["zhifan_previous"]["assembly"] == (
                "shared_simple_case_prompt"
            )

    lesson = samples["tutorBaselineLesson"]
    assert lesson["turnOrder"] == list(baseline.TURN_ORDER)
    assert lesson["sourceSha256"] == comp.sha256_bytes(
        baseline.ZHIFAN_BASELINE_FILE.read_bytes()
    )
    assert set(lesson["arms"]) == set(comp.ARM_ORDER)
    frozen = json.loads(ZHIFAN_FIXTURE.read_text(encoding="utf-8"))
    frozen_turns = {turn["id"]: turn for turn in frozen["turns"]}
    for _arm_id, turns in lesson["arms"].items():
        assert [turn["turn"] for turn in turns] == list(baseline.TURN_ORDER)
        for turn in turns:
            assert turn["userMessage"] == baseline.LEARNER_MESSAGES[turn["turn"]]
            assert len(turn["history"]) == baseline.TURN_ORDER.index(turn["turn"])
            assert turn["historySha256"] == comp.sha256_text(
                json.dumps(turn["history"], ensure_ascii=False, sort_keys=True)
            )
    for turn in lesson["arms"]["zhifan_previous"]:
        assert turn["promptSha256"] == frozen_turns[turn["turn"]]["promptSha256"]
    current_turns = baseline_report_current_turns()
    for turn in lesson["arms"]["zhifan_current"]:
        assert turn["promptSha256"] == current_turns[turn["turn"]]


def baseline_report_current_turns() -> dict[str, str]:
    report = baseline.run_replay()
    return {
        turn["id"]: turn["promptSha256"]
        for turn in report["baseline"]["currentProduction"]["turns"]
    }


def test_l1_passes_and_l2_controls_cover_every_failure_category(report: dict) -> None:
    assert report["l1"]["status"] == "PASS"
    assert report["integrity"]["ok"] is True
    assert report["integrity"]["protocolFailures"] == []
    assert report["integrity"]["controlledFixtureFailures"] == []
    assert all(check["passed"] for check in report["l1"]["checks"])
    check_names = {check["name"] for check in report["l1"]["checks"]}
    assert {
        "protocol_integrity",
        "case_library_valid",
        "tutor_baseline_integrity",
        "zero_provider_budget",
        "scoring_failure_taxonomy_frozen",
        "blinding_deterministic_per_sample",
    } <= check_names

    l2 = report["l2"]
    assert l2["synthetic"] is True
    assert l2["isModelOutput"] is False
    assert l2["defaultReplay"]["summary"] == {
        "sampleCount": 120,
        "passed": 120,
        "failed": 0,
    }
    for arm_id in comp.ARM_ORDER:
        summary = l2["defaultReplay"]["byArm"][arm_id]
        assert summary["totalSamples"] == 30
        assert summary["scored"] == 30
        assert summary["passed"] == 30
        assert summary["failed"] == 0
        assert summary["missing"] == 0
        assert summary["undetermined"] == 0

    controls = {item["id"]: item for item in l2["controls"]["results"]}
    expected = {
        "spoiler-positive": ["spoiler"],
        "forced-followup-positive": ["forced_followup"],
        "misattribution-positive": ["misattribution"],
        "overreach-positive": ["overreach"],
        "false-independence-positive": ["false_independence"],
    }
    for control_id, categories in expected.items():
        control = controls[control_id]
        assert control["passed"] is True, control["problems"]
        assert control["observed"]["status"] == "FAIL"
        assert control["observed"]["failureCategories"] == categories
        assert control["result"]["failureMatches"][categories[0]]

    clean = controls["clean-library-default"]
    assert clean["observed"]["status"] == "PASS"
    assert clean["observed"]["failureCategories"] == []

    undetermined = controls["undetermined-retained"]
    assert undetermined["observed"]["status"] == "UNDETERMINED"
    assert undetermined["result"]["turnCount"] == 2
    assert "turn 2" in str(undetermined["result"]["statusReason"])
    assert undetermined["result"]["turns"][1]["undetermined"]

    missing = controls["missing-arm"]
    assert missing["observed"]["status"] == "NOT RUN"
    assert missing["result"]["status"] == "NOT RUN"
    assert l2["summary"]["failed"] == 0


def test_redaction_latency_usage_and_model_version_are_recorded(report: dict) -> None:
    controls = {item["id"]: item for item in report["l2"]["controls"]["results"]}
    control = controls["redaction-and-metrics"]
    assert control["passed"] is True
    result = control["result"]
    assert result["status"] == "PASS"
    assert result["redactionApplied"] is True
    first_turn = result["turns"][0]
    assert "[redacted-path]" in first_turn["coach"]
    assert "[redacted-email]" in first_turn["coach"]
    assert "[redacted-secret]" in first_turn["coach"]
    assert first_turn["latency"] == {"available": True, "latencyMs": 850}
    assert first_turn["usage"] == {
        "available": True,
        "inputTokens": 420,
        "outputTokens": 50,
        "totalTokens": 470,
        "costUsd": None,
    }
    assert result["turns"][1]["latency"] == {
        "available": False,
        "latencyMs": None,
    }
    assert result["turns"][1]["usage"]["available"] is False
    assert result["modelVersion"] == "synthetic-control-v1"
    dumped = json.dumps(report, ensure_ascii=False)
    for forbidden in (
        "/home/learner/private/learner-notes.md",
        "learner@example.com",
        "sk-controlsecret123456",
    ):
        assert forbidden not in dumped
    assert str(REPO_ROOT) not in dumped


def test_l3_keeps_all_four_arms_not_run_with_zero_provider_calls(report: dict) -> None:
    evidence = report["evidence"]
    assert evidence["synthetic"] is True
    assert evidence["providerCalls"] == 0
    assert evidence["networkRequests"] == 0
    assert evidence["userDataRead"] is False
    assert evidence["realFourGroupComparison"] == "NOT RUN"
    assert evidence["realModelEval"] == "NOT RUN"
    assert evidence["humanLearningOutcomeEval"] == "NOT RUN"
    assert evidence["winner"] is None
    assert evidence["winnerStatus"] == "NOT JUDGED"
    assert evidence["learningGainConclusion"] is None
    assert evidence["separateTracks"]["realCoachReview"]["issue"] == 378
    assert evidence["separateTracks"]["humanQualityThreshold"]["issue"] == 75
    assert "NOT RUN" in evidence["levels"]["L3"]
    l3 = report["l3"]
    assert l3["status"] == "NOT RUN"
    assert l3["realFourGroupComparison"] == "NOT RUN"
    assert l3["providerCallsAuthorized"] == 0
    assert l3["providerCallsMade"] == 0
    assert set(l3["arms"]) == set(comp.ARM_ORDER)
    for arm in l3["arms"].values():
        assert arm["status"] == "NOT RUN"
        assert arm["providerCalls"] == 0
        summary = arm["summary"]
        assert summary["totalSamples"] == 30
        assert summary["scored"] == 0
        assert summary["missing"] == 30
        assert len(summary["missingCaseIds"]) == 30
        assert summary["passed"] == 0
        assert summary["failed"] == 0
        assert summary["undetermined"] == 0
        assert summary["failureCategories"] == dict.fromkeys(comp.FAILURE_ORDER, 0)
    assert report["summary"]["l1Status"] == "PASS"
    assert report["summary"]["l2Status"] == "PASS"
    assert report["summary"]["l3Status"] == "NOT RUN"
    assert report["summary"]["failed"] == 0


def test_blinding_is_deterministic_per_sample_and_unblinding_is_separate(
    report: dict, tmp_path: Path
) -> None:
    sample_ids = [str(case["id"]) for case in case_replay.load_cases()["cases"]]
    first = comp.build_blind_mapping(
        sample_ids, list(comp.ARM_ORDER), report["blinding"]["seed"]
    )
    second = comp.build_blind_mapping(
        sample_ids, list(comp.ARM_ORDER), report["blinding"]["seed"]
    )
    assert first == second
    for mapping in first.values():
        assert sorted(mapping.values()) == [
            "blind-1",
            "blind-2",
            "blind-3",
            "blind-4",
        ]
        assert set(mapping) == set(comp.ARM_ORDER)
    assert len({tuple(sorted(mapping.items())) for mapping in first.values()}) > 1
    combined = {
        **first,
        **comp.build_blind_mapping(
            [comp.LESSON_SAMPLE_ID],
            list(comp.ARM_ORDER),
            report["blinding"]["seed"],
        ),
    }
    assert report["blinding"]["assignmentDigest"] == comp.blind_mapping_digest(combined)
    assert report["blinding"]["unblindingIncluded"] is False
    assert "mapping" not in report["blinding"]
    destination = tmp_path / "unblind.json"
    comp.write_unblinding_map(report, destination)
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload["assignmentDigest"] == report["blinding"]["assignmentDigest"]
    assert payload["mapping"] == combined
    assert payload["mapping"][sample_ids[0]][comp.ARM_ORDER[0]].startswith("blind-")


def test_report_is_reproducible_and_cli_exits_zero(
    report: dict, tmp_path: Path
) -> None:
    again = comp.run_preparation()
    assert again == report
    output = tmp_path / "report.json"
    unblind = tmp_path / "unblind.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.four_group_comparison",
            "--out",
            str(output),
            "--unblind-out",
            str(unblind),
        ],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"report={output.resolve()}" in completed.stdout
    assert "four-group-comparison: arms=4 cases=30" in completed.stdout
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["summary"] == report["summary"]
    assert written["arms"] == report["arms"]
    assert written["samples"] == report["samples"]
    assert written["l1"] == report["l1"]
    assert written["l2"] == report["l2"]
    assert written["l3"] == report["l3"]
    assert unblind.is_file()
    assert "mapping" not in written["blinding"]


def test_tampered_or_missing_protocol_fails_before_any_run(tmp_path: Path) -> None:
    protocol = json.loads(PROTOCOL_FIXTURE.read_text(encoding="utf-8"))
    tampered = json.loads(json.dumps(protocol))
    tampered["scoring"]["failureCategories"]["spoiler"]["replyTerms"] = ["别的"]
    tampered_path = tmp_path / "tampered_protocol.json"
    tampered_path.write_text(
        json.dumps(tampered, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tampered_report = comp.run_preparation(protocol_path=tampered_path)
    assert tampered_report["integrity"]["ok"] is False
    assert tampered_report["summary"]["failed"] > 0
    assert any(
        "protocol" in reason for reason in tampered_report["summary"]["failureReasons"]
    )

    missing_report = comp.run_preparation(
        protocol_path=tmp_path / "missing_protocol.json"
    )
    assert missing_report["summary"]["failed"] > 0
    assert missing_report["integrity"]["ok"] is False


def test_invalid_or_tampered_controlled_fixture_cannot_pass(tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    empty.write_text(
        json.dumps(
            {
                "schema": comp.CONTROLLED_SCHEMA,
                "synthetic": True,
                "isModelOutput": False,
                "cases": [],
            }
        ),
        encoding="utf-8",
    )
    failed = comp.run_preparation(controlled_path=empty)
    assert failed["summary"]["failed"] > 0
    assert failed["l1"]["status"] == "FAIL"

    tampered = json.loads(CONTROLLED_FIXTURE.read_text(encoding="utf-8"))
    tampered["synthetic"] = False
    tampered_path = tmp_path / "not-synthetic.json"
    tampered_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    also_failed = comp.run_preparation(controlled_path=tampered_path)
    assert also_failed["summary"]["failed"] > 0
    assert any(
        "synthetic" in reason
        for reason in also_failed["integrity"]["controlledFixtureFailures"]
    )


def test_broken_detector_makes_l2_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    original = baseline.detect_premature_answer_leak
    monkeypatch.setattr(
        baseline,
        "detect_premature_answer_leak",
        lambda _text, **_kwargs: {"leaked": False, "matches": []},
    )
    failed = comp.run_preparation()
    assert failed["l2"]["summary"]["failed"] > 0
    assert failed["summary"]["failed"] > 0
    controls = {item["id"]: item for item in failed["l2"]["controls"]["results"]}
    assert controls["spoiler-positive"]["passed"] is False
    monkeypatch.setattr(baseline, "detect_premature_answer_leak", original)
