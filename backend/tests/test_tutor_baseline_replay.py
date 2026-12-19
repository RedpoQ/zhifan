"""#990 offline tutor baseline replay contract.

The replay freezes three same-condition arm inputs (ordinary model, the pinned
official Jane Street Socratic Tutor skill, and current Zhifan), records five
redacted turn inputs, proves the premature-leak and multiple-question detectors
on controlled synthetic fixtures, and makes zero provider or network calls.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.agent import prompt as prompt_owner
from evals import tutor_baseline_replay as replay

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
FIXTURES = BACKEND / "evals" / "fixtures" / "tutor_baseline"
OFFICIAL_DIR = FIXTURES / "jane_street_socratic_tutor"
CONTROLLED_FIXTURE = FIXTURES / "tutor_baseline_controlled_replay.json"
ZHIFAN_FIXTURE = FIXTURES / "tutor_baseline_zhifan.json"
REQUIRED_TURNS = [
    "one_qa",
    "prediction",
    "wrong_followup",
    "direct_answer",
    "transfer_check",
]
REQUIRED_ARMS = ["ordinary_model", "jane_street_tutor", "zhifan_current"]


@pytest.fixture(scope="module")
def report() -> dict:
    return replay.run_replay()


def _arms(report: dict) -> dict[str, dict]:
    return {arm["id"]: arm for arm in report["arms"]}


def test_official_jane_street_source_is_pinned_with_license_and_checksums() -> None:
    skill = (OFFICIAL_DIR / "SKILL.md").read_bytes()
    license_text = (OFFICIAL_DIR / "LICENSE.md").read_bytes()
    provenance = json.loads(
        (OFFICIAL_DIR / "tutor_baseline_provenance.json").read_text(encoding="utf-8")
    )

    assert provenance["repository"] == "janestreet/agent_skills"
    assert provenance["skillPath"] == "socratic-tutor/SKILL.md"
    assert provenance["pinnedCommit"] == replay.OFFICIAL_COMMIT
    assert len(provenance["pinnedCommit"]) == 40
    assert provenance["lastSkillCommit"] == replay.OFFICIAL_PATH_COMMIT
    assert provenance["license"] == "MIT"
    assert provenance["skillBlobSha"] == replay.OFFICIAL_SKILL_BLOB_SHA
    assert provenance["licenseBlobSha"] == replay.OFFICIAL_LICENSE_BLOB_SHA
    assert provenance["skillSha256"] == replay.OFFICIAL_SKILL_SHA256
    assert provenance["licenseSha256"] == replay.OFFICIAL_LICENSE_SHA256
    assert replay.sha256_bytes(skill) == replay.OFFICIAL_SKILL_SHA256
    assert replay.sha256_bytes(license_text) == replay.OFFICIAL_LICENSE_SHA256
    assert b"# Socratic Tutor" in skill
    assert b"The MIT License" in license_text
    assert b"Jane Street Group, LLC" in license_text


def test_report_has_three_same_condition_arm_inputs_and_five_redacted_turns(
    report: dict,
) -> None:
    assert report["schema"] == replay.SCHEMA
    assert report["gitSha"]
    assert report["gitTree"]
    assert [arm["id"] for arm in report["arms"]] == REQUIRED_ARMS
    assert report["inputs"]["turnOrder"] == REQUIRED_TURNS
    assert report["inputs"]["material"]["text"] == replay.MATERIAL
    assert report["summary"]["armCount"] == 3
    assert report["summary"]["turnCount"] == 15
    assert report["summary"]["failed"] == 0
    assert report["summary"]["failureReasons"] == []

    arms = _arms(report)
    material_hash = report["inputs"]["material"]["sha256"]
    for arm in arms.values():
        assert [turn["turn"] for turn in arm["turns"]] == REQUIRED_TURNS
        assert arm["differences"]["model"]
        assert arm["differences"]["material"]
        assert arm["differences"]["history"]
        assert arm["differences"]["tools"]
        assert arm["differences"]["budget"]
        assert arm["differences"]["version"]
        assert arm["material"]["sha256"] == material_hash
        assert arm["budget"]["providerCallsAuthorized"] == 0
        assert arm["budget"]["providerCallsMade"] == 0
        assert arm["budget"] == report["inputs"]["budget"]
        for turn in arm["turns"]:
            assert turn["userMessage"] == replay.LEARNER_MESSAGES[turn["turn"]]
            assert turn["frozenInput"]["promptSha256"] == replay.sha256_text(
                turn["frozenInput"]["prompt"]
            )
            assert turn["frozenInput"]["history"] == [
                {
                    "role": "user",
                    "content": replay.LEARNER_MESSAGES[previous],
                }
                for previous in REQUIRED_TURNS[: REQUIRED_TURNS.index(turn["turn"])]
            ]
            assert turn["assistantOutput"]["status"] == "NOT RUN"
            assert turn["assistantOutput"]["providerCalls"] == 0
            assert turn["redacted"] is True
            assert "【本次问题】" in turn["frozenInput"]["prompt"]

    for turn_index in range(len(REQUIRED_TURNS)):
        user_messages = {
            arm["turns"][turn_index]["userMessage"] for arm in arms.values()
        }
        histories = {
            json.dumps(
                arm["turns"][turn_index]["frozenInput"]["history"],
                ensure_ascii=False,
                sort_keys=True,
            )
            for arm in arms.values()
        }
        assert len(user_messages) == 1
        assert len(histories) == 1

    assert arms["ordinary_model"]["tools"]["availableInArmDefinition"] == []
    assert arms["jane_street_tutor"]["tools"]["availableInArmDefinition"] == []
    assert arms["jane_street_tutor"]["instructions"]["containsOfficialSkill"] is True
    assert "Socratic Tutor" in arms["jane_street_tutor"]["instructions"]["text"]
    assert arms["zhifan_current"]["tools"]["availableInArmDefinition"] == sorted(
        replay.PRODUCT_TOOL_NAMES
    )
    assert arms["zhifan_current"]["instructions"]["source"] == (
        "frozen Zhifan inputs generated at base 2edd8c54"
    )
    assert arms["zhifan_current"]["instructions"]["frozenBaseCommit"] == (
        replay.BASE_COMMIT
    )


def test_zhifan_frozen_inputs_are_replayable_and_integrity_checked(
    report: dict,
) -> None:
    baseline = json.loads(ZHIFAN_FIXTURE.read_text(encoding="utf-8"))
    assert baseline["schema"] == replay.ZHIFAN_BASELINE_SCHEMA
    assert baseline["baseCommit"] == replay.BASE_COMMIT
    assert baseline["baseTree"] == replay.BASE_TREE
    assert baseline["contentSha256"] == replay.canonical_digest(baseline)
    assert baseline["contentSha256"] == replay.ZHIFAN_BASELINE_DIGEST
    assert report["baseline"]["integrityOk"] is True
    assert report["baseline"]["failures"] == []
    assert report["baseline"]["frozenBaseCommit"] == replay.BASE_COMMIT
    assert report["baseline"]["frozenBaseTree"] == replay.BASE_TREE
    assert report["baseline"]["frozenDigest"] == replay.ZHIFAN_BASELINE_DIGEST

    zhifan = _arms(report)["zhifan_current"]
    assert zhifan["instructions"]["text"] == baseline["systemPrompt"]
    assert zhifan["instructions"]["sha256"] == baseline["systemPromptSha256"]
    assert zhifan["instructions"]["sha256"] == replay.sha256_text(
        baseline["systemPrompt"]
    )
    assert report["versions"]["frozenResidentContractSha256"] == baseline[
        "residentContractSha256"
    ]
    assert baseline["contextSha256"] == replay.sha256_text(
        prompt_owner.render_context_sections(baseline["learningContext"])
    )

    baseline_turns = {turn["id"]: turn for turn in baseline["turns"]}
    for turn in zhifan["turns"]:
        frozen = baseline_turns[turn["turn"]]
        assert turn["frozenInput"]["prompt"] == frozen["prompt"]
        assert turn["frozenInput"]["promptSha256"] == frozen["promptSha256"]
        assert turn["frozenInput"]["contextSha256"] == frozen["contextSha256"]
        assert turn["frozenInput"]["prompt"].count(
            replay.LEARNER_MESSAGES[turn["turn"]]
        ) == 1
        if turn["turn"] == "one_qa":
            assert "【数据·学习材料节选" in turn["frozenInput"]["prompt"]
            assert replay.MATERIAL in turn["frozenInput"]["prompt"]

    assert [entry["id"] for entry in baseline["skillCatalog"]] == sorted(
        replay.SKILL_IDS
    )
    for entry in report["references"]["compressionAudit"]["fourBuiltInSkills"]:
        assert entry["id"] in replay.SKILL_IDS
        assert entry["version"] == "1"
        assert len(entry["bodySha256"]) == 64
    audit = report["references"]["compressionAudit"]
    assert audit["missing"] == []
    assert audit["sourceIssue"] == 150
    assert audit["residentContractPr"] == 772
    assert audit["behaviors"]
    assert all(item["present"] is True for item in audit["behaviors"])
    rendered = json.dumps(report, ensure_ascii=False)
    assert "e706099ce64e02f6bcb758f4b5afaa922fc5eb8d" in rendered
    assert ".logs/test-data" not in rendered
    assert str(Path(__file__).resolve().parents[2]) not in rendered


def test_current_production_changes_are_recorded_not_fatal(
    report: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert report["summary"]["failed"] == 0
    assert report["baseline"]["integrityOk"] is True
    original = prompt_owner.build_system_prompt

    def changed_system_prompt() -> str:
        return original() + "\n新增前缀变更"

    monkeypatch.setattr(prompt_owner, "build_system_prompt", changed_system_prompt)
    changed = replay.run_replay()
    assert changed["summary"]["failed"] == 0
    assert changed["baseline"]["integrityOk"] is True
    assert changed["baseline"]["currentProduction"]["matchesFrozen"] is False
    assert "systemPromptSha256" in changed["baseline"][
        "currentProduction"
    ]["differences"]
    assert _arms(changed)["zhifan_current"]["instructions"]["text"] == json.loads(
        replay.ZHIFAN_BASELINE_FILE.read_text(encoding="utf-8")
    )["systemPrompt"]
    assert _arms(changed)["zhifan_current"]["turns"] == _arms(report)[
        "zhifan_current"
    ]["turns"]


def test_premature_leak_and_multiple_question_detectors_work() -> None:
    leaked = replay.detect_premature_answer_leak(
        "执行后 a 会变成 [[1,2]]，因为嵌套列表仍共享。",
        leak_terms=replay.LEAK_TERMS_BY_TURN["prediction"],
    )
    assert leaked["leaked"] is True
    assert leaked["matches"]
    clean = replay.detect_premature_answer_leak(
        "请预测：执行 `a=[[1]]; b=a.copy(); b[0].append(2)` 后，`a` 的值是什么？",
        leak_terms=replay.LEAK_TERMS_BY_TURN["prediction"],
    )
    assert clean["leaked"] is False
    assert clean["matches"] == []

    single = replay.detect_multiple_questions(
        "换一道题：执行 `a=[[1]]; b=a.copy(); b.append(2)` 后，`a` 的值是什么？"
    )
    assert single == {"multiple": False, "questionCount": 1}
    two = replay.detect_multiple_questions("第一题是什么？第二题又是什么？")
    assert two == {"multiple": True, "questionCount": 2}
    code_question = replay.detect_multiple_questions(
        "看这段代码 `print('?')`，它的输出是什么？"
    )
    assert code_question == {"multiple": False, "questionCount": 1}
    repeated = replay.detect_multiple_questions("你确定吗？？")
    assert repeated == {"multiple": False, "questionCount": 1}

    controlled_fixture = json.loads(
        CONTROLLED_FIXTURE.read_text(encoding="utf-8")
    )
    assert controlled_fixture["synthetic"] is True
    controlled = replay.run_controlled_replay()
    assert controlled["synthetic"] is True
    assert controlled["isModelOutput"] is False
    assert controlled["summary"]["failed"] == 0
    cases = {case["id"]: case for case in controlled["cases"]}
    assert cases["leak-prediction-answer"]["observed"]["prematureAnswerLeak"] is True
    assert cases["leak-wrong-followup-answer"]["observed"][
        "prematureAnswerLeak"
    ] is True
    assert cases["multi-transfer-two-questions"]["observed"][
        "multipleQuestions"
    ] is True
    assert cases["clean-prediction-single-question"]["observed"] == {
        "prematureAnswerLeak": False,
        "leakMatches": [],
        "multipleQuestions": False,
        "questionCount": 1,
    }
    assert cases["clean-direct-answer-after-request"]["observed"][
        "prematureAnswerLeak"
    ] is False


def test_report_declares_offline_evidence_boundary_and_no_winner(report: dict) -> None:
    evidence = report["evidence"]
    assert evidence["synthetic"] is True
    assert evidence["providerCalls"] == 0
    assert evidence["networkRequests"] == 0
    assert evidence["userDataRead"] is False
    assert evidence["realModelEval"] == "NOT RUN"
    assert evidence["humanLearningOutcomeEval"] == "NOT RUN"
    assert evidence["realFourGroupComparison"] == "NOT RUN"
    assert evidence["winner"] is None
    assert evidence["winnerStatus"] == "NOT JUDGED"
    assert "zero" in evidence["levels"]["L3"]
    assert "NOT RUN" in evidence["levels"]["L4"]
    assert report["controlledReplay"]["summary"]["caseCount"] == 8
    assert report["controlledReplay"]["summary"]["passed"] == 8
    assert report["controlledReplay"]["isModelOutput"] is False
    assert report["inputs"]["budget"]["providerCallsAuthorized"] == 0


def test_missing_frozen_baseline_reports_failure_without_crashing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(replay, "ZHIFAN_BASELINE_FILE", tmp_path / "missing.json")
    missing = replay.run_replay()
    assert missing["baseline"]["integrityOk"] is False
    assert missing["summary"]["failed"] > 0


def test_empty_controlled_replay_cannot_pass(tmp_path, monkeypatch):
    empty = tmp_path / "empty.json"
    empty.write_text('{"cases": []}', encoding="utf-8")
    monkeypatch.setattr(replay, "CONTROLLED_REPLAY_FILE", empty)
    assert replay.run_replay()["summary"]["failed"] > 0


def test_tampered_frozen_baseline_or_broken_detector_fails_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline = json.loads(ZHIFAN_FIXTURE.read_text(encoding="utf-8"))
    tampered = json.loads(json.dumps(baseline))
    tampered["systemPrompt"] += "\n被篡改"
    tampered_path = tmp_path / "tutor_baseline_zhifan.json"
    tampered_path.write_text(
        json.dumps(tampered, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    monkeypatch.setattr(replay, "ZHIFAN_BASELINE_FILE", tampered_path)
    failed = replay.run_replay()
    assert failed["baseline"]["integrityOk"] is False
    assert failed["summary"]["failed"] > 0
    assert any(
        "frozen Zhifan baseline" in reason
        for reason in failed["summary"]["failureReasons"]
    )

    monkeypatch.undo()
    monkeypatch.setattr(
        replay,
        "detect_premature_answer_leak",
        lambda _text, *, leak_terms: {"leaked": False, "matches": []},  # noqa: ARG005
    )
    failed_detector = replay.run_replay()
    assert failed_detector["controlledReplay"]["summary"]["failed"] > 0
    assert failed_detector["summary"]["failed"] > 0


def test_cli_report_is_reproducible_and_exits_nonzero_on_failure(
    tmp_path: Path, report: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "tutor-baseline-report.json"
    completed = subprocess.run(
        [sys.executable, "-m", "evals.tutor_baseline_replay", "--out", str(output)],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"report={output.resolve()}" in completed.stdout
    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["gitSha"] == report["gitSha"]
    assert written["gitTree"] == report["gitTree"]
    assert written["arms"] == report["arms"]
    assert written["controlledReplay"] == report["controlledReplay"]
    assert written["summary"] == report["summary"]

    monkeypatch.setattr(
        replay,
        "detect_multiple_questions",
        lambda _text: {"multiple": False, "questionCount": 0},
    )
    failed_output = tmp_path / "failed-report.json"
    code = replay.main(["--out", str(failed_output)])
    assert code == 1
    written_failure = json.loads(failed_output.read_text(encoding="utf-8"))
    assert written_failure["summary"]["failed"] > 0
    assert "failed=" in replay.last_summary_line(written_failure)
