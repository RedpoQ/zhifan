from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.question_service import (
    _shuffled_choice_options,
    generate_questions_for_learning_unit,
    save_questions,
)
from app.services.question_types import normalize_question_type, question_type_label
from app.storage import database, init_database, insert_chunks, insert_document, insert_learning_unit

client = TestClient(app)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


@pytest.fixture(autouse=True)
def _patch_default_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)


def _seed_unit(db_path: Path, document_id: str = "doc-multi") -> str:
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    unit_id = f"{document_id}-unit-001"
    source_refs = [
        {
            "page": 1,
            "excerpt": "概念 A 是一种用于组织学习材料的理论框架，适合先判断再应用。",
            "chunkId": f"{document_id}-chunk-0001",
        }
    ]
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="多题型测试文档",
            file_name="multi.pdf",
            file_path="/tmp/multi.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": (
                        "概念 A 是一种用于组织学习材料的理论框架。"
                        "概念 B 是常见干扰项。"
                        "学习者需要判断概念说法、识别正确选项、组合多个特征，"
                        "并能在新场景中应用概念 A。"
                    ),
                    "token_count": 80,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="概念 A 的判断与应用",
            summary="围绕概念 A 进行判断、选择、理解、应用和依据追溯训练。",
            key_points_json=json.dumps(
                [
                    "概念 A 是一种用于组织学习材料的理论框架",
                    "概念 A 需要和常见干扰项概念 B 区分",
                    "概念 A 可以迁移到新学习场景中使用",
                ],
                ensure_ascii=False,
            ),
            difficulties_json=json.dumps(["容易把概念 A 和概念 B 混淆"], ensure_ascii=False),
            source_refs_json=json.dumps(source_refs, ensure_ascii=False),
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()
    return unit_id


def test_init_database_creates_multi_question_columns(db: Path) -> None:
    with database.get_connection(db) as conn:
        question_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(questions);").fetchall()
        }
        attempt_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(answer_attempts);").fetchall()
        }

    assert {
        "interaction_mode",
        "options_json",
        "correct_answers_json",
        "distractors_json",
        "evaluation_json",
    }.issubset(question_columns)
    assert {"interaction_mode", "answer_payload_json", "evaluation_json"}.issubset(attempt_columns)


def test_question_type_normalization_supports_p15_p2_types() -> None:
    assert normalize_question_type("multiple_choice") == "multiple_choice"
    assert normalize_question_type("多选题") == "multiple_choice"
    assert normalize_question_type("evidence_tracing") == "evidence_tracing"
    assert normalize_question_type("依据追溯题") == "evidence_tracing"
    assert question_type_label("multiple_choice") == "多选题"
    assert question_type_label("evidence_tracing") == "依据追溯题"


def test_rule_generation_creates_real_multi_question_metadata(db: Path) -> None:
    unit_id = _seed_unit(db)

    questions = generate_questions_for_learning_unit(unit_id, db_path=db, max_questions=6)

    assert [question.type for question in questions] == [
        "judgment",
        "single_choice",
        "multiple_choice",
        "understanding",
        "application",
        "evidence_tracing",
    ]
    judgment_question = next(question for question in questions if question.type == "judgment")
    assert judgment_question.interaction_mode == "text"
    assert judgment_question.options == []
    assert judgment_question.correct_answers == ["正确"]
    assert judgment_question.stem.startswith("命题：")
    assert "请只输入“正确”或“错误”" in judgment_question.stem
    assert {question.interaction_mode for question in questions} == {
        "single_choice",
        "multiple_choice",
        "text",
        "evidence_tracing",
    }
    choice_question = next(question for question in questions if question.type == "single_choice")
    assert len(choice_question.options) >= 3
    assert len(choice_question.correct_answers) == 1
    assert set(choice_question.correct_answers).issubset(
        {option["key"] for option in choice_question.options}
    )
    assert choice_question.distractors
    assert choice_question.evaluation["rubric"]
    assert "learnerSafeOptions" not in choice_question.evaluation
    forbidden_choice_language = re.compile(r"选择|哪一项|哪些说法|请选择|选项")
    assert all(not forbidden_choice_language.search(question.stem) for question in questions)


def test_choice_shuffle_can_place_the_correct_answer_in_different_positions() -> None:
    class KeepOrder:
        def shuffle(self, values: list[object]) -> None:
            return None

    class ReverseOrder:
        def shuffle(self, values: list[object]) -> None:
            values.reverse()

    option_specs = [("正确内容", True), ("中性选项一", False), ("中性选项二", False)]
    _, first_correct, _ = _shuffled_choice_options(option_specs, randomizer=KeepOrder())
    _, last_correct, _ = _shuffled_choice_options(option_specs, randomizer=ReverseOrder())

    assert first_correct == ["A"]
    assert last_correct == ["C"]


def test_questions_api_returns_learner_safe_multi_question_fields() -> None:
    unit_id = _seed_unit(database.get_default_database_path(), "doc-api-multi")

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 200
    body = response.json()
    assert body["generated"] == 6
    assert [question["type"] for question in body["questions"]] == [
        "judgment",
        "single_choice",
        "multiple_choice",
        "understanding",
        "application",
        "evidence_tracing",
    ]
    expected_fields = {
        "id",
        "learningUnitId",
        "type",
        "interactionMode",
        "stem",
        "options",
        "difficulty",
    }
    assert all(set(question) == expected_fields for question in body["questions"])
    assert all(question["interactionMode"] == "text" for question in body["questions"])
    assert all(question["options"] == [] for question in body["questions"])
    forbidden_choice_language = re.compile(r"选择|哪一项|哪些说法|请选择|选项")
    assert all(not forbidden_choice_language.search(question["stem"]) for question in body["questions"])

    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    next_question = client.get(f"/api/learning-units/{unit_id}/practice/next")
    assert listed.status_code == 200 and next_question.status_code == 200
    assert all(
        not forbidden_choice_language.search(question["stem"])
        for question in listed.json()["questions"]
    )
    assert not forbidden_choice_language.search(next_question.json()["question"]["stem"])


def test_structured_choice_key_injection_cannot_be_correct_but_text_answer_can() -> None:
    unit_id = _seed_unit(database.get_default_database_path(), "doc-answer-payload")
    questions = generate_questions_for_learning_unit(
        unit_id,
        db_path=database.get_default_database_path(),
        max_questions=6,
    )
    save_questions(questions, db_path=database.get_default_database_path())
    single_choice = next(question for question in questions if question.type == "single_choice")

    injected = client.post(
        f"/api/questions/{single_choice.id}/answer",
        json={"answerPayload": {"selectedOptionKeys": single_choice.correct_answers}},
    )

    assert injected.status_code == 200
    assert injected.json()["result"] == "unknown"

    response = client.post(
        f"/api/questions/{single_choice.id}/answer",
        json={"answer": single_choice.answer},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "correct"
    assert body["evaluation"]["interactionMode"] == "text"

    with database.get_connection(database.get_default_database_path()) as conn:
        row = conn.execute(
            "SELECT * FROM answer_attempts WHERE id = ?;",
            (body["attemptId"],),
        ).fetchone()

    assert row["interaction_mode"] == "single_choice"
    assert json.loads(row["answer_payload_json"]) == {}
    assert json.loads(row["evaluation_json"])["interactionMode"] == "text"


def test_evidence_tracing_ignores_option_key_payload_and_records_unanswered_attempt() -> None:
    unit_id = _seed_unit(database.get_default_database_path(), "doc-evidence-payload")
    questions = generate_questions_for_learning_unit(
        unit_id,
        db_path=database.get_default_database_path(),
        max_questions=6,
    )
    save_questions(questions, db_path=database.get_default_database_path())
    evidence_question = next(question for question in questions if question.type == "evidence_tracing")

    response = client.post(
        f"/api/questions/{evidence_question.id}/answer",
        json={"answerPayload": {"selectedEvidenceKeys": ["A"]}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "unknown"
    assert body["evaluation"]["interactionMode"] == "text"

    with database.get_connection(database.get_default_database_path()) as conn:
        row = conn.execute(
            "SELECT * FROM answer_attempts WHERE id = ?;",
            (body["attemptId"],),
        ).fetchone()

    assert row["interaction_mode"] == "evidence_tracing"
    assert json.loads(row["answer_payload_json"]) == {"selectedEvidenceKeys": ["A"]}
    assert json.loads(row["evaluation_json"])["matchedAnswers"] == []


def test_every_question_type_ignores_structured_injection_but_accepts_correct_text() -> None:
    unit_id = _seed_unit(database.get_default_database_path(), "doc-all-text-answers")
    questions = generate_questions_for_learning_unit(
        unit_id,
        db_path=database.get_default_database_path(),
        max_questions=6,
    )
    save_questions(questions, db_path=database.get_default_database_path())

    injected_payload = {
        "selectedOptionKeys": ["A"],
        "selectedEvidenceKeys": ["A"],
        "selectedChunkIds": ["chunk-1"],
        "judgment": True,
    }
    for question in questions:
        injected = client.post(
            f"/api/questions/{question.id}/answer",
            json={"answerPayload": injected_payload},
        )
        assert injected.status_code == 200
        assert injected.json()["result"] != "correct"

        correct_text = question.answer
        option_texts = [
            option["text"]
            for option in question.options
            if option.get("key") in question.correct_answers
        ]
        if option_texts:
            correct_text = "\n".join(option_texts)
        text_answer = client.post(
            f"/api/questions/{question.id}/answer",
            json={"answer": correct_text, "answerPayload": {"text": correct_text}},
        )
        assert text_answer.status_code == 200
        assert text_answer.json()["result"] == "correct", question.type


def test_next_question_endpoint_uses_attempt_records_to_prioritize_unseen_then_wrong() -> None:
    unit_id = _seed_unit(database.get_default_database_path(), "doc-next")
    questions = generate_questions_for_learning_unit(
        unit_id,
        db_path=database.get_default_database_path(),
        max_questions=6,
    )
    save_questions(questions, db_path=database.get_default_database_path())

    first = client.get(f"/api/learning-units/{unit_id}/practice/next")
    assert first.status_code == 200
    first_question = first.json()["question"]
    assert first_question["id"] == questions[0].id

    wrong_response = client.post(
        f"/api/questions/{questions[0].id}/answer",
        json={"answerPayload": {"judgment": False, "selectedOptionKeys": ["A"]}},
    )
    assert wrong_response.status_code == 200
    assert wrong_response.json()["result"] == "unknown"

    second = client.get(f"/api/learning-units/{unit_id}/practice/next")
    assert second.status_code == 200
    assert second.json()["question"]["id"] == questions[1].id
    assert second.json()["selectionReason"] == "unseen"

    for question in questions[1:]:
        client.post(
            f"/api/questions/{question.id}/answer",
            json={"answer": question.answer},
        )

    retry = client.get(f"/api/learning-units/{unit_id}/practice/next")
    assert retry.status_code == 200
    assert retry.json()["question"]["id"] == questions[0].id
    assert retry.json()["selectionReason"] == "retry_wrong"
