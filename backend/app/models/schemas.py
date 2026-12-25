from typing import Any

from pydantic import BaseModel, Field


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


class ObjectiveGroundingSourceInput(BaseModel):
    """One selected LearningUnit range; mirrors ``GroundingSelection``.

    The material is re-resolved under the write lock, so this is a selection
    request, never a claim about current content.
    """

    documentId: str = Field(min_length=1, max_length=200)
    contentRevisionId: str = Field(min_length=1, max_length=200)
    learningUnitId: str = Field(min_length=1, max_length=200)
    chunkIds: list[str] = Field(min_length=1, max_length=64)


class CreateObjectiveRequest(BaseModel):
    """Aligned with ``goal_objective_service.prepare_objective``.

    ``sources`` may be empty: a zero-material Objective is a definition, not a
    degraded material scope. Shape and rules stay in the service; this
    model only refuses an obviously empty or oversized request before it gets
    there.
    """

    actionText: str = Field(min_length=1, max_length=200)
    contentText: str = Field(min_length=1, max_length=4000)
    # Omitting it seals the app's one delivery contract
    # (``retrieval_contract.APP_CONDITION``); supplying it is validated there.
    condition: dict[str, Any] | None = None
    criterion: dict[str, Any]
    constructFamily: str = Field(default="retrieval_access", min_length=1, max_length=80)
    sources: list[ObjectiveGroundingSourceInput] = Field(default_factory=list, max_length=32)


class CreateInstrumentRequest(BaseModel):
    """One Instrument for one exact sealed ObjectiveVersion.

    ``learningUnitId`` is null for a material-free Objective; a material
    Objective must name the bound LearningUnit it delivers.
    """

    learningUnitId: str | None = Field(default=None, min_length=1, max_length=200)
    maxQuestions: int = Field(default=1, ge=1, le=10)


class ObjectiveInstrumentQuestion(BaseModel):
    """Pre-submission delivery: no answer, explanation or source locator."""

    id: str
    objectiveVersionId: str
    learningUnitId: str | None
    type: str
    interactionMode: str
    stem: str
    options: list[QuizOptionResponse]
    difficulty: str | None


class ObjectiveInstrumentResponse(BaseModel):
    objectiveVersionId: str
    generated: int
    questions: list[ObjectiveInstrumentQuestion]


class EvidenceLedgerResponse(BaseModel):
    """The owning service defines each record's fields; this only names the collection."""

    objectiveVersionId: str
    records: list[dict[str, Any]]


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
