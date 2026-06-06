from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_get_current_document() -> None:
    response = client.get("/api/documents/current")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == "doc-001"
    assert payload["status"] == "processing"


def test_get_sources_mock() -> None:
    response = client.get("/api/sources/mock")

    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    assert len(payload) >= 1


def test_get_qa_mock() -> None:
    response = client.get("/api/qa/mock")

    assert response.status_code == 200
    assert "question" in response.json()


def test_get_quiz_mock() -> None:
    response = client.get("/api/quiz/mock")

    assert response.status_code == 200
    assert response.json()["id"] == "quiz-001"


def test_get_wrong_questions_mock() -> None:
    response = client.get("/api/wrong-questions/mock")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_get_wrong_question_detail() -> None:
    response = client.get("/api/wrong-questions/mock-001")

    assert response.status_code == 200
    assert "reviewSuggestion" in response.json()


def test_get_settings_mock() -> None:
    response = client.get("/api/settings/mock")

    assert response.status_code == 200
    payload = response.json()
    assert payload["deepseek"]["apiKey"] == ""
