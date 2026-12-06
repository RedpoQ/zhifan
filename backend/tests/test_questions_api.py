"""Questions API 测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.question_llm_service import QuestionLLMResult
from app.services import model_access, question_service
from tests.model_support import JudgmentStubModel, unrestrict_model, use_stub_model
from app.storage import database, init_database, insert_chunks, insert_document
from app.storage.repositories import insert_question, list_questions

client = TestClient(app)

LEARNER_QUESTION_FIELDS = {
    "id",
    "learningUnitId",
    "type",
    "interactionMode",
    "stem",
    "options",
    "difficulty",
}


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the API shape, not about model availability.

    The judgment-first stub keeps the delivery assertions below unchanged; the
    tests that *are* about a missing model re-patch the same entry themselves.
    """

    use_stub_model(monkeypatch, JudgmentStubModel())


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    from app.storage import init_database as init_db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)


def _seed_with_units(document_id: str = "doc-001") -> str:
    """Seed document, chunks, generate learning units, return first unit id."""
    from app.services.learning_unit_service import (
        generate_learning_units_for_document,
        save_learning_units,
    )
    from datetime import UTC, datetime

    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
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
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    return units[0].id


def test_get_questions_empty() -> None:
    unit_id = _seed_with_units("doc-q-empty")
    response = client.get(f"/api/learning-units/{unit_id}/questions")
    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitId"] == unit_id
    assert body["questions"] == []
    assert body["total"] == 0


def test_get_questions_not_found() -> None:
    response = client.get("/api/learning-units/nonexistent/questions")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "LEARNING_UNIT_NOT_FOUND"


def test_generate_questions_success() -> None:
    unit_id = _seed_with_units("doc-q-gen")
    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitId"] == unit_id
    assert body["generated"] >= 1
    assert len(body["questions"]) >= 1

    q = body["questions"][0]
    assert set(q) == LEARNER_QUESTION_FIELDS
    assert q["id"]
    assert q["type"] == "judgment"
    assert q["stem"]
    assert "strategy" not in body
    assert "llmStatus" not in body
    assert "source" not in body
    assert "provider" not in body


def test_generate_questions_not_found() -> None:
    response = client.post("/api/learning-units/nonexistent/generate-questions")
    assert response.status_code == 404


def test_get_questions_after_generate() -> None:
    unit_id = _seed_with_units("doc-q-after")
    gen_response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert gen_response.status_code == 200

    get_response = client.get(f"/api/learning-units/{unit_id}/questions")
    assert get_response.status_code == 200
    body = get_response.json()
    assert body["total"] >= 1
    assert body["questions"][0]["stem"]
    assert body["questions"][0]["type"] == "judgment"


def test_all_practice_question_reads_use_the_learner_safe_whitelist() -> None:
    unit_id = _seed_with_units("doc-q-safe-reads")
    generated = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    next_question = client.get(f"/api/learning-units/{unit_id}/practice/next")

    assert generated.status_code == listed.status_code == next_question.status_code == 200
    for question in generated.json()["questions"] + listed.json()["questions"]:
        assert set(question) == LEARNER_QUESTION_FIELDS
        assert question["interactionMode"] == "text"
        assert question["options"] == []
    assert set(next_question.json()["question"]) == LEARNER_QUESTION_FIELDS
    assert next_question.json()["question"]["interactionMode"] == "text"
    assert next_question.json()["question"]["options"] == []
    serialized = "\n".join(
        [generated.text, listed.text, next_question.text]
    )
    for forbidden in ("answer", "correctAnswers", "distractors", "explanation", "evaluation", "sourceRefs"):
        assert f'"{forbidden}"' not in serialized


def test_judgment_delivery_is_answerable_by_visible_text_only() -> None:
    unit_id = _seed_with_units("doc-q-rule-judgment")
    generated = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert generated.status_code == 200
    question = next(
        item for item in generated.json()["questions"] if item["type"] == "judgment"
    )
    assert question["interactionMode"] == "text"
    assert question["options"] == []
    assert question["stem"].startswith("命题：")
    assert "请只输入“正确”或“错误”" in question["stem"]
    assert all(
        forbidden not in generated.text
        for forbidden in ("correctAnswers", "distractors", "explanation", "evaluation", "sourceRefs")
    )

    correct = client.post(
        f"/api/questions/{question['id']}/answer", json={"answer": "正确"}
    )
    wrong = client.post(
        f"/api/questions/{question['id']}/answer", json={"answer": "错误"}
    )
    empty = client.post(
        f"/api/questions/{question['id']}/answer", json={"answer": ""}
    )
    explanation = client.post(
        f"/api/questions/{question['id']}/answer",
        json={"answer": "正确，因为我认为这是一个合理的解释。"},
    )
    injected = client.post(
        f"/api/questions/{question['id']}/answer",
        json={"answerPayload": {"judgment": True, "selectedOptionKeys": ["true"]}},
    )

    assert correct.json()["result"] == "correct"
    assert wrong.json()["result"] == "wrong"
    assert empty.status_code == 422
    assert explanation.json()["result"] != "correct"
    assert injected.status_code == 422


def test_damaged_judgment_contract_fails_closed_without_hidden_answer_leakage() -> None:
    unit_id = _seed_with_units("doc-q-legacy-judgment")
    with database.get_connection(database.get_default_database_path()) as conn:
        insert_question(
            conn,
            id="legacy-judgment-options",
            learning_unit_id=unit_id,
            type="judgment",
            interaction_mode="judgment",
            stem="以下哪一项关于核心概念的说法正确？",
            answer="正确",
            explanation="历史解析",
            options_json='[{"key":"true","text":"正确"},{"key":"false","text":"错误"}]',
            correct_answers_json='["true"]',
            source_refs_json='[{"page":1,"excerpt":"不可提前返回的原文","chunkId":"legacy-hidden"}]',
            difficulty="L1",
            created_at="2026-07-30T00:00:00+00:00",
        )
        conn.commit()

    response = client.get(f"/api/learning-units/{unit_id}/questions")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"
    assert "不可提前返回" not in response.text


def test_damaged_selection_contract_fails_closed_on_every_pre_submit_path() -> None:
    unit_id = _seed_with_units("doc-q-unmarked-options")
    timestamp = "2026-07-26T00:00:00+00:00"
    with database.get_connection(database.get_default_database_path()) as conn:
        insert_question(
            conn,
            id="question-unmarked-options",
            learning_unit_id=unit_id,
            type="single_choice",
            interaction_mode="single_choice",
            stem="历史选择题",
            answer="A",
            explanation="历史解析",
            options_json=json.dumps([
                {"key": "A", "text": "核心概念包含完整定义和适用条件"},
                {"key": "B", "text": "历史干扰项"},
            ], ensure_ascii=False),
            correct_answers_json='["A"]',
            evaluation_json='{}',
            source_refs_json='[]',
            difficulty="L2",
            created_at=timestamp,
        )
        conn.commit()

    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    generated = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    next_question = client.get(f"/api/learning-units/{unit_id}/practice/next")

    for response in (listed, generated, next_question):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"

    injected = client.post(
        "/api/questions/question-unmarked-options/answer",
        json={"answerPayload": {"selectedOptionKeys": ["A"], "selectedChunkIds": ["A"]}},
    )
    assert injected.status_code == 409
    assert injected.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"

    text_answer = client.post(
        "/api/questions/question-unmarked-options/answer",
        json={"answer": "核心概念包含完整定义和适用条件"},
    )
    assert text_answer.status_code == 409
    assert text_answer.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"


def test_evidence_tracing_requires_independent_text_and_returns_feedback_only_after_submit() -> None:
    unit_id = _seed_with_units("doc-q-evidence-answer")
    question_id = "question-evidence-text"
    correct_evidence = "主动回忆要求学习者先尝试提取知识，再根据反馈修正理解"
    timestamp = "2026-07-26T00:00:00+00:00"
    with database.get_connection(database.get_default_database_path()) as conn:
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="evidence_tracing",
            interaction_mode="evidence_tracing",
            stem="请写出支持结论的原文依据。",
            answer="A",
            explanation="提交后可查看的解释",
            options_json=json.dumps([
                {"key": "A", "text": correct_evidence},
                {"key": "B", "text": "干扰依据"},
            ], ensure_ascii=False),
            correct_answers_json='["A"]',
            source_refs_json='[{"page":1,"excerpt":"提交后可查看的原文","chunkId":"chunk-safe"}]',
            difficulty="L3",
            created_at=timestamp,
        )
        conn.commit()

    pre_submit = client.get(f"/api/learning-units/{unit_id}/questions")
    evidence_question = next(question for question in pre_submit.json()["questions"] if question["id"] == question_id)
    assert set(evidence_question) == LEARNER_QUESTION_FIELDS
    assert evidence_question["interactionMode"] == "text"
    assert evidence_question["options"] == []
    assert correct_evidence not in pre_submit.text
    assert "提交后可查看" not in pre_submit.text

    empty = client.post(f"/api/questions/{question_id}/answer", json={})
    assert empty.status_code == 422

    injected = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answerPayload": {"selectedEvidenceKeys": ["A"], "selectedOptionKeys": ["A"]}},
    )
    assert injected.status_code == 422

    submitted = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": correct_evidence, "answerPayload": {"text": correct_evidence}},
    )
    assert submitted.status_code == 200
    body = submitted.json()
    assert body['result'] == 'unknown'
    assert body['evaluation'] == {}
    assert body['weaknessItemId'] is None
    assert body['observation']['scorerRan'] is False
    assert body["explanation"] == "提交后可查看的解释"
    assert body["sourceRefs"] == [{"page": 1, "excerpt": "提交后可查看的原文", "chunkId": "chunk-safe"}]


def test_generate_questions_uses_llm_candidates_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    unit_id = _seed_with_units("doc-q-llm-success")

    class FakeGeneratedClient:
        def __init__(self) -> None:
            self.calls = 0

        def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
            self.calls += 1
            return json.dumps(
                {
                    "questions": [
                        {
                            "question": "命题：概念 A 是某种特定的理论框架。请只输入“正确”或“错误”。",
                            "question_type": "judgment",
                            "options": [
                                {"key": "true", "text": "正确"},
                                {"key": "false", "text": "错误"},
                            ],
                            "correct_answers": ["true"],
                            "source_refs": [
                                {"page": 1, "excerpt": "概念 A 是指某种特定的理论框架。", "chunkId": "doc-q-llm-success-chunk-0001"}
                            ],
                        },
                        {
                            "question": "请用自己的话说明概念 A 的定义。",
                            "question_type": "multiple_choice",
                            "options": [
                                {"key": "A", "text": "概念 A 是一种特定的理论框架。"},
                                {"key": "B", "text": "概念 A 只表示材料的页码。"},
                            ],
                            "correct_answers": ["A"],
                            "source_refs": [
                                {"page": 1, "excerpt": "概念 A 是指某种特定的理论框架。", "chunkId": "doc-q-llm-success-chunk-0001"}
                            ],
                        },
                    ]
                },
                ensure_ascii=False,
            )

    client_stub = FakeGeneratedClient()
    monkeypatch.setattr(
        model_access, "require_client", lambda: (client_stub, "stub")
    )

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitId"] == unit_id
    assert body["generated"] == 2
    assert len(body["questions"]) == 2
    assert set(body["questions"][0].keys()) == LEARNER_QUESTION_FIELDS
    assert "strategy" not in body
    assert "llmStatus" not in body
    assert body["questions"][0]["type"] == "judgment"
    assert body["questions"][1]["type"] == "multiple_choice"
    assert client_stub.calls == 1


def test_generate_questions_rejects_invalid_llm_evidence_before_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unit_id = _seed_with_units("doc-q-llm-invalid-evidence")

    class InvalidEvidenceClient:
        def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
            return json.dumps(
                {
                    "questions": [
                        {
                            "question": "请说明概念 A 的定义。",
                            "question_type": "concept_recall",
                            "options": [],
                            "correct_answers": ["概念 A 是一种特定的理论框架。"],
                            "source_refs": [
                                {
                                    "page": 1,
                                    "excerpt": "概念 A 是指某种特定的理论框架。",
                                    "chunkId": "unknown-chunk",
                                }
                            ],
                        }
                    ]
                },
                ensure_ascii=False,
            )

    monkeypatch.setattr(
        model_access,
        "require_client",
        lambda: (InvalidEvidenceClient(), "stub"),
    )

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "CANDIDATES_REJECTED"

    stored = client.get(f"/api/learning-units/{unit_id}/questions")
    assert stored.status_code == 200
    assert stored.json()["total"] == 0
    assert stored.json()["questions"] == []


def test_generate_questions_rejects_opaque_answer_without_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = "doc-q-llm-opaque-answer"
    unit_id = _seed_with_units(document_id)
    answer_text = "A"

    class OpaqueAnswerClient:
        def answer_with_context(
        self, *, question: str, context: str, **kwargs: object
    ) -> str:
            return json.dumps(
                {
                    "questions": [
                        {
                            "question": "请说明概念 A 的定义。",
                            "question_type": "concept_recall",
                            "options": [],
                            "correct_answers": [answer_text],
                            "source_refs": [
                                {
                                    "page": 1,
                                    "excerpt": "概念 A 是指某种特定的理论框架。",
                                    "chunkId": f"{document_id}-chunk-0001",
                                }
                            ],
                        }
                    ]
                },
                ensure_ascii=False,
            )

    monkeypatch.setattr(
        model_access,
        "require_client",
        lambda: (OpaqueAnswerClient(), "stub"),
    )

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "CANDIDATES_REJECTED"
    with database.get_connection(database.get_default_database_path()) as conn:
        assert list_questions(conn, unit_id) == []

    answer_text = "概念 A 是一种特定的理论框架。"
    use_stub_model(monkeypatch)  # a model that answers well this time
    valid_response = client.post(
        f"/api/learning-units/{unit_id}/generate-questions"
    )
    assert valid_response.status_code == 200
    assert valid_response.json()["generated"] == 1
    reloaded = client.get(f"/api/learning-units/{unit_id}/questions")
    assert reloaded.status_code == 200
    assert reloaded.json()["total"] == 1


@pytest.mark.parametrize(
    "llm_result",
    [
        QuestionLLMResult(candidates=[], status="no_context", error_message="没有上下文"),
        QuestionLLMResult(candidates=[], status="llm_failed", error_message="调用失败"),
        QuestionLLMResult(candidates=[], status="parse_failed", error_message="解析失败"),
        QuestionLLMResult(
            candidates=[],
            status="truncated",
            error_message=(
                "回复在完成预算处被截断（finish_reason=length；max_tokens=8000；"
                "回复 1272 字符；解析停在 char 1268）。"
            ),
        ),
        QuestionLLMResult(candidates=[], status="generated", error_message=None),
    ],
)
def test_generate_questions_api_reports_llm_failure_without_writing(
    monkeypatch: pytest.MonkeyPatch,
    llm_result: object,
) -> None:
    unit_id = _seed_with_units("doc-q-llm-failure")

    monkeypatch.setattr(
        question_service,
        "generate_question_candidates_with_llm",
        lambda **_: llm_result,
    )

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["code"] == "LLM_FAILED"
    # #522: the cause reaches the caller. A truncated reply and a provider error
    # used to arrive as the same sentence, which left no way to tell them apart.
    reason = getattr(llm_result, "error_message", None)
    if reason:
        assert reason.strip().rstrip("。.；") in detail["message"]
    else:
        assert detail["message"] == "模型这次没有返回可用的题目；未保存任何题目，可以重试。"
    with database.get_connection(database.get_default_database_path()) as conn:
        assert list_questions(conn, unit_id) == []


def test_generate_questions_without_model_answers_guidance_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No model: explicit failure + the actionable entry, and the table is unchanged."""

    unit_id = _seed_with_units("doc-q-llm-not-configured")

    def _unavailable():
        raise model_access.ModelUnavailable("no_profile")

    monkeypatch.setattr(model_access, "require_client", _unavailable)

    with database.get_connection(database.get_default_database_path()) as conn:
        assert list_questions(conn, unit_id) == []

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail == {
        "code": "MODEL_NOT_CONFIGURED",
        "reason": "no_profile",
        "message": model_access.UNAVAILABLE_MESSAGE,
        "settingsPath": "/settings?tab=settings-learning",
    }
    with database.get_connection(database.get_default_database_path()) as conn:
        assert list_questions(conn, unit_id) == []


def test_generate_questions_api_reports_the_remote_model_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`ZHIFAN_LLM_ENABLED=0` is a switch, not a missing key: say so."""

    unit_id = _seed_with_units("doc-q-llm-disabled")
    unrestrict_model(monkeypatch)
    monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    response = client.post(f"/api/learning-units/{unit_id}/generate-questions")

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "MODEL_NOT_CONFIGURED"
    assert detail["reason"] == "ai_disabled"
    assert detail["message"] == model_access.DISABLED_MESSAGE
    with database.get_connection(database.get_default_database_path()) as conn:
        assert list_questions(conn, unit_id) == []


def _insert_legacy_question(unit_id: str, question_type: str, question_id: str) -> None:
    from datetime import UTC, datetime

    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        is_judgment = question_type in {"judgement", "judgment"}
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type=question_type,
            stem=(
                "命题：历史概念需要结合适用条件理解。请只输入“正确”或“错误”。"
                if is_judgment else "请说明历史题目"
            ),
            answer="正确" if is_judgment else "历史答案包含完整定义",
            explanation="历史解析",
            source_refs_json=json.dumps(
                [{"page": 1, "excerpt": "历史引用", "chunkId": "legacy-chunk-001"}],
                ensure_ascii=False,
            ),
            difficulty=None,
            created_at=timestamp,
        )
        conn.commit()


@pytest.mark.parametrize("evaluation_json", ['[]', '"legacy"', 'null', '42', 'true'])
def test_legacy_non_object_evaluation_remains_deliverable(evaluation_json: str) -> None:
    unit_id = _seed_with_units("doc-q-legacy-evaluation")
    question_id = f"{unit_id}-legacy-question"
    db_path = database.get_default_database_path()
    # Seed the historical persisted shape without today's snapshot constructor.
    with database.get_connection(db_path) as conn:
        conn.execute(
            """INSERT INTO questions
               (id, learning_unit_id, type, stem, answer, evaluation_json, created_at)
               VALUES (?, ?, 'concept_recall', '请说明历史题目',
                       '历史答案包含完整定义', ?, '2026-07-26T00:00:00+00:00')""",
            (question_id, unit_id, evaluation_json),
        )
        conn.commit()
    before = db_path.read_bytes()

    listed = client.get(f"/api/learning-units/{unit_id}/questions")
    next_question = client.get(f"/api/learning-units/{unit_id}/practice/next")

    assert listed.status_code == next_question.status_code == 200
    question = listed.json()["questions"][0]
    assert question["id"] == question_id
    assert question["stem"] == "请说明历史题目"
    assert question["interactionMode"] == "text"
    assert set(question) == LEARNER_QUESTION_FIELDS
    assert next_question.json()["question"] == question
    # Delivery must not repair old Questions, Attempts or Instrument Snapshots.
    assert db_path.read_bytes() == before


@pytest.mark.parametrize(
    ("legacy_type", "canonical_type"),
    [
        ("回忆题", "concept_recall"),
        ("judgement", "judgment"),
        ("multiple_choice", "multiple_choice"),
        ("essay_like", "concept_recall"),
    ],
)
def test_get_questions_normalizes_legacy_types(legacy_type: str, canonical_type: str) -> None:
    unit_id = _seed_with_units(f"doc-q-legacy-{canonical_type}")
    _insert_legacy_question(unit_id, legacy_type, f"{unit_id}-legacy-question")

    response = client.get(f"/api/learning-units/{unit_id}/questions")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["questions"][0]["type"] == canonical_type
