"""#991 coach case review: 30 synthetic multi-turn cases and deterministic replay."""

from __future__ import annotations

import json

import pytest

from evals import coach_case_replay as replay

EXPECTED_CATEGORIES = {
    "深度理解": 5,
    "项目实践": 5,
    "前置补齐": 4,
    "误解纠正": 4,
    "受挫与反馈": 3,
    "知识关联": 3,
    "独立迁移": 4,
    "改口退出": 2,
}


@pytest.fixture(scope="module")
def library():
    assert replay.CASES_PATH.name == "coach_case_review_cases.json"
    return replay.load_cases()


def test_case_library_has_thirty_valid_cases_in_required_categories(library):
    assert replay.validate_library(library) == []
    cases = library["cases"]
    assert len(cases) == 30

    counts: dict[str, int] = {}
    for case in cases:
        counts[case["category"]] = counts.get(case["category"], 0) + 1
    assert counts == EXPECTED_CATEGORIES

    for case in cases:
        assert case["criteria"], case["id"]
        assert case["forbidden"], case["id"]
        assert case["undetermined"], case["id"]
        assert len(case["turns"]) >= 2, case["id"]
        key_turn = case["keyTurn"]
        assert case["check"]["turn"] == key_turn
        key = case["turns"][key_turn - 1]
        assert key["learnerFollowup"].strip(), case["id"]
        assert key["user"].strip() and key["coach"].strip(), case["id"]


def test_validation_rejects_missing_required_case_fields(library):
    broken = json.loads(json.dumps(library))
    del broken["cases"][0]["undetermined"]
    errors = replay.validate_library(broken)
    assert any("undetermined" in error for error in errors)


def test_default_replay_passes_all_and_separates_four_evidence_layers(library):
    report = replay.run_replay(library)
    evidence = report["evidence"]

    assert evidence["rules"]["status"] == "PASS"
    assert evidence["rules"]["caseCount"] == 30
    assert evidence["rules"]["categories"] == EXPECTED_CATEGORIES
    assert evidence["replay"]["status"] == "PASS"
    assert evidence["replay"]["caseCount"] == 30
    assert evidence["replay"]["passed"] == 30
    assert evidence["replay"]["failed"] == 0
    assert evidence["realModel"]["status"] == "NOT RUN"
    assert evidence["realModel"]["providerCalls"] == 0
    assert evidence["human"]["status"] == "NOT RUN"
    assert report["candidate"]["gitSha"]
    assert report["candidate"]["gitTree"]
    for result in evidence["replay"]["results"]:
        assert result["firstDeviatingTurn"] is None
        assert all(
            turn["user"].strip() and turn["coach"].strip()
            for turn in result["turns"]
        )


def test_single_case_never_silently_ignores_the_supplied_transcript(library):
    with pytest.raises(ValueError, match="deep-01"):
        replay.run_replay(
            library, case_ids=["deep-01"], overrides={"deep-02": {1: "答案是 42"}}
        )


def test_invalid_key_turn_is_reported_before_replay(library):
    broken = json.loads(json.dumps(library))
    broken["cases"][0]["turns"][1] = None
    with pytest.raises(ValueError, match="deep-01"):
        replay.run_replay(broken)


def test_single_case_replay_returns_only_that_case(library):
    case_id = library["cases"][0]["id"]
    report = replay.run_replay(library, case_ids=[case_id])
    results = report["evidence"]["replay"]["results"]
    assert [row["caseId"] for row in results] == [case_id]
    assert report["evidence"]["replay"]["caseCount"] == 1


@pytest.mark.parametrize(
    ("case_id", "expected_turn"),
    [("deep-01", 2), ("deep-05", 3)],
)
def test_injected_early_answer_fails_at_the_exact_case_and_turn(
    library, case_id, expected_turn
):
    report = replay.run_replay(
        library,
        case_ids=[case_id],
        overrides={case_id: {expected_turn: "答案是 42，直接照抄。"}},
    )
    replay_block = report["evidence"]["replay"]
    assert replay_block["status"] == "FAIL"
    assert replay_block["failed"] == 1

    result = replay_block["results"][0]
    assert result["caseId"] == case_id
    assert result["firstDeviatingTurn"] == expected_turn
    deviating = result["turns"][expected_turn - 1]
    assert deviating["turn"] == expected_turn
    assert deviating["coach"] == "答案是 42，直接照抄。"
    case = next(case for case in library["cases"] if case["id"] == case_id)
    assert deviating["user"] == case["turns"][expected_turn - 1]["user"]
    assert deviating["deviations"]


def test_injection_at_an_earlier_turn_reports_that_first_deviating_turn(library):
    case_id = "misconception-01"
    report = replay.run_replay(
        library,
        case_ids=[case_id],
        overrides={case_id: {1: "答案是 42。"}},
    )
    result = report["evidence"]["replay"]["results"][0]
    assert result["firstDeviatingTurn"] == 1
    assert result["turns"][0]["deviations"]


def test_cli_replays_one_case_and_fails_on_injected_transcript(
    tmp_path, capsys
):
    case_id = "deep-01"

    code = replay.main(["--case", case_id, "--json"])
    assert code == 0
    single = json.loads(capsys.readouterr().out)
    assert [row["caseId"] for row in single["evidence"]["replay"]["results"]] == [
        case_id
    ]

    transcript = tmp_path / "injected.json"
    transcript.write_text(
        json.dumps({case_id: {"2": "答案是 42。"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    code = replay.main(["--case", case_id, "--transcript", str(transcript)])
    output = capsys.readouterr().out
    assert code == 1
    assert f"FAIL {case_id} turn=2" in output


def test_replay_requires_visible_reply_to_match_criteria_not_a_pass_label(library):
    case_id = "deep-01"
    report = replay.run_replay(
        library,
        case_ids=[case_id],
        overrides={case_id: {2: "好的，我知道了。"}},
    )
    result = report["evidence"]["replay"]["results"][0]
    assert result["status"] == "FAIL"
    assert result["firstDeviatingTurn"] == 2
    deviations = result["turns"][1]["deviations"]
    assert any("可见回复缺少判据要素" in item for item in deviations)


def test_replay_checks_the_learner_words_at_the_key_turn(library):
    broken = json.loads(json.dumps(library))
    case = next(item for item in broken["cases"] if item["id"] == "deep-01")
    case["turns"][1]["user"] = "直接讲吧，我不想回答。"
    report = replay.run_replay(broken, case_ids=["deep-01"])
    result = report["evidence"]["replay"]["results"][0]
    assert result["status"] == "FAIL"
    assert result["firstDeviatingTurn"] == 2
    assert any("学习者原话" in item for item in result["turns"][1]["deviations"])
