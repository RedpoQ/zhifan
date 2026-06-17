"""question_service 规则法生成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from app.services.llm_client import DeepSeekClient, NotConfiguredLLMClient
from app.services.question_llm_service import QuestionLLMResult

from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services import question_service
from app.services.question_service import (
    _rephrase_as_question,
    _generate_questions_for_learning_unit_result,
    generate_questions_for_learning_unit,
    save_questions,
)
from app.storage import database, init_database, insert_chunks, insert_document
from app.storage.repositories import insert_question, list_questions


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_with_learning_units(db_path: Path) -> str:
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

    units = generate_learning_units_for_document(doc_id, db_path=db_path, chunks_per_unit=2)
    save_learning_units(doc_id, units, db_path=db_path)
    return units[0].id


def test_rephrase_as_question_with_definition() -> None:
    q = _rephrase_as_question("内在认知负荷来自知识元素的相互依赖关系")
    assert "请回忆" in q
    assert "?" in q or "？" in q


def test_rephrase_as_question_generic() -> None:
    q = _rephrase_as_question("主动提问比被动浏览更容易暴露理解漏洞")
    assert "请回忆" in q


def test_generate_questions_for_learning_unit(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    assert len(questions) >= 1
    assert questions[0].type == "回忆题"
    assert questions[0].stem
    assert questions[0].answer
    assert questions[0].explanation


def test_generate_questions_nonexistent_unit(db: Path) -> None:
    questions = generate_questions_for_learning_unit("nonexistent", db_path=db)
    assert questions == []


def test_generate_questions_result_uses_llm_candidates_when_generated(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)

    class FakeGeneratedClient:
        def answer_with_context(self, *, question: str, context: str) -> str:
            return json.dumps(
                {
                    "questions": [
                        {
                            "question": "这个说法是否正确？",
                            "answer": "正确，因为概念 A 是某种特定的理论框架。",
                            "question_type": "judgement",
                            "source_refs": [
                                {"page": 1, "excerpt": "概念 A 是指某种特定的理论框架。", "chunkId": "doc-001-chunk-0001"}
                            ],
                        }
                    ]
                },
                ensure_ascii=False,
            )

    result = _generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db,
        llm_client=FakeGeneratedClient(),
    )

    assert result.strategy == "llm_generated"
    assert result.llm_status == "generated"
    assert len(result.questions) == 1
    assert result.questions[0].type == "judgment"
    assert result.questions[0].stem == "这个说法是否正确？"
    assert result.questions[0].answer == "正确，因为概念 A 是某种特定的理论框架。"


def test_generate_questions_public_function_still_returns_list(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)

    questions = generate_questions_for_learning_unit(unit_id, db_path=db)

    assert isinstance(questions, list)
    assert len(questions) >= 1


@pytest.mark.parametrize(
    ("llm_result", "expected_strategy"),
    [
        (QuestionLLMResult(candidates=[], status="no_context", error_message="没有上下文"), "fallback_no_context"),
        (QuestionLLMResult(candidates=[], status="llm_failed", error_message="调用失败"), "fallback_llm_failed"),
        (QuestionLLMResult(candidates=[], status="parse_failed", error_message="解析失败"), "fallback_parse_failed"),
        (QuestionLLMResult(candidates=[], status="generated", error_message=None), "fallback_empty_candidates"),
    ],
)
def test_generate_questions_result_falls_back_with_observable_strategy(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    llm_result: QuestionLLMResult,
    expected_strategy: str,
) -> None:
    unit_id = _seed_with_learning_units(db)

    monkeypatch.setattr(
        question_service,
        "generate_question_candidates_with_llm",
        lambda **_: llm_result,
    )

    result = _generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db,
        llm_client=object(),  # type: ignore[arg-type]
    )

    assert result.strategy == expected_strategy
    assert len(result.questions) >= 1
    assert result.questions[0].type == "回忆题"


def test_generate_questions_result_falls_back_when_llm_not_configured(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)

    result = _generate_questions_for_learning_unit_result(
        unit_id,
        db_path=db,
        llm_client=NotConfiguredLLMClient(),
    )

    assert result.strategy == "fallback_not_configured"
    assert len(result.questions) >= 1
    assert result.questions[0].type == "回忆题"


@pytest.mark.parametrize("raw_value", ["false", "0", "off", "no"])
def test_create_question_llm_client_returns_not_configured_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
    raw_value: str,
) -> None:
    monkeypatch.setenv("ZHIFAN_LLM_ENABLED", raw_value)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    client = question_service.create_question_llm_client()

    assert isinstance(client, NotConfiguredLLMClient)


def test_create_question_llm_client_returns_not_configured_when_key_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_LLM_ENABLED", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    client = question_service.create_question_llm_client()

    assert isinstance(client, NotConfiguredLLMClient)


def test_create_question_llm_client_returns_deepseek_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "true")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("DEEPSEEK_MAX_TOKENS", raising=False)
    monkeypatch.delenv("DEEPSEEK_TEMPERATURE", raising=False)

    client = question_service.create_question_llm_client()

    assert isinstance(client, DeepSeekClient)


def test_generate_questions_result_falls_back_when_llm_disabled_by_env(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unit_id = _seed_with_learning_units(db)
    monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    result = _generate_questions_for_learning_unit_result(unit_id, db_path=db)

    assert result.strategy == "fallback_not_configured"
    assert len(result.questions) >= 1


def test_generate_questions_result_falls_back_when_key_missing_by_env(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unit_id = _seed_with_learning_units(db)
    monkeypatch.delenv("ZHIFAN_LLM_ENABLED", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    result = _generate_questions_for_learning_unit_result(unit_id, db_path=db)

    assert result.strategy == "fallback_not_configured"
    assert len(result.questions) >= 1


def test_save_questions(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    save_questions(questions, db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)
    assert len(rows) >= 1
    assert rows[0]["stem"] == questions[0].stem
    assert rows[0]["type"] == "concept_recall"


def test_save_questions_normalizes_legacy_type_before_write(db: Path) -> None:
    unit_id = _seed_with_learning_units(db)
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    questions[0].type = "judgement"

    save_questions(questions, db_path=db)

    with database.get_connection(db) as conn:
        rows = list_questions(conn, unit_id)

    assert rows[0]["type"] == "judgment"


@pytest.mark.parametrize(
    ("legacy_type", "canonical_type"),
    [
        ("回忆题", "concept_recall"),
        ("judgement", "judgment"),
        ("multiple_choice", "single_choice"),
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
