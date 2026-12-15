"""Closed option-set criterion (``app.models.choice_criterion``).

These tests hold the *model* contract only: which questions form a usable closed
option set, and what one selection means. They deliberately contain no HTTP and
no artifact code - the end-to-end submission path is
``test_artifact_choice_binding.py``.
"""

from __future__ import annotations

import json

import pytest

from app.models.choice_criterion import (
    CRITERION_IDENTITY,
    EXTRA_ONLY_POINT,
    MISSING_AND_EXTRA_POINT,
    MISSING_ONLY_POINT,
    OPTION_MISMATCH_POINT,
    OPTION_MISMATCH_REASON,
    choice_criterion,
    choice_instrument,
    display_verdict_texts,
    instrument_from_metadata,
    instrument_metadata,
    judge_choice_selection,
)

OPTIONS = [
    {"key": "A", "text": "概念 A 是一种理论框架"},
    {"key": "B", "text": "概念 B 与概念 A 有重要区别"},
    {"key": "C", "text": "原文完全没有提到的内容"},
]


def _question(
    *,
    question_type: str = "multiple_choice",
    options: list[dict[str, str]] | None = OPTIONS,
    correct: list[str] | None = None,
    stem: str = "根据原文，这段材料确实包含的内容包括。",
) -> dict[str, object]:
    return {
        "type": question_type,
        "stem": stem,
        "answer": "；".join(
            option["text"] for option in (options or OPTIONS) if option["key"] in (correct or ["A", "B"])
        ),
        "options_json": json.dumps(options if options is not None else OPTIONS, ensure_ascii=False),
        "correct_answers_json": json.dumps(correct if correct is not None else ["A", "B"]),
    }


def _keys(criterion) -> set[str]:
    return set(criterion.correct_keys)


# ---------------------------------------------------------------------------
# Which questions are a closed option set
# ---------------------------------------------------------------------------


def test_a_multi_select_question_exposes_options_without_the_answer() -> None:
    instrument = choice_instrument(_question())
    assert instrument is not None
    assert instrument.allows_multiple is True
    assert [option.key for option in instrument.options] == ["A", "B", "C"]
    metadata = instrument_metadata(instrument)
    assert set(metadata) == {"interactionMode", "options"}
    # The instrument is the pre-submission shape: it must not carry correctness.
    assert "correct" not in json.dumps(metadata).lower()
    assert instrument_from_metadata(metadata) == instrument


def test_ordinary_choice_types_are_closed_sets_and_text_questions_are_not() -> None:
    assert choice_criterion(_question(question_type="single_choice", correct=["A"])) is not None
    assert choice_criterion(_question(question_type="judgment", correct=["A"])) is not None
    assert choice_criterion(_question(question_type="evidence_tracing", correct=["A"])) is not None
    assert choice_criterion(_question(question_type="concept_recall", correct=["A"])) is None
    assert choice_criterion(_question(question_type="understanding", correct=["A"])) is None


@pytest.mark.parametrize(
    ("question", "why"),
    [
        (_question(options=[]), "no declared options"),
        (_question(options=[OPTIONS[0]]), "a single option is not a choice"),
        (
            _question(options=[OPTIONS[0], {"key": "A", "text": "重复 key"}]),
            "duplicate keys",
        ),
        (
            _question(options=[OPTIONS[0], {"key": "B", "text": OPTIONS[0]["text"]}]),
            "duplicate texts are ambiguous",
        ),
        (_question(options=[OPTIONS[0], {"key": "", "text": "空 key"}]), "blank key"),
        (_question(options=[OPTIONS[0], {"key": "B", "text": "  "}]), "blank text"),
        (_question(correct=["Z"]), "correct key is not a declared option"),
        (_question(question_type="single_choice", correct=["Z"]), "unresolvable single choice"),
    ],
)
def test_a_malformed_option_list_is_not_an_instrument(question, why: str) -> None:
    assert choice_instrument(question) is None, why
    assert choice_criterion(question) is None, why


@pytest.mark.parametrize(
    ("question", "why"),
    [
        (_question(correct=[]), "no correct answer"),
        (_question(question_type="single_choice"), "single choice with two correct"),
        (_question(correct=["A", "B", "C"]), "every option correct cannot discriminate"),
    ],
)
def test_an_option_set_without_a_usable_answer_has_no_criterion(question, why: str) -> None:
    # The options are readable (a card could show them), but no verdict can be
    # derived from them, so no criterion is created.
    assert choice_instrument(question) is not None, why
    assert choice_criterion(question) is None, why


def test_malformed_metadata_is_rejected_instead_of_trusted() -> None:
    assert instrument_from_metadata(None) is None
    assert instrument_from_metadata({"interactionMode": "text", "options": OPTIONS}) is None
    assert instrument_from_metadata({"interactionMode": "multiple_choice"}) is None
    assert instrument_from_metadata(
        {"interactionMode": "multiple_choice", "options": [{"key": "A", "text": "x"}]}
    ) is None
    assert instrument_from_metadata(
        {"interactionMode": "multiple_choice", "options": [{"key": "A", "text": "x"}, {"key": "A", "text": "y"}]}
    ) is None


# ---------------------------------------------------------------------------
# What a selection verdict means
# ---------------------------------------------------------------------------


def test_selecting_exactly_the_correct_keys_is_correct_in_any_order() -> None:
    criterion = choice_criterion(_question())
    assert criterion is not None
    assert _keys(criterion) == {"A", "B"}

    verdict = judge_choice_selection(criterion, ["B", "A"])
    assert verdict.result == "correct"
    assert verdict.missing_points == ()
    assert verdict.error_reason == ""
    assert verdict.evaluation == {
        "interactionMode": "multiple_choice",
        "criterion": CRITERION_IDENTITY,
        "criterionVersion": 1,
        "selectedCount": 2,
        "matchedCount": 2,
        "missingCount": 0,
        "extraCount": 0,
        "matchRatio": 1.0,
    }


def test_a_selection_missing_a_correct_option_is_wrong_without_quoting_it() -> None:
    criterion = choice_criterion(_question())
    assert criterion is not None
    verdict = judge_choice_selection(criterion, ["A"])
    assert verdict.result == "wrong"
    assert verdict.missing_points == (MISSING_ONLY_POINT,)
    assert verdict.evaluation["missingCount"] == 1
    assert verdict.evaluation["extraCount"] == 0
    assert "B" not in verdict.missing_points[0]
    assert verdict.missing_points[0] != MISSING_ONLY_POINT.replace("漏选", "错选")


def test_a_selection_with_an_extra_option_is_wrong_without_quoting_it() -> None:
    criterion = choice_criterion(_question())
    assert criterion is not None
    verdict = judge_choice_selection(criterion, ["A", "B", "C"])
    assert verdict.result == "wrong"
    assert verdict.missing_points == (EXTRA_ONLY_POINT,)
    assert verdict.evaluation["extraCount"] == 1
    assert OPTIONS[2]["text"] not in verdict.missing_points[0]


def test_a_single_select_question_judges_its_one_key() -> None:
    criterion = choice_criterion(_question(question_type="single_choice", correct=["B"]))
    assert criterion is not None
    assert judge_choice_selection(criterion, ["B"]).result == "correct"
    assert judge_choice_selection(criterion, ["A"]).result == "wrong"


def test_a_selection_outside_the_declared_options_is_a_caller_defect() -> None:
    criterion = choice_criterion(_question())
    assert criterion is not None
    for selection in ([], ["Z"], ["A", "Z"]):
        with pytest.raises(ValueError):
            judge_choice_selection(criterion, selection)


@pytest.mark.parametrize("question_type", ["single_choice", "judgment"])
def test_a_wrong_single_select_selection_is_an_option_mismatch(question_type: str) -> None:
    criterion = choice_criterion(_question(question_type=question_type, correct=["B"]))
    assert criterion is not None

    verdict = judge_choice_selection(criterion, ["A"])

    assert verdict.result == "wrong"
    assert verdict.missing_points == (OPTION_MISMATCH_POINT,)
    assert verdict.error_reason == OPTION_MISMATCH_REASON
    assert "漏选" not in verdict.missing_points[0]
    assert "漏选" not in verdict.error_reason


def test_multi_select_keeps_missing_extra_and_both_wording() -> None:
    criterion = choice_criterion(_question())
    assert criterion is not None

    missing_only = judge_choice_selection(criterion, ["A"])
    extra_only = judge_choice_selection(criterion, ["A", "B", "C"])
    both = judge_choice_selection(criterion, ["A", "C"])

    assert missing_only.missing_points == (MISSING_ONLY_POINT,)
    assert extra_only.missing_points == (EXTRA_ONLY_POINT,)
    assert both.missing_points == (MISSING_AND_EXTRA_POINT,)
    assert "漏选" in both.missing_points[0]


def test_historical_single_select_text_is_read_as_mismatch_without_rewriting_storage() -> None:
    single = _question(question_type="single_choice", correct=["B"])
    multi = _question()
    legacy_points = [MISSING_AND_EXTRA_POINT]
    legacy_reason = "所选选项与本题的正确选项集合不一致。"

    points, reason = display_verdict_texts(
        single, missing_points=legacy_points, error_reason=legacy_reason
    )
    assert points == (OPTION_MISMATCH_POINT,)
    assert reason == OPTION_MISMATCH_REASON
    # The projection returns new strings; the historical input is untouched.
    assert legacy_points == [MISSING_AND_EXTRA_POINT]

    multi_points, multi_reason = display_verdict_texts(
        multi, missing_points=legacy_points, error_reason=legacy_reason
    )
    assert multi_points == tuple(legacy_points)
    assert multi_reason == legacy_reason


def test_insufficient_evidence_for_historical_choice_text_reports_only_mismatch() -> None:
    points, reason = display_verdict_texts(
        None,
        missing_points=[MISSING_AND_EXTRA_POINT],
        error_reason="所选选项与本题的正确选项集合不一致。",
    )
    assert points == (OPTION_MISMATCH_POINT,)
    assert reason == OPTION_MISMATCH_REASON

    # A non-choice sentence (such as a hint-dependency weakness) is not rewritten.
    hint_points, hint_reason = display_verdict_texts(
        _question(question_type="single_choice", correct=["B"]),
        missing_points=["这道题是在看过提示后作答的。"],
        error_reason="作答前使用了提示。",
    )
    assert hint_points == ("这道题是在看过提示后作答的。",)
    assert hint_reason == "作答前使用了提示。"
