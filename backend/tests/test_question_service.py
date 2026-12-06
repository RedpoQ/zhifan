"""question_service 生成与候选校验测试。

规则机械题已删除：没有模型时生成必须明确失败（见 ``test_generate_questions_requires_a_model``），
因此这里用 ``model_support`` 的 stub 客户端代表"模型可用"，其余用例测的都是候选校验与持久化。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from app.services.question_llm_service import QuestionLLMResult

from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services import question_service
from app.services.model_access import ModelUnavailable
from app.services.question_service import (
    GeneratedQuestion,
    generate_questions_for_learning_unit,
    generate_questions_for_learning_unit_result,
    save_questions,
)
from tests.model_support import use_stub_model
from app.storage import database, init_database, insert_chunks, insert_document
from app.storage.repositories import insert_answer_attempt, insert_question, list_questions
from app.models.question_delivery import (
    LearnerTextContractError,
    learner_delivery,
    require_learner_text_contract,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_with_learning_units(
    db_path: Path,
    *,
    chunks_per_unit: int = 2,
) -> str:
    """Seed a document with chunks and generate learning units, return first unit id."""
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    doc_id = "doc-001"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=doc_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{doc_id}-chunk-0001",
                    "document_id": doc_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
                {
                    "id": f"{doc_id}-chunk-0002",
                    "document_id": doc_id,
                    "page_start": 2,
                    "page_end": 2,
                    "section": "",
                    "content": "第二章 应用。在实际场景中应用概念。然而并非所有情况都适用。",
                    "token_count": 30,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(
        doc_id,
        db_path=db_path,
        chunks_per_unit=chunks_per_unit,
    )
    save_learning_units(doc_id, units, db_path=db_path)
    return units[0].id


_CHUNK1_ID = "doc-001-chunk-0001"
_CHUNK2_ID = "doc-001-chunk-0002"
_CHUNK1_EVIDENCE = "概念 A 是指某种特定的理论框架。"


class _JsonLLMClient:
    def __init__(self, payloads: list[object]) -> None:
        self.payloads = payloads

    def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
        return json.dumps({"questions": self.payloads}, ensure_ascii=False)


def _run_llm_payloads(
    db_path: Path,
    unit_id: str,
    payloads: list[object],
    *,
    max_questions: int = 6,
) -> object:
    return generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db_path,
        max_questions=max_questions,
        llm_client=_JsonLLMClient(payloads),  # type: ignore[arg-type]
    )


def _stored_text_question(
    question_id: str,
    unit_id: str,
    *,
    answer: str = "概念 A 是一种特定的理论框架。",
    correct_answers: list[str] | None = None,
    options: list[dict] | None = None,
    question_type: str = "concept_recall",
) -> GeneratedQuestion:
    return GeneratedQuestion(
        id=question_id,
        learning_unit_id=unit_id,
        type=question_type,
        interaction_mode="text",
        stem="请说明概念 A 的定义。",
        answer=answer,
        explanation="概念 A 的解析。",
        source_refs=[],
        options=options or [],
        correct_answers=correct_answers if correct_answers is not None else [answer],
    )


def test_generate_questions_requires_a_model(db: Path) -> None:
    """No model -> an explicit refusal, not a batch of locally invented questions."""

    unit_id = _seed_with_learning_units(db)

    with pytest.raises(ModelUnavailable) as failure:
        generate_questions_for_learning_unit(unit_id, db_path=db)

    assert failure.value.reason == "no_profile"
    assert failure.value.body()["code"] == "MODEL_NOT_CONFIGURED"


def test_generate_questions_with_a_model_returns_candidates(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_stub_model(monkeypatch)
    unit_id = _seed_with_learning_units(db)

    questions = generate_questions_for_learning_unit(unit_id, db_path=db)

    assert len(questions) == 1
    assert questions[0].type == "concept_recall"
    assert questions[0].generation_path == "llm_generated"
    require_learner_text_contract(question_service._serialized_question_values(questions[0]))


def test_generate_questions_nonexistent_unit(db: Path) -> None:
    questions = generate_questions_for_learning_unit("nonexistent", db_path=db)
    assert questions == []


def test_generate_questions_result_uses_llm_candidates_when_generated(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)

    class FakeGeneratedClient:
        def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
            return json.dumps(
                {
                    "questions": [
                        {
                            "question": "命题：概念 A 是某种特定的理论框架。请只输入“正确”或“错误”。",
                            "answer": "正确",
                            "question_type": "judgment",
                            "options": [
                                {"key": "true", "text": "正确"},
                                {"key": "false", "text": "错误"},
                            ],
                            "correct_answers": ["true"],
                            "source_refs": [
                                {"page": 1, "excerpt": "概念 A 是指某种特定的理论框架。", "chunkId": "doc-001-chunk-0001"}
                            ],
                        }
                    ]
                },
                ensure_ascii=False,
            )

    result = generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db,
        llm_client=FakeGeneratedClient(),
    )

    assert result.strategy == "llm_generated"
    assert result.llm_status == "generated"
    assert len(result.questions) == 1
    assert result.questions[0].type == "judgment"
    assert result.questions[0].stem == "命题：概念 A 是某种特定的理论框架。请只输入“正确”或“错误”。"
    assert not re.search(r"选择|哪一项|哪些说法|请选择|选项", result.questions[0].stem)
    assert result.questions[0].answer == "正确"


def test_llm_valid_candidate_with_current_learning_unit_evidence_passes(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(
        db,
        unit_id,
        [
            {
                "question": "请说明概念 A 的定义。",
                "question_type": "concept_recall",
                "options": [],
                "correct_answers": [_CHUNK1_EVIDENCE],
                "source_refs": [
                    {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
                ],
            }
        ],
    )

    assert result.strategy == "llm_generated"
    assert len(result.questions) == 1
    assert result.questions[0].source_refs == [
        {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
    ]


def test_llm_opaque_text_answer_is_rejected_before_persistence(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(db, unit_id, [{
        "question": "请说明概念 A 的定义。",
        "question_type": "concept_recall",
        "options": [],
        "correct_answers": ["A"],
        "source_refs": [
            {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
        ],
    }])

    assert result.strategy == "llm_rejected"
    assert result.questions == []
    save_questions(result.questions, db_path=db)
    with database.get_connection(db) as conn:
        assert list_questions(conn, unit_id) == []


@pytest.mark.parametrize(
    "candidate",
    [
        {
            "question": "请说明概念 A 的定义。",
            "question_type": "single_choice",
            "options": [
                {"key": "A", "text": "A"},
                {"key": "B", "text": "概念 A 是一种特定的理论框架。"},
            ],
            "correct_answers": ["A"],
            "source_refs": [
                {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
            ],
        },
    ],
)
def test_llm_opaque_answer_or_option_is_rejected(db: Path, candidate: dict) -> None:
    unit_id = _seed_with_learning_units(db)

    result = _run_llm_payloads(db, unit_id, [candidate])

    assert result.strategy == "llm_rejected"
    assert result.questions == []


def test_llm_mixed_candidates_keep_only_learner_deliverable_question(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    valid = {
        "question": "请说明概念 A 的定义。",
        "question_type": "concept_recall",
        "options": [],
        "correct_answers": ["概念 A 是一种特定的理论框架。"],
        "source_refs": [
            {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
        ],
    }
    invalid = {**valid, "correct_answers": ["A"]}

    result = _run_llm_payloads(db, unit_id, [invalid, valid])

    assert result.strategy == "llm_generated"
    assert len(result.questions) == 1
    assert result.questions[0].answer == valid["correct_answers"][0]


def test_valid_llm_questions_round_trip_all_supported_types(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    source_ref = {
        "page": 1,
        "excerpt": _CHUNK1_EVIDENCE,
        "chunkId": _CHUNK1_ID,
    }
    question = "请说明概念 A 的定义。"
    judgment_stem = "命题：概念 A 是某种特定的理论框架。请只输入“正确”或“错误”。"

    def candidate(
        question_type: str,
        correct_answers: list[str],
        *,
        options: list[dict] | None = None,
        stem: str = question,
    ) -> dict:
        return {
            "question": stem,
            "question_type": question_type,
            "options": options or [],
            "correct_answers": correct_answers,
            "source_refs": [source_ref],
        }

    candidates = [
        candidate("concept_recall", ["概念 A 是一种特定的理论框架。"]),
        candidate("understanding", ["概念 A 需要结合适用条件理解。"]),
        candidate("application", ["先识别材料中的概念，再判断适用条件。"]),
        candidate(
            "judgment",
            ["true"],
            stem=judgment_stem,
            options=[
                {"key": "true", "text": "正确"},
                {"key": "false", "text": "错误"},
            ],
        ),
        candidate(
            "single_choice",
            ["A"],
            options=[
                {"key": "A", "text": "概念 A 是一种特定的理论框架。"},
                {"key": "B", "text": "概念 A 只表示材料的页码。"},
            ],
        ),
        candidate(
            "multiple_choice",
            ["A", "C"],
            options=[
                {"key": "A", "text": "理解概念 A 时需要结合适用条件。"},
                {"key": "B", "text": "概念之间不需要比较使用条件。"},
                {"key": "C", "text": "概念 A 与概念 B 有重要区别。"},
            ],
        ),
        candidate(
            "evidence_tracing",
            ["A"],
            stem="请说明概念 A 的原文依据。",
            options=[
                {
                    "key": "A",
                    "text": _CHUNK1_EVIDENCE,
                    "chunkId": _CHUNK1_ID,
                    "page": 1,
                },
                {
                    "key": "B",
                    "text": "它与概念 B 有重要区别。",
                    "chunkId": _CHUNK1_ID,
                    "page": 1,
                },
            ],
        ),
    ]

    result = _run_llm_payloads(db, unit_id, candidates, max_questions=7)
    assert result.strategy == "llm_generated"
    assert [question.type for question in result.questions] == [
        "concept_recall",
        "understanding",
        "application",
        "judgment",
        "single_choice",
        "multiple_choice",
        "evidence_tracing",
    ]

    save_questions(result.questions, db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)
    assert len(rows) == 7
    expected_answers = {
        "concept_recall": "概念 A 是一种特定的理论框架。",
        "understanding": "概念 A 需要结合适用条件理解。",
        "application": "先识别材料中的概念，再判断适用条件。",
        "judgment": "正确",
        "single_choice": "概念 A 是一种特定的理论框架。",
        "multiple_choice": (
            "理解概念 A 时需要结合适用条件。\n"
            "概念 A 与概念 B 有重要区别。"
        ),
        "evidence_tracing": _CHUNK1_EVIDENCE,
    }
    for row in rows:
        contract = require_learner_text_contract(row)
        assert contract.stem == row["stem"]
        assert contract.standard_answer == expected_answers[row["type"]]
        assert learner_delivery(row) == ("text", [])


def test_llm_candidate_from_sibling_learning_unit_chunk_is_rejected(db: Path) -> None:
    unit_id = _seed_with_learning_units(db, chunks_per_unit=1)
    result = _run_llm_payloads(
        db,
        unit_id,
        [
            {
                "question": "请说明第二章应用内容的定义。",
                "question_type": "concept_recall",
                "options": [],
                "correct_answers": ["第二章应用内容"],
                "source_refs": [
                    {
                        "page": 2,
                        "excerpt": "第二章 应用。在实际场景中应用概念。然而并非所有情况都适用。",
                        "chunkId": _CHUNK2_ID,
                    }
                ],
            }
        ],
    )

    assert result.strategy == "llm_rejected"
    assert result.questions == []


def test_llm_candidate_with_unknown_chunk_id_is_rejected(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(
        db,
        unit_id,
        [
            {
                "question": "请说明概念 A 的定义。",
                "question_type": "concept_recall",
                "options": [],
                "correct_answers": [_CHUNK1_EVIDENCE],
                "source_refs": [
                    {
                        "page": 1,
                        "excerpt": _CHUNK1_EVIDENCE,
                        "chunkId": "doc-001-unknown-chunk",
                    }
                ],
            }
        ],
    )

    assert result.strategy == "llm_rejected"
    assert result.questions == []


@pytest.mark.parametrize(
    "contract_patch",
    [
        {"options": {"key": "A", "text": "不是 list"}, "correct_answers": ["A"]},
        {
            "options": [
                {"key": "A", "text": "概念 A 是一种理论框架。"},
                {"key": "B", "text": "概念 A 只表示页码。"},
            ],
            "correct_answers": ["missing"],
        },
    ],
)
def test_llm_malformed_options_or_correct_key_is_rejected(
    db: Path,
    contract_patch: dict,
) -> None:
    unit_id = _seed_with_learning_units(db)
    payload = {
        "question": "请说明概念 A 的定义。",
        "question_type": "single_choice",
        "source_refs": [
            {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
        ],
        **contract_patch,
    }

    result = _run_llm_payloads(db, unit_id, [payload])

    assert result.strategy == "llm_rejected"
    assert result.questions == []


def _evidence_candidate(*, correct_answers: list[str]) -> dict:
    return {
        "question": "请说明概念 A 的原文依据。",
        "question_type": "evidence_tracing",
        "options": [
            {
                "key": "A",
                "text": "它与概念 B 有重要区别。",
                "chunkId": _CHUNK1_ID,
                "page": 1,
            },
            {
                "key": "B",
                "text": _CHUNK1_EVIDENCE,
                "chunkId": _CHUNK1_ID,
                "page": 1,
            },
            {
                "key": "C",
                "text": "注意不要混淆两者。",
                "chunkId": _CHUNK1_ID,
                "page": 1,
            },
        ],
        "correct_answers": correct_answers,
        "source_refs": [
            {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
        ],
    }


def test_llm_evidence_without_trusted_correct_key_is_rejected(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(db, unit_id, [_evidence_candidate(correct_answers=["Z"])])

    assert result.strategy == "llm_rejected"
    assert result.questions == []


def test_llm_evidence_uses_explicit_nonfirst_correct_key_and_source(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(db, unit_id, [_evidence_candidate(correct_answers=["B"])])

    assert result.strategy == "llm_generated"
    assert len(result.questions) == 1
    question = result.questions[0]
    assert question.correct_answers == ["B"]
    assert question.answer == _CHUNK1_EVIDENCE
    assert question.options[1]["key"] == "B"
    assert question.source_refs == [
        {"page": 1, "excerpt": _CHUNK1_EVIDENCE, "chunkId": _CHUNK1_ID}
    ]


def test_non_dict_llm_item_is_preserved_then_rejected_downstream(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    result = _run_llm_payloads(db, unit_id, [None])

    assert result.strategy == "llm_rejected"
    assert result.questions == []


@pytest.mark.parametrize(
    ("llm_result", "expected_strategy"),
    [
        (QuestionLLMResult(candidates=[], status="no_context", error_message="没有上下文"), "llm_no_context"),
        (QuestionLLMResult(candidates=[], status="llm_failed", error_message="调用失败"), "llm_failed"),
        (QuestionLLMResult(candidates=[], status="parse_failed", error_message="解析失败"), "llm_parse_failed"),
        (QuestionLLMResult(candidates=[], status="generated", error_message=None), "llm_empty_candidates"),
    ],
)
def test_generate_questions_result_reports_an_empty_model_path(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    llm_result: QuestionLLMResult,
    expected_strategy: str,
) -> None:
    """A failed/empty model answer stays empty and names why; nothing is invented."""

    unit_id = _seed_with_learning_units(db)

    monkeypatch.setattr(
        question_service,
        "generate_question_candidates_with_llm",
        lambda **_: llm_result,
    )

    result = generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db,
        llm_client=object(),  # type: ignore[arg-type]
    )

    assert result.strategy == expected_strategy
    assert result.questions == []


def test_save_questions(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_stub_model(monkeypatch)
    unit_id = _seed_with_learning_units(db)
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    save_questions(questions, db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)
    assert len(rows) >= 1
    assert rows[0]["stem"] == questions[0].stem
    assert rows[0]["type"] == "concept_recall"


def test_save_questions_normalizes_legacy_type_before_write(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_stub_model(monkeypatch)
    unit_id = _seed_with_learning_units(db)
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    questions[0].type = "短答"

    save_questions(questions, db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)

    assert rows[0]["type"] == "concept_recall"
    require_learner_text_contract(rows[0])


def test_save_questions_preflights_entire_batch_without_changing_existing_state(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    unit_id = _seed_with_learning_units(db)
    existing = _stored_text_question("existing-question", unit_id)
    save_questions([existing], db_path=db)
    with database.get_connection(db) as conn:
        insert_answer_attempt(
            conn,
            id="existing-attempt",
            question_id=existing.id,
            user_answer=existing.answer,
            result="correct",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        conn.commit()

    valid = _stored_text_question("valid-pending", unit_id)
    partial_option_resolution = _stored_text_question(
        "invalid-partial-option-resolution",
        unit_id,
        answer="A meaningful visible answer",
        correct_answers=["A", "missing"],
        options=[{"key": "A", "text": "A meaningful visible answer"}],
    )
    with database.get_connection(db) as conn:
        existing_question_before = tuple(
            conn.execute(
                "SELECT * FROM questions WHERE id = ?;", (existing.id,)
            ).fetchone()
        )
        existing_attempt_before = tuple(
            conn.execute(
                "SELECT * FROM answer_attempts WHERE id = 'existing-attempt';"
            ).fetchone()
        )

    with monkeypatch.context() as patch:
        patch.setattr(
            question_service,
            "insert_question",
            lambda *_args, **_kwargs: pytest.fail(
                "invalid batch reached question insertion"
            ),
        )
        with pytest.raises(LearnerTextContractError):
            save_questions([valid, partial_option_resolution], db_path=db)

    with database.get_connection(db) as conn:
        question_rows = list_questions(conn, unit_id)
        existing_question_after = tuple(
            conn.execute(
                "SELECT * FROM questions WHERE id = ?;", (existing.id,)
            ).fetchone()
        )
        existing_attempt_after = tuple(
            conn.execute(
                "SELECT * FROM answer_attempts WHERE id = 'existing-attempt';"
            ).fetchone()
        )

    assert [row["id"] for row in question_rows] == [existing.id]
    assert existing_question_after == existing_question_before
    assert existing_attempt_after == existing_attempt_before

    after_preflight = _stored_text_question("after-preflight-failure", unit_id)
    save_questions([after_preflight], db_path=db)
    with database.get_connection(db) as conn:
        assert {row["id"] for row in list_questions(conn, unit_id)} == {
            existing.id,
            after_preflight.id,
        }


def test_save_questions_rolls_back_storage_failure_after_partial_inserts(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unit_id = _seed_with_learning_units(db)
    existing = _stored_text_question("existing-question", unit_id)
    save_questions([existing], db_path=db)
    first = _stored_text_question("rollback-first", unit_id)
    second = _stored_text_question("rollback-second", unit_id)
    insert_question_original = question_service.insert_question

    def insert_then_fail(conn: object, **values: object) -> None:
        insert_question_original(conn, **values)  # type: ignore[arg-type]
        if values["id"] == second.id:
            raise RuntimeError("forced insert failure")

    with monkeypatch.context() as patch:
        patch.setattr(question_service, "insert_question", insert_then_fail)
        with pytest.raises(RuntimeError, match="forced insert failure"):
            save_questions([first, second], db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)
    assert [row["id"] for row in rows] == [existing.id]

    after_rollback = _stored_text_question("after-rollback", unit_id)
    save_questions([after_rollback], db_path=db)
    with database.get_connection(db) as conn:
        assert {row["id"] for row in list_questions(conn, unit_id)} == {
            existing.id,
            after_rollback.id,
        }


@pytest.mark.parametrize(
    ("legacy_type", "canonical_type"),
    [
        ("回忆题", "concept_recall"),
        ("judgement", "judgment"),
        ("multiple_choice", "multiple_choice"),
        ("essay_like", "concept_recall"),
    ],
)
def test_insert_question_normalizes_type_at_repository_boundary(
    db: Path,
    legacy_type: str,
    canonical_type: str,
) -> None:
    from datetime import UTC, datetime

    unit_id = _seed_with_learning_units(db)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    with database.get_connection(db) as conn:
        insert_question(
            conn,
            id=f"{unit_id}-{canonical_type}",
            learning_unit_id=unit_id,
            type=legacy_type,
            stem="仓储层题型规范化测试",
            answer="标准答案",
            explanation="标准解析",
            source_refs_json=json.dumps(
                [{"page": 1, "excerpt": "测试引用", "chunkId": "repo-boundary-chunk-001"}],
                ensure_ascii=False,
            ),
            difficulty=None,
            created_at=timestamp,
        )
        conn.commit()
        rows = list_questions(conn, unit_id)

    inserted = next(row for row in rows if row["id"] == f"{unit_id}-{canonical_type}")
    assert inserted["type"] == canonical_type


# ========== 悬空代词检测测试 ==========

from app.services.question_service import _has_dangling_pronoun


def test_has_dangling_pronoun() -> None:
    """测试悬空代词检测。"""
    # 以悬空代词开头
    assert _has_dangling_pronoun("它要求学习者先在没有提示的情况下尝试提取知识") is True
    assert _has_dangling_pronoun("它的核心思想是主动回忆") is True
    assert _has_dangling_pronoun("这个概念很重要") is True
    assert _has_dangling_pronoun("该内容涉及多个方面") is True
    assert _has_dangling_pronoun("上述方法可以应用") is True
    assert _has_dangling_pronoun("本题答案是主动回忆") is True
    assert _has_dangling_pronoun("前面提到的概念") is True

    # 不以悬空代词开头
    assert _has_dangling_pronoun("主动回忆要求学习者先在没有提示的情况下尝试提取知识") is False
    assert _has_dangling_pronoun("哈希表的核心思想") is False
    assert _has_dangling_pronoun("学习方法的重要性") is False

    # 有先行词的代词（不在句首）
    assert _has_dangling_pronoun("主动回忆是一种学习方法，它要求学习者...") is False
