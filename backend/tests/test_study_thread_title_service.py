from __future__ import annotations

from app.services import study_thread_title_service
from app.services.llm_client import LLMClientError


class StubClient:
    def answer_with_context(self, *, question, context, budget, system=None):
        return '{"title":"Python"}'


def test_compresses_learning_problem_to_a_short_title(monkeypatch):
    monkeypatch.setattr(
        study_thread_title_service.model_access,
        "require_client",
        lambda: (StubClient(), "stub"),
    )

    assert study_thread_title_service.compress_learning_title("我想学 Python") == "Python"


def test_reports_model_call_failure(monkeypatch):
    class FailedClient(StubClient):
        def answer_with_context(self, **kwargs):
            raise LLMClientError("provider down")

    monkeypatch.setattr(
        study_thread_title_service.model_access,
        "require_client",
        lambda: (FailedClient(), "stub"),
    )

    try:
        study_thread_title_service.compress_learning_title("我想学 Python")
    except study_thread_title_service.LearningTitleError as exc:
        assert exc.code == "MODEL_CALL_FAILED"
    else:
        raise AssertionError("model failures must be explicit")


def test_rejects_empty_model_title(monkeypatch):
    class EmptyClient(StubClient):
        def answer_with_context(self, **kwargs):
            return '{"title":""}'

    monkeypatch.setattr(
        study_thread_title_service.model_access,
        "require_client",
        lambda: (EmptyClient(), "stub"),
    )

    try:
        study_thread_title_service.compress_learning_title("我想学 Python")
    except study_thread_title_service.LearningTitleError as exc:
        assert exc.code == "INVALID_MODEL_RESPONSE"
    else:
        raise AssertionError("empty model title must fail")
