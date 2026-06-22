from app.services.question_types import normalize_question_type, question_type_label


def test_chinese_recall_variants_map_to_concept_recall() -> None:
    assert normalize_question_type("回忆题") == "concept_recall"
    assert normalize_question_type("基础回忆题") == "concept_recall"
    assert normalize_question_type("短答题") == "concept_recall"


def test_recall_english_variants_map_to_concept_recall() -> None:
    assert normalize_question_type("short-answer") == "concept_recall"
    assert normalize_question_type("short answer") == "concept_recall"
    assert normalize_question_type("recall") == "concept_recall"


def test_judgment_variants_map_to_canonical_judgment() -> None:
    assert normalize_question_type("judgement") == "judgment"
    assert normalize_question_type("judgment") == "judgment"
    assert normalize_question_type("true_false") == "judgment"


def test_single_choice_variants_map_to_canonical_single_choice() -> None:
    assert normalize_question_type("multiple_choice") == "multiple_choice"
    assert normalize_question_type("choice") == "single_choice"
    assert normalize_question_type("单选题") == "single_choice"


def test_unknown_value_falls_back_to_concept_recall() -> None:
    assert normalize_question_type("essay_like") == "concept_recall"


def test_none_and_blank_fall_back_to_concept_recall() -> None:
    assert normalize_question_type(None) == "concept_recall"
    assert normalize_question_type("") == "concept_recall"
    assert normalize_question_type("   ") == "concept_recall"


def test_normalization_handles_case_spacing_and_separator_variants() -> None:
    assert normalize_question_type("  SHORT_ANSWER ") == "concept_recall"
    assert normalize_question_type("Multiple-Choice") == "multiple_choice"
    assert normalize_question_type("Judgement") == "judgment"


def test_question_type_label_uses_safe_fallback() -> None:
    assert question_type_label("single_choice") == "单选题"
    assert question_type_label("unknown") == "回忆题"
