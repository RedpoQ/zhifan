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

/**
 * One material of a batch import. `status` says whether this request created it
 * (`created`) or found the same bytes already imported (`existing`, no copy).
 * `organization` says what the chapter step of the same request did, so a
 * chapter failure stays visible without hiding the material that did land.
 */
export type BatchImportItem = {
  fileName: string
  relativePath: string | null
  sourcePath: string | null
  documentId: string
  title: string
  status: 'created' | 'existing'
  chunkCount: number
  unitCount: number
  unitTitles: string[]
  organization: {
    status: 'organized' | 'skipped' | 'failed'
    code: string | null
    message: string | null
  }
}

export type BatchImportFailure = {
  fileName: string
  relativePath: string | null
  sourcePath: string | null
  code: string
  message: string
}

/** A partially failed batch is still a success response: both lists are real. */
export type BatchImportResponse = {
  imported: BatchImportItem[]
  failed: BatchImportFailure[]
  importedCount: number
  createdCount: number
  existingCount: number
  failedCount: number
  unitCount: number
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
  dueRecall?: true
  limitations: string[]
}

export type DueRecallSnapshot = {
  cardId: string
  expectedReviewDueAt: string
}

export interface LearningHistory {
  documentId: string
  attempts: Array<Pick<LearningRecord, 'attemptId' | 'questionId' | 'learningUnitId' | 'contentRevisionId' | 'answerSubmittedAt' | 'activity' | 'selfAssessment' | 'reviewTaskId' | 'generationPath'>>
}

/**
 * 一份正文的可读部分：`reading`（学习单元）与 `sectionReading`（资料自己的区间）共用。
 *
 * 两者都是**持久化原文**的读取结果，只是身份锚点不同：前者是学习单元，后者是资料
 * 结构中的一个区间（资料还没有教学组织时的正文入口，#387）。
 */
export type ReadingBody = {
  documentId: string
  contentRevisionId: string | null
  documentTitle: string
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

export type ReadingResponse = ReadingBody & {
  learningUnitId: string
  unitTitle: string
}

/**
 * 资料结构区间的正文（`GET /api/documents/{id}/reading?section=…`）。
 *
 * 不携带 `learningUnitId`：导入的资料还没有教学组织时也能读，读取本身不创建单元。
 */
export type SectionReadingResponse = ReadingBody & {
  sectionKey: string
  sectionTitle: string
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
  /**
   * 该章节第一个锚点所在的标题路径，由当前 chunk 行解析而来（标题路径只有一个所有者：
   * `chunks.section`）。章节的锚点已不存在时（例如已被取代的旧 revision）为 null。
   */
  sectionKey?: string | null
  dueCount?: number
  nextDueAt?: string | null
}

export type LearningUnitListResponse = {
  documentId: string
  units: LearningUnitResponse[]
  total: number
  hiddenCount?: number
  visibleTotal?: number
  includeHidden?: boolean
}

export type TeachingCoverageRange = {
  section: string
  title: string
  chunkIds: string[]
  unitIds: string[]
}

export type TeachingCoverageSection = {
  key: string
  title: string
  section: string
  chunkIds: string[]
  charCount: number
  pageStart: number
  pageEnd: number
  unitIds: string[]
}

/**
 * 「已组织区间 / 未组织区间」报告。覆盖率是报告项，不是准入门槛：只组织文档的一部分
 * 是合法结果，未覆盖的剩余部分会出现在 `unorganizedRanges`，不会被拒绝或自动补生成。
 */
export type TeachingCoverage = {
  documentId: string
  organizedRanges: TeachingCoverageRange[]
  unorganizedRanges: TeachingCoverageRange[]
  organizedChunkCount: number
  totalChunkCount: number
  sections: TeachingCoverageSection[]
}

export type TeachingOutlineResponse = TeachingCoverage

export type UnitsPolicyResponse = {
  /** 教学组织是否为按需的显式动作。关闭时保留旧的「导入即生成」行为。 */
  onDemand: boolean
}

export type GenerateLearningUnitsResponse = {
  documentId: string
  generated: number
  units: LearningUnitResponse[]
  hiddenCount?: number
  /** 本次请求真正新建的章节数；重复请求为 0（幂等）。 */
  created?: number
  coverage?: TeachingCoverage | null
}

export type HideLearningUnitResponse = {
  unitId: string
  documentId: string
  status: string
  changed: boolean
  hiddenAt?: string | null
}

export type MergeLearningUnitsResponse = {
  targetUnitId: string
  sourceUnitId: string
  documentId: string
  targetStatus: string
  sourceStatus: string
  mergedAt: string
  mergedSourceRefs: number
  summaryTruncated: boolean
  target: LearningUnitResponse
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
  observationKind: 'performance' | 'skip' | 'self_report' | 'unknown_declared' | 'unknown'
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

/* ------------------------------------------------------------------ *
 * Agent providers, prices and usage (frozen backend contract).
 *
 * The wire shapes are owned by `backend/app/api/agent.py` +
 * `services/agent/provider_service.py`; the settings screen only reads
 * them. No type here can carry a credential value: the backend answers a
 * mask (`credentialMasked`) or `null`, never the key or its reference.
 * ------------------------------------------------------------------ */

export type AgentProviderKind = 'api_key' | 'subscription'
export type AgentProviderProtocol = 'openai-compatible' | 'dsh-adapter'
export type AgentProviderAuthMode = 'api_key' | 'local_no_key' | 'custom'
export type AgentProviderAuthStatus =
  | 'ready'
  | 'ready_keyless_local'
  | 'missing_credential'
  | 'credential_unreadable'
  | 'disabled'

export type AgentProviderModel = {
  id: string
  name?: string
  maxTokens?: number | null
}

/**
 * Where a provider row came from. `legacy_migration` means the one-time import of
 * the old desktop `llm` section created it (migration 0026); the row behaves
 * like any other, but the source is worth saying out loud next to the key field.
 */
export type AgentProviderSource = 'user' | 'legacy_migration'

export type AgentProvider = {
  providerId: string
  name: string
  kind: AgentProviderKind
  protocol: AgentProviderProtocol
  baseUrl: string
  models: AgentProviderModel[]
  currentModelId: string | null
  /** A mask such as `••••••••`, or `null` when no credential is stored. */
  credentialMasked: string | null
  credentialConfigured: boolean
  authMode?: AgentProviderAuthMode
  authStatus?: AgentProviderAuthStatus
  credentialReadable?: boolean
  authentication_ready?: boolean
  /** `undefined` = server predates the field; treat as `user`. */
  source?: AgentProviderSource
  createdAt: string
  updatedAt: string
}

export type AgentProviderListResponse = {
  providers: AgentProvider[]
  /**
   * The provider a run without `profileId` would use, straight from
   * `GET /agent/providers`. `null` means the user has not chosen yet; the list
   * order is never a selection, so this is the only stored-selection fact the
   * settings screen reads.
   */
  activeProviderId?: string | null
}

/** `PUT /agent/active-provider` response — the single selection write entry. */
export type AgentActiveProviderResponse = {
  activeProviderId: string | null
}

/**
 * `apiKey` is the value the user just typed; omitting it keeps the stored
 * credential, `clearCredential: true` removes it. The settings form must never
 * read a key back or cache one — there is no response field for it.
 */
export type AgentProviderRequest = {
  name: string
  kind: AgentProviderKind
  protocol: AgentProviderProtocol
  baseUrl: string
  models: AgentProviderModel[]
  currentModelId?: string | null
  authMode?: AgentProviderAuthMode
  apiKey?: string
  clearCredential?: boolean
}

/**
 * `POST /agent/providers/probe`: a configuration the user typed but has not
 * saved. Nothing is stored, and the answer never contains the key (#413).
 */
export type AgentProviderDraftProbeRequest = {
  baseUrl: string
  name?: string
  protocol?: AgentProviderProtocol
  authMode?: AgentProviderAuthMode
  apiKey?: string
  currentModelId?: string | null
}

export type AgentProviderConnectionTest = {
  reachable: boolean
  httpStatus: number | null
  latencyMs: number | null
  modelIds: string[]
  /** Backend-authored explanation; may describe an auth refusal. */
  message: string
  /**
   * Did one real `max_tokens=1` completion come back? `reachable` only means the
   * model list answered; a gateway can accept the key there and refuse it for
   * chat. `undefined` means the server predates this field, so "verified" is
   * unknown — not false.
   */
  chatVerified?: boolean
  /** HTTP status of the chat probe; `null` when it was skipped or not made. */
  chatHttpStatus?: number | null
  /** Elapsed time (ms) of the chat probe itself; distinct from `/models` latency. */
  chatLatencyMs?: number | null
  /** Backend-authored one-liner for the chat dimension (may be empty). */
  chatMessage?: string
  /** Frozen domain code when the chat probe was refused (`AUTH_INVALID`, ...). */
  chatErrorCode?: string | null
  providerId?: string
  providerName?: string
  modelId?: string
  endpoint?: string
  /**
   * The URLs the probe actually called (`host[:port]/path`, no userinfo/query).
   * A probe against a different address than the run uses answers a different
   * question, so the two are shown instead of one "endpoint".
   */
  modelsEndpoint?: string
  chatEndpoint?: string | null
  /**
   * Whether the probe attached an `Authorization` header. `mismatch` means a key
   * is stored for another address, so a 401 is not "the key was refused".
   * `undefined` = server predates the field.
   */
  authDelivery?: 'sent' | 'missing' | 'mismatch'
  authMode?: AgentProviderAuthMode | null
  authStatus?: AgentProviderAuthStatus | null
  credentialConfigured?: boolean
  credentialReadable?: boolean
  authentication_ready?: boolean
}

export type AgentProviderPrice = {
  providerId: string
  modelId: string
  inputPerMtok: number
  outputPerMtok: number
  currency: string
  priceVersion: string
  updatedAt: string
}

export type AgentProviderPriceListResponse = {
  providerId: string
  prices: AgentProviderPrice[]
}

export type AgentProviderPriceRequest = {
  modelId: string
  inputPerMtok: number
  outputPerMtok: number
  currency: string
  priceVersion: string
}

/**
 * One aggregation bucket. `unknown`/partial measurements and unpriced calls
 * stay distinguishable: `promptTokens`/`completionTokens`/`totalTokens` and
 * `cost` are `null` when they cannot be stated — never 0.
 */
export type AgentUsageTotals = {
  calls: number
  measuredCalls: number
  unknownCalls: number
  partialCalls: number
  partial: boolean
  usageSource: 'provider' | 'unknown'
  promptTokens: number | null
  completionTokens: number | null
  totalTokens: number | null
  pricedCalls: number
  unpricedCalls: number
  cost: number | null
  costCurrency: string | null
  priceVersion: string | null
  costSource: 'estimated' | null
}

export type AgentUsageDayBucket = AgentUsageTotals & { day: string }

export type AgentUsageModelBucket = AgentUsageTotals & {
  providerProfileId: string
  provider: string
  modelId: string
}

export type AgentUsageReport<Bucket> = {
  groupBy: 'day' | 'model'
  from: string
  to: string
  buckets: Bucket[]
  totals: AgentUsageTotals
}

export type AgentUsageDailyReport = AgentUsageReport<AgentUsageDayBucket>
export type AgentUsageByModelReport = AgentUsageReport<AgentUsageModelBucket>

/**
 * Why a run cannot start. `reason` names the dominant blocker in backend order:
 * `no_runtime` → `no_profile` → `no_active_provider` → `no_credential`.
 *
 * `no_active_provider` is not a credential problem: with two or more providers
 * and no stored choice the Agent refuses to guess, and `credential_configured`
 * is false because there is no selected provider to have a credential. The UI
 * must offer "choose a provider", never "configure a key".
 */
export type AgentCapabilityReason =
  | 'no_runtime'
  | 'no_profile'
  | 'no_active_provider'
  | 'no_credential'

/** Three independent readiness facts; `reason` names the dominant blocker. */
export type AgentCapability = {
  runtime_ready: boolean
  /** Startup progress, when reported by the backend. */
  runtime_state?: 'assembling' | 'ready' | 'unavailable'
  profile_ready: boolean
  credential_configured: boolean
  reason: AgentCapabilityReason | null
  /** The stored choice (`null` when the user has not chosen). */
  activeProviderId?: string | null
  /** Whether a run could be routed at all (single-candidate fallback included). */
  selectionReady?: boolean
  authMode?: AgentProviderAuthMode
  authStatus?: AgentProviderAuthStatus
  credentialConfigured?: boolean
  credentialReadable?: boolean
  authentication_ready?: boolean
  /**
   * The one startup `GET /models` against the selected provider (#413).
   * `unknown` = not asked yet, `unreachable` = asked and refused. They are never
   * collapsed: the first is not a failure and the second is not a missing field.
   * `undefined` = server predates the field, so nothing is claimed.
   */
  providerConnectivity?: AgentProviderConnectivity
  /**
   * The same block `GET /desktop/config/status` answers (#1226).
   *
   * A page reads both at startup and every consumer of one is a consumer of the
   * other, so the capability read carries it and the second request goes away.
   * `undefined` = server predates the block, and then the separate read stays.
   */
  desktopConfig?: ConfigStatus
}

/** One startup probe result; `providerId` is who was asked, not who is selected. */
export type AgentProviderConnectivity = {
  status: 'unknown' | 'reachable' | 'unreachable'
  providerId?: string | null
  providerName?: string
  httpStatus?: number | null
  message?: string
  checkedAt?: string | null
}
