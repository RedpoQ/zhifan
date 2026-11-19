from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


class CurrentDocumentResponse(BaseModel):
    id: str
    title: str
    totalPages: int
    parsedPages: int
    chunkCount: int
    status: str


class SourceResponse(BaseModel):
    id: str
    documentTitle: str
    page: int
    section: str | None = None
    excerpt: str


class QuizOptionResponse(BaseModel):
    key: str
    text: str


class WrongQuestionListItemResponse(BaseModel):
    id: str
    question: str
    userAnswer: str
    correctAnswer: str


class WrongQuestionDetailResponse(BaseModel):
    id: str
    question: str
    options: list[QuizOptionResponse]
    userAnswer: str
    correctAnswer: str
    explanation: str
    reviewSuggestion: str
    relatedPoints: list[str]
    sourceIds: list[str]
