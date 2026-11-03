export type DocumentStatus = 'processing' | 'ready'

export type CurrentDocumentResponse = {
  id: string
  title: string
  fileName?: string
  totalPages: number
  parsedPages: number
  chunkCount: number
  status: DocumentStatus
}

export type SourceResponse = {
  id: string
  documentTitle: string
  page: number
  section?: string
  excerpt: string
}

export type QaMockResponse = {
  question: string
  answer: string
  citationIds: string[]
}

export type QuizOption = {
  key: 'A' | 'B' | 'C' | 'D'
  text: string
}

export type QuizResponse = {
  id: string
  title: string
  description: string
  progressText: string
  question: string
  options: QuizOption[]
  selectedOption?: QuizOption['key']
  correctAnswer: QuizOption['key']
  sourceIds: string[]
}

export type WrongQuestionListItemResponse = {
  id: string
  question: string
  userAnswer: QuizOption['key']
  correctAnswer: QuizOption['key']
}

export type WrongQuestionDetailResponse = {
  id: string
  question: string
  options: QuizOption[]
  userAnswer: QuizOption['key']
  correctAnswer: QuizOption['key']
  explanation: string
  reviewSuggestion: string
  relatedPoints: string[]
  sourceIds: string[]
}

export type RetrievalProviderOption = {
  id: string
  label: string
}

export type SettingsResponse = {
  deepseek: {
    apiBaseUrl: string
    apiKey: string
    defaultModel: string
    highQualityModel: string
    thinkingMode: boolean
  }
  retrieval: {
    currentMode: string
    advancedRetrieval: {
      advancedExpandedByDefault: boolean
      semanticRetrievalEnabled: boolean
      provider: string
      providerOptions: RetrievalProviderOption[]
      apiBaseUrl: string
      apiKey: string
      modelName: string
      topK: number
      chunkSize: number
      chunkOverlap: number
    }
  }
  documentSettings: {
    storagePath: string
    localIndexPath: string
    autoExtractMetadata: boolean
  }
}

export type QAViewData = {
  question: string
  answerTitle: string
  answerLead: string
  answerHighlight: string
  answerDetails: string[]
  citations: string[]
}

export type AnswerCitation = {
  pageNumber: number
  chunkId: string
  quote: string
}

export type AskDocumentQuestionResponse = {
  documentId: string
  question: string
  answer: string
  citations: AnswerCitation[]
  status: 'answered' | 'no_context'
  errorMessage: string | null
}

export type DocumentListItem = {
  id: string
  title: string
  fileName: string
  pageCount: number
  chunkCount: number
  status: string
  createdAt: string
}

export type DocumentListResponse = {
  documents: DocumentListItem[]
  total: number
}

export type DocumentDetailResponse = {
  id: string
  title: string
  fileName: string
  pageCount: number
  chunkCount: number
  status: string
  createdAt: string
}

export type UploadDocumentResponse = {
  documentId: string | null
  title: string
  fileName: string
  status: string
  pageCount: number
  chunkCount: number
  errorMessage: string | null
}

export type LearningUnitSourceRef = {
  page: number
  excerpt: string
  chunkId: string
}

export type SelfAssessment = 'MATCHES_REFERENCE' | 'PARTIALLY_MATCHES' | 'DOES_NOT_MATCH' | 'UNSURE'

export interface GenerationProvenance {
  provider?: string
  baseUrl?: string
  modelId?: string
  modelVersion?: string | null
  promptVersion?: string
  generatorVersion?: string
  generatedAt?: string
  generationTaskId?: string
  latencyMs?: number
  tokenUsage?: Record<string, unknown> | null
  cost?: number | null
}

export interface RecallQuestion {
  questionId: string
  documentId: string
  learningUnitId: string
  contentRevisionId: string
  instrumentSnapshotId: string
  generationPath: 'source_bound_recall_v1' | 'grounded_ai_learning_v1'
  generationProvenance?: GenerationProvenance
  stem: string
  interactionMode: 'text'
}

export interface LearningRecord {
  attemptId: string
  questionId: string
  documentId: string
  learningUnitId: string
  contentRevisionId: string | null
  instrumentSnapshotId: string | null
  stem: string
  rawAnswer: string
  answerPayload: Record<string, unknown>
  answerSubmittedAt: string
  activity: string
  systemEvaluation: { result: string; scorer: { identity: string | null; version: string | null } | null; scorerRan: boolean | null; limitations: string[] }
  generationPath: string
  referenceReading: ReadingResponse | null
  frozenReference: string | null
  explanation?: string
  generationProvenance?: GenerationProvenance
  referenceSourceRefs: Array<{ chunkId: string; page: number; excerpt: string }>
  selfAssessments: Array<{ id: number; selfAssessment: SelfAssessment; selfCheckedAt: string }>
  selfAssessment: SelfAssessment | null
  selfCheckedAt: string | null
  reviewTaskId: string | null
  sourceAttemptId: string | null
  limitations: string[]
}

export interface LearningHistory {
  documentId: string
  attempts: Array<Pick<LearningRecord, 'attemptId' | 'questionId' | 'learningUnitId' | 'contentRevisionId' | 'answerSubmittedAt' | 'activity' | 'selfAssessment' | 'reviewTaskId' | 'generationPath'>>
}

export type ReadingResponse = {
  documentId: string
  learningUnitId: string
  contentRevisionId: string | null
  documentTitle: string
  unitTitle: string
  status: 'RESOLVED' | 'PAGE_SCOPE' | 'UNLOCATABLE'
  limitations: string[]
  blocks: {
    id: string
    text: string
    section: string | null
    chunkIds: string[]
    locationType: 'logical' | 'page' | 'slide'
    number?: number | null
    sources: {
      quote: string
      locator: {
        format: 'markdown' | 'docx'
        lines1BasedHalfOpen?: [number, number]
        bodyChildOrdinal?: number
        rowOrdinal?: number
        cellOrdinal?: number
        paragraphOrdinal?: number
      }
    }[]
  }[]
}

export type LearningUnitResponse = {
  id: string
  documentId: string
  title: string
  summary: string
  keyPoints: string[]
  difficulties: string[]
  sourceRefs: LearningUnitSourceRef[]
  status: string
}

export type LearningUnitListResponse = {
  documentId: string
  units: LearningUnitResponse[]
  total: number
}

export type GenerateLearningUnitsResponse = {
  documentId: string
  generated: number
  units: LearningUnitResponse[]
}

export type ReprocessDocumentResponse = {
  documentId: string
  chunksCount: number
  learningUnitsCount: number
  learningUnitTitles: string[]
  deletedCounts: Record<string, number>
  retainedCounts?: Record<string, number>
  contentRevisionId?: string
  warning: string | null
}

export type QuestionSourceRef = {
  page: number
  excerpt: string
  chunkId: string
}

export type QuestionOption = {
  key: string
  text: string
}

export type QuestionInteractionMode = 'text'

export type QuestionEvaluation = {
  rubric?: string
  difficultyLevel?: string
  expectedEvidenceChunkIds?: string[]
  [key: string]: unknown
}

export type QuestionResponse = {
  id: string
  learningUnitId: string
  type: string
  interactionMode: QuestionInteractionMode
  stem: string
  options: QuestionOption[]
  difficulty: string | null
}

export type QuestionListResponse = {
  learningUnitId: string
  questions: QuestionResponse[]
  total: number
}

export type GenerateQuestionsResponse = {
  learningUnitId: string
  generated: number
  questions: QuestionResponse[]
}

export type AnswerPayload = {
  text?: string
}

export type AnswerEvaluation = {
  interactionMode?: string
  matchedAnswers?: string[]
  expectedAnswers?: string[]
  extraAnswers?: string[]
  missingAnswers?: string[]
  matchRatio?: number
  rubric?: string
  [key: string]: unknown
}

export type ObservationMetadata = {
  observationKind: 'performance' | 'skip' | 'self_report' | 'unknown'
  instrumentSnapshotId: string
  criterionApplicable: boolean | null
  scorerRan: boolean | null
  performanceResult: 'correct' | 'partial' | 'wrong' | null
  provenance: string
  legacyReconstruction: boolean
}

export type AnswerSubmitResponse = {
  observation?: ObservationMetadata
  attemptId: string
  result: 'correct' | 'partial' | 'wrong' | 'unknown'
  missingPoints: string[]
  errorReason: string
  weaknessItemId: string | null
  evaluation: AnswerEvaluation
  explanation: string
  sourceRefs: QuestionSourceRef[]
}

export type NextPracticeQuestionResponse = {
  learningUnitId: string
  question: QuestionResponse | null
  selectionReason: 'unseen' | 'retry_wrong' | 'retry_unobserved' | 'completed_review' | 'empty'
  answeredCount: number
  total: number
}

export type WeaknessItemSourceRef = {
  page: number
  excerpt: string
  chunkId: string
}

export type WeaknessItemResponse = {
  id: string
  documentId: string
  learningUnitId: string
  questionId: string
  attemptId: string
  concept: string
  missingPoint: string
  errorReason: string
  sourceRefs: WeaknessItemSourceRef[]
  reviewStatus: string
}

export type WeaknessItemListResponse = {
  documentId: string
  items: WeaknessItemResponse[]
  total: number
}

export type ReviewTaskStatus = 'pending' | 'in_progress' | 'awaiting_validation' | 'validated'

/** The subset a recall review can report (it never starts or completes one). */
export type ActiveReviewTaskStatus = Extract<ReviewTaskStatus, 'in_progress' | 'awaiting_validation'>

export type ReviewTaskResponse = {
  id: string
  weaknessItemId: string
  documentId: string
  learningUnitId: string
  learningUnitTitle: string
  questionId: string
  questionStem: string
  sourceAttemptId: string
  actionType: 'review_learning_unit'
  status: ReviewTaskStatus
  concept: string
  missingPoint: string
  errorReason: string
  sourceRefs: WeaknessItemSourceRef[]
  createdAt: string
  startedAt: string | null
  actionCompletedAt: string | null
  validationAttemptId: string | null
  validationCount: number
  validationResult: AnswerSubmitResponse['result'] | null
  validatedAt: string | null
  validationFeedback?: ReviewValidationFeedback | null
}

export type ReviewValidationFeedback = {
  result: AnswerSubmitResponse['result']
  missingPoints: string[]
  errorReason: string
  explanation: string
  sourceRefs: WeaknessItemSourceRef[]
  createdAt: string
}

export type ReviewTaskListResponse = {
  documentId: string
  tasks: ReviewTaskResponse[]
  total: number
}

export type ReviewValidationQuestion = {
  reviewTaskId: string
  questionId: string
  learningUnitId: string
  type: string
  interactionMode: QuestionInteractionMode
  stem: string
  options: QuestionOption[]
  difficulty: string | null
}

export type ReviewValidationResponse = {
  observation?: ObservationMetadata
  reviewTaskId: string
  attemptId: string
  result: AnswerSubmitResponse['result']
  missingPoints: string[]
  errorReason: string
  explanation?: string
  sourceRefs?: WeaknessItemSourceRef[]
  taskStatus: ReviewTaskStatus
  validationCount: number
  validatedAt: string | null
  replayed: boolean
  historical?: boolean
}
