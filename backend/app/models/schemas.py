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


class QaMockResponse(BaseModel):
    question: str
    answer: str
    citationIds: list[str]


class QuizOptionResponse(BaseModel):
    key: str
    text: str


class QuizMockResponse(BaseModel):
    id: str
    title: str
    description: str
    progressText: str
    question: str
    options: list[QuizOptionResponse]
    selectedOption: str | None = None
    correctAnswer: str
    sourceIds: list[str]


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


class RetrievalProviderOptionResponse(BaseModel):
    id: str
    label: str


class DeepseekSettingsResponse(BaseModel):
    apiBaseUrl: str
    apiKey: str
    defaultModel: str
    highQualityModel: str
    thinkingMode: bool


class AdvancedRetrievalResponse(BaseModel):
    advancedExpandedByDefault: bool
    semanticRetrievalEnabled: bool
    provider: str
    providerOptions: list[RetrievalProviderOptionResponse]
    apiBaseUrl: str
    apiKey: str
    modelName: str
    topK: int
    chunkSize: int
    chunkOverlap: int


class RetrievalSettingsResponse(BaseModel):
    currentMode: str
    advancedRetrieval: AdvancedRetrievalResponse


class DocumentSettingsResponse(BaseModel):
    storagePath: str
    localIndexPath: str
    autoExtractMetadata: bool


class SettingsMockResponse(BaseModel):
    deepseek: DeepseekSettingsResponse
    retrieval: RetrievalSettingsResponse
    documentSettings: DocumentSettingsResponse
