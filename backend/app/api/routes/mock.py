from fastapi import APIRouter

from app.models.schemas import (
    CurrentDocumentResponse,
    QaMockResponse,
    QuizMockResponse,
    SettingsMockResponse,
    SourceResponse,
    WrongQuestionDetailResponse,
    WrongQuestionListItemResponse,
)
from app.services.mock_data import (
    CURRENT_DOCUMENT,
    QA_MOCK,
    QUIZ_MOCK,
    SETTINGS_MOCK,
    SOURCES,
    WRONG_QUESTION_DETAIL,
    WRONG_QUESTION_LIST,
)

router = APIRouter()


@router.get("/documents/current", response_model=CurrentDocumentResponse)
def get_current_document() -> CurrentDocumentResponse:
    return CURRENT_DOCUMENT


@router.get("/sources/mock", response_model=list[SourceResponse])
def get_mock_sources() -> list[SourceResponse]:
    return SOURCES


@router.get("/qa/mock", response_model=QaMockResponse)
def get_mock_qa() -> QaMockResponse:
    return QA_MOCK


@router.get("/quiz/mock", response_model=QuizMockResponse)
def get_mock_quiz() -> QuizMockResponse:
    return QUIZ_MOCK


@router.get("/wrong-questions/mock", response_model=list[WrongQuestionListItemResponse])
def get_mock_wrong_questions() -> list[WrongQuestionListItemResponse]:
    return WRONG_QUESTION_LIST


@router.get("/wrong-questions/{wrong_question_id}", response_model=WrongQuestionDetailResponse)
def get_mock_wrong_question_detail(wrong_question_id: str) -> WrongQuestionDetailResponse:
    _ = wrong_question_id
    return WRONG_QUESTION_DETAIL


@router.get("/settings/mock", response_model=SettingsMockResponse)
def get_mock_settings() -> SettingsMockResponse:
    return SETTINGS_MOCK
