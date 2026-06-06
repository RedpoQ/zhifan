from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_get_current_document() -> None:
    response = client.get("/api/documents/current")

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "id": "doc-001",
        "title": "深度学习导论.pdf",
        "totalPages": 64,
        "parsedPages": 12,
        "chunkCount": 48,
        "status": "processing",
    }


def test_get_sources_mock() -> None:
    response = client.get("/api/sources/mock")

    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    assert len(payload) >= 1
    assert payload[0]["id"] == "source-001"
    assert payload[0]["documentTitle"].endswith(".pdf")
    assert "page" in payload[0]
    assert "excerpt" in payload[0]


def test_get_qa_mock() -> None:
    response = client.get("/api/qa/mock")

    assert response.status_code == 200
    payload = response.json()
    assert payload["question"]
    assert payload["answer"]
    assert payload["citationIds"] == ["source-001", "source-002"]


def test_get_quiz_mock() -> None:
    response = client.get("/api/quiz/mock")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == "quiz-001"
    assert payload["progressText"] == "第 1 / 5 题"
    assert len(payload["options"]) == 4
    assert payload["sourceIds"] == ["source-quiz-001"]


def test_get_wrong_questions_mock() -> None:
    response = client.get("/api/wrong-questions/mock")

    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    assert payload == [
        {
            "id": "wrong-001",
            "question": "在设计系统架构时，微服务相比单体应用的主要优势是什么？",
            "userAnswer": "A",
            "correctAnswer": "B",
        }
    ]


def test_get_wrong_question_detail() -> None:
    response = client.get("/api/wrong-questions/wrong-001")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == "wrong-001"
    assert payload["userAnswer"] == "A"
    assert payload["correctAnswer"] == "B"
    assert len(payload["options"]) == 4
    assert payload["sourceIds"] == ["source-review-001"]
    assert "reviewSuggestion" in payload


def test_get_settings_mock() -> None:
    response = client.get("/api/settings/mock")

    assert response.status_code == 200
    payload = response.json()
    assert payload["deepseek"]["apiKey"] == ""
    assert payload["deepseek"]["highQualityModel"] == "deepseek-v4-pro"
    assert payload["retrieval"]["currentMode"] == "本地关键词检索"
    assert payload["retrieval"]["advancedRetrieval"]["advancedExpandedByDefault"] is False
    assert payload["documentSettings"]["autoExtractMetadata"] is True
