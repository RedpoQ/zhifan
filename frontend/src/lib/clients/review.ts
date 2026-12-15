import { createApiError } from '@/lib/api-errors'
import type { HintStateView } from '@/lib/hint-state'
import { getTransport, type TransportResponse } from '@/lib/transport'

/**
 * Review domain client (W6).
 *
 * This is the only module that talks to `/api/review-sessions`,
 * `/api/review-schedules` and `/api/review/legacy-tasks`. It goes through the
 * shared `getTransport()` (HTTP in the browser, IPC on the desktop), so pages and
 * components never touch `fetch` or `invoke` (architecture gate G9 / contract
 * §4).
 *
 * Truthfulness notes taken from the frozen contracts (plan §5.5):
 * - prompts, hints and responses are separate resources; there is no "submit
 *   grade" call and no field that turns an answer into a score;
 * - a session's `mastery` and each response's `verification` are explicit
 *   `null`. `completed` only means the activity ended;
 * - a legacy task keeps its own identity (`reviewTaskId`) and its own four-value
 *   status. The legacy endpoints are read-only; state changes still go through
 *   the existing review-task / recall services.
 */

export type ReviewScopeKind = 'concept' | 'note' | 'resource_section' | 'capability' | 'phase'
export type ReviewSessionState = 'prepared' | 'active' | 'completed' | 'abandoned'
export type ReviewInteraction = 'recall' | 'explain' | 'apply' | 'code' | 'text'
export type ReviewPromptOrigin = 'user' | 'model' | 'instrument'
export type ReviewSelfAssessment = 'understood' | 'partial' | 'unsure'
export type ReviewSourceType = 'user_report' | 'app_observed' | 'model_inference'
export type ReviewTeachingArtifactKind = 'note' | 'lesson' | 'openui' | 'document'
export type ReviewScheduleState = 'scheduled' | 'deferred' | 'ignored' | 'reviewed'
export type LegacyReviewStatus = 'pending' | 'in_progress' | 'awaiting_validation' | 'validated'
export type LegacyReviewShape = 'legacy_weakness' | 'legacy_recall'

export type ConceptScope = { conceptId: string; label?: string; goalId?: string }
export type NoteScope = { noteId: string; noteRevision?: number; title?: string }
export type ResourceSectionScope = {
  documentId: string
  unitId: string
  contentRevisionId?: string
  title?: string
}
export type CapabilityScope = { capabilityId: string; label?: string; goalId?: string }
export type PhaseScope = { phaseId: string; label?: string; goalId?: string }

export type ReviewScope =
  | ConceptScope
  | NoteScope
  | ResourceSectionScope
  | CapabilityScope
  | PhaseScope

export type ReviewPrompt = {
  id: string
  sessionId: string
  sequence: number
  interaction: ReviewInteraction
  body: string
  origin: ReviewPromptOrigin
  originRef: string | null
  createdAt: string
}

export type ReviewHint = {
  id: string
  sessionId: string
  promptId: string | null
  level: number | null
  body: string
  revealedAt: string
  createdAt: string
}

export type ReviewFeedbackSource = 'model_inference' | 'user_report'
export type ReviewFeedbackVerdict = 'correct' | 'partial' | 'wrong' | 'unknown'

export type ReviewFeedback = {
  id: string
  responseId: string
  sourceType: ReviewFeedbackSource
  verdict: ReviewFeedbackVerdict | null
  body: string
  modelRef: string | null
  producedAt: string
  createdAt: string
  mastery: null
  capabilityConclusion: null
}

export type ReviewResponse = {
  id: string
  sessionId: string
  promptId: string | null
  body: string
  selfAssessment: ReviewSelfAssessment | null
  /** Source actually stored alongside the assessment; null when there is no assessment. */
  selfAssessmentSource: ReviewSourceType | null
  sourceType: ReviewSourceType
  hintUsed: boolean | null
  hintState?: HintStateView | null
  occurredAt: string
  observationId: string | null
  createdAt: string
  /** Model/user judgements are separate rows, attributed to their source. */
  feedbacks: ReviewFeedback[]
  /** Always null: an answer is a fact and a self-report is not a verdict. */
  verification: null
  capabilityConclusion: null
}

export type ReviewTeachingSegment = {
  id: string
  sessionId: string
  reason: string
  state: 'open' | 'closed'
  artifactKind: ReviewTeachingArtifactKind | null
  artifactId: string | null
  /** Opaque client key of the answer draft that survives the teaching detour. */
  draftRef: string | null
  startedAt: string
  endedAt: string | null
}

export type ReviewRecords = {
  prompts: ReviewPrompt[]
  hints: ReviewHint[]
  responses: ReviewResponse[]
  teachingSegments: ReviewTeachingSegment[]
}

export type ReviewSession = {
  id: string
  scopeKind: ReviewScopeKind
  scope: ReviewScope
  state: ReviewSessionState
  revision: number
  activityId: string | null
  title: string | null
  createdAt: string
  updatedAt: string
  startedAt: string | null
  endedAt: string | null
  /** Always null: completion is not mastery. */
  mastery: null
  capabilityConclusion: null
  records?: ReviewRecords
}

export type ReviewWriteResult<T, K extends string> = { status: 'applied' | 'already_applied' } & Record<K, T>

export type ReviewNextSuggestion = {
  sessionId: string
  dueAt: string | null
  reasons: string[]
  evidence: {
    promptCount: number
    unansweredPromptCount: number
    hintCount: number
    responseCount: number
    teachingSegmentCount: number
    selfAssessments: string[]
  }
  orderingBasis: string
  mastery: null
  capabilityConclusion: null
}

export type ReviewSchedule = {
  id: string
  sessionId: string | null
  scopeKind: ReviewScopeKind | null
  scope: ReviewScope | null
  dueAt: string | null
  state: ReviewScheduleState
  reason: string
  evidence: Record<string, unknown>
  revision: number
  createdAt: string
  updatedAt: string
  mastery: null
  capabilityConclusion: null
}

/**
 * How the today desk must present one manual check (#119).
 *
 * The value comes from the backend projection, never from a client-side date
 * comparison: `unknown` means the schedule has no usable date, which is not
 * "nothing due, count 0".
 */
export type ReviewScheduleDueStatus = 'due' | 'future' | 'unknown'

/** `missing`: the check exists but the session it came from cannot be resumed. */
export type ReviewScheduleSourceStatus = 'ready' | 'missing'

export type TodayCheckItem = {
  scheduleId: string
  sessionId: string | null
  dueAt: string | null
  dueStatus: ReviewScheduleDueStatus
  state: ReviewScheduleState
  revision: number
  scopeKind: ReviewScopeKind | null
  scope: ReviewScope | null
  title: string | null
  sessionState: ReviewSessionState | null
  sourceStatus: ReviewScheduleSourceStatus
  /** The study thread that owns the session, when one does. */
  threadId: string | null
  mastery: null
  capabilityConclusion: null
}

export type ReviewSessionTransition = 'already_open' | 'already_closed' | 'applied' | 'already_applied'

export type ReviewTeachingSegmentResult = {
  status: ReviewSessionTransition
  segment: ReviewTeachingSegment
  /** Present when closing: the same session, activity and records to resume. */
  session?: ReviewSession
}

export type LegacyReviewItem = {
  source: LegacyReviewShape
  identity: {
    reviewTaskId: string
    shape: LegacyReviewShape
    documentId: string
    learningUnitId: string
    questionId: string
  }
  reviewTaskId: string
  originAttemptId: string
  legacyStatus: LegacyReviewStatus
  documentId: string
  documentTitle: string | null
  learningUnitId: string
  learningUnitTitle: string | null
  questionId: string
  questionStem: string | null
  concept: string | null
  missingPoint: string | null
  errorReason: string | null
  sourceRefs: Record<string, unknown>[]
  generationPath: string | null
  createdAt: string
  startedAt: string | null
  actionCompletedAt: string | null
  verification: {
    roundStatus: 'verified_this_round' | 'awaiting_this_round_check' | 'not_checked_this_round'
    legacyStatus: LegacyReviewStatus
    result: string | null
    validationCount: number
    verificationAttempts: number
    validatedAt: string | null
    scope: 'this_round'
    mastery: null
  }
  mastery: null
  capabilityConclusion: null
  scopeCurrent: boolean
  readOnly: true
  transform: { owner: 'review_task_service' | 'recall_service'; note: string }
  originAttempt: { attemptId: string; result: string | null; createdAt: string } | null
}

export type LegacyReviewList = {
  items: LegacyReviewItem[]
  counts: Record<LegacyReviewShape, number>
  readOnly: true
  copiedState: false
  legacyStatuses: LegacyReviewStatus[]
  mastery: null
}

/** Copy the UI must use instead of "已掌握" when a session ends. */
export const REVIEW_COMPLETION_NOTICE = '本次复习已完成；这只表示活动结束，不代表已经掌握。'

export const LEGACY_REVIEW_STATUS_LABELS: Record<LegacyReviewStatus, string> = {
  pending: '待开始',
  in_progress: '复习中',
  awaiting_validation: '等待再次验证',
  validated: '本轮验证通过',
}

export const LEGACY_REVIEW_SHAPE_LABELS: Record<LegacyReviewShape, string> = {
  legacy_weakness: '旧弱点复习',
  legacy_recall: '旧自主回忆复习',
}

const ERROR_CODES = new Set([
  'RESOURCE_NOT_FOUND',
  'SOURCE_UNAVAILABLE',
  'REVISION_CONFLICT',
  'STALE_CONTEXT',
  'AUTHORIZATION_REQUIRED',
  'IDEMPOTENCY_CONFLICT',
  'MIGRATION_REQUIRED',
  'MIGRATION_FAILED',
  'INVALID_REVIEW_SCOPE',
  'INVALID_SESSION_TRANSITION',
  'INVALID_PROMPT',
  'INVALID_PROMPT_REF',
  'INVALID_HINT',
  'INVALID_RESPONSE',
  'INVALID_SELF_ASSESSMENT',
  'INVALID_SELF_ASSESSMENT_SOURCE',
  'INVALID_SOURCE_TYPE',
  'INVALID_TEACHING_SEGMENT',
  'INVALID_FEEDBACK',
  'INVALID_FEEDBACK_SOURCE',
  'INVALID_FEEDBACK_VERDICT',
  'INVALID_SCHEDULE_STATE',
  'INVALID_SCHEDULE_TRANSITION',
])

export class ReviewApiError extends Error {
  readonly code: string | null
  readonly status: number

  constructor(message: string, code: string | null, status: number) {
    super(message)
    this.name = 'ReviewApiError'
    this.code = code
    this.status = status
  }
}

type ErrorDetail = { code?: unknown; message?: unknown }

function readError(response: TransportResponse): { code: string | null; message: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: null, message: '请求失败，请稍后重试' }
  }
  const detail = (parsed as { detail?: unknown } | null)?.detail
  const record = (detail && typeof detail === 'object' ? detail : null) as ErrorDetail | null
  const rawCode = record?.code
  const code = typeof rawCode === 'string' && ERROR_CODES.has(rawCode) ? rawCode : null
  const message =
    typeof record?.message === 'string' && record.message
      ? record.message
      : typeof detail === 'string'
        ? detail
        : '请求失败，请稍后重试'
  return { code, message }
}

async function request<T>(
  method: 'GET' | 'POST',
  path: string,
  options: { query?: Record<string, string>; json?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await getTransport().send({
    method,
    path,
    ...(options.query ? { query: options.query } : {}),
    ...(options.json !== undefined ? { json: options.json } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
  })
  if (response.status < 200 || response.status >= 300) {
    const { code, message } = readError(response)
    throw new ReviewApiError(createApiError(code ?? undefined, message).message, code, response.status)
  }
  if (!response.text) {
    return undefined as T
  }
  return JSON.parse(response.text) as T
}

export type CreateReviewSessionInput = {
  scopeKind: ReviewScopeKind
  scope: ReviewScope
  activityId?: string
  title?: string
  idempotencyKey?: string
}

export type RecordReviewPromptInput = {
  interaction: ReviewInteraction
  body: string
  origin?: ReviewPromptOrigin
  originRef?: string
  dedupeKey?: string
}

export type RecordReviewHintInput = {
  body: string
  promptId?: string
  level?: number
  revealedAt?: string
  dedupeKey?: string
}

export type RecordReviewResponseInput = {
  body: string
  promptId?: string
  selfAssessment?: ReviewSelfAssessment
  sourceType?: ReviewSourceType
  hintUsed?: boolean
  occurredAt?: string
  observationId?: string
  dedupeKey?: string
}

export function createReviewSession(
  input: CreateReviewSessionInput,
  signal?: AbortSignal,
): Promise<ReviewWriteResult<ReviewSession, 'session'>> {
  return request('POST', '/api/review-sessions', { json: input, signal })
}

export function listReviewSessions(
  options: {
    scopeKind?: ReviewScopeKind
    /** 服务端状态选择：在分页之前筛，空数组视为不筛（省略该参数）。 */
    states?: readonly ReviewSessionState[]
    limit?: number
    signal?: AbortSignal
  } = {},
): Promise<ReviewSession[]> {
  const query: Record<string, string> = {}
  if (options.scopeKind) query.scopeKind = options.scopeKind
  if (options.states && options.states.length > 0) query.states = options.states.join(',')
  if (options.limit !== undefined) query.limit = String(options.limit)
  return request<{ sessions: ReviewSession[] }>('GET', '/api/review-sessions', {
    ...(Object.keys(query).length ? { query } : {}),
    signal: options.signal,
  }).then((body) => body.sessions)
}

export function getReviewSession(sessionId: string, signal?: AbortSignal): Promise<ReviewSession> {
  return request<ReviewSession>('GET', `/api/review-sessions/${encodeURIComponent(sessionId)}`, {
    signal,
  })
}

export function activateReviewSession(
  sessionId: string,
  expectedRevision: number,
  signal?: AbortSignal,
): Promise<ReviewSession> {
  return request<ReviewSession>(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/activate`,
    { json: { expectedRevision }, signal },
  )
}

export function closeReviewSession(
  sessionId: string,
  expectedRevision: number,
  state: 'completed' | 'abandoned' = 'completed',
  signal?: AbortSignal,
): Promise<ReviewSession> {
  return request<ReviewSession>(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/close`,
    { json: { expectedRevision, state }, signal },
  )
}

export function recordReviewPrompt(
  sessionId: string,
  input: RecordReviewPromptInput,
  signal?: AbortSignal,
): Promise<ReviewWriteResult<ReviewPrompt, 'prompt'>> {
  return request('POST', `/api/review-sessions/${encodeURIComponent(sessionId)}/prompts`, {
    json: input,
    signal,
  })
}

export function recordReviewHint(
  sessionId: string,
  input: RecordReviewHintInput,
  signal?: AbortSignal,
): Promise<ReviewWriteResult<ReviewHint, 'hint'>> {
  return request('POST', `/api/review-sessions/${encodeURIComponent(sessionId)}/hints`, {
    json: input,
    signal,
  })
}

export function recordReviewResponse(
  sessionId: string,
  input: RecordReviewResponseInput,
  signal?: AbortSignal,
): Promise<ReviewWriteResult<ReviewResponse, 'response'>> {
  return request('POST', `/api/review-sessions/${encodeURIComponent(sessionId)}/responses`, {
    json: { ...input, hintUsed: input.hintUsed ?? false },
    signal,
  })
}

export type RecordReviewFeedbackInput = {
  body: string
  sourceType?: ReviewFeedbackSource
  verdict?: ReviewFeedbackVerdict | null
  modelRef?: string
  producedAt?: string
  dedupeKey?: string
}

export function recordReviewFeedback(
  sessionId: string,
  responseId: string,
  input: RecordReviewFeedbackInput,
  signal?: AbortSignal,
): Promise<ReviewWriteResult<ReviewFeedback, 'feedback'>> {
  return request(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/responses/${encodeURIComponent(responseId)}/feedback`,
    { json: input, signal },
  )
}

export function openReviewTeachingSegment(
  sessionId: string,
  input: {
    reason: string
    artifactKind?: ReviewTeachingArtifactKind
    artifactId?: string
    draftRef?: string
    dedupeKey?: string
  },
  signal?: AbortSignal,
): Promise<ReviewTeachingSegmentResult> {
  return request(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/teaching-segments`,
    { json: input, signal },
  )
}

export function closeReviewTeachingSegment(
  sessionId: string,
  segmentId: string,
  endedAt?: string,
  signal?: AbortSignal,
): Promise<ReviewTeachingSegmentResult> {
  return request(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/teaching-segments/${encodeURIComponent(segmentId)}/close`,
    { json: endedAt ? { endedAt } : {}, signal },
  )
}

export function getReviewNextSuggestion(
  sessionId: string,
  dueAt?: string,
  signal?: AbortSignal,
): Promise<ReviewNextSuggestion> {
  const query = dueAt ? { dueAt } : undefined
  return request('GET', `/api/review-sessions/${encodeURIComponent(sessionId)}/next-suggestion`, {
    ...(query ? { query } : {}),
    signal,
  })
}

export function scheduleReviewNextCheck(
  sessionId: string,
  input: { dueAt?: string; dedupeKey?: string } = {},
  signal?: AbortSignal,
): Promise<{ schedule: ReviewSchedule; suggestion: ReviewNextSuggestion }> {
  return request(
    'POST',
    `/api/review-sessions/${encodeURIComponent(sessionId)}/schedules`,
    { json: input, signal },
  )
}

export function listReviewSchedules(
  options: { sessionId?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<ReviewSchedule[]> {
  const query: Record<string, string> = {}
  if (options.sessionId) query.sessionId = options.sessionId
  if (options.limit !== undefined) query.limit = String(options.limit)
  return request<{ schedules: ReviewSchedule[] }>('GET', '/api/review-schedules', {
    ...(Object.keys(query).length ? { query } : {}),
    signal: options.signal,
  }).then((body) => body.schedules)
}

export function listTodayChecks(
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<TodayCheckItem[]> {
  const query: Record<string, string> = {}
  if (options.limit !== undefined) query.limit = String(options.limit)
  return request<{ items: TodayCheckItem[] }>('GET', '/api/review/today-checks', {
    ...(Object.keys(query).length ? { query } : {}),
    signal: options.signal,
  }).then((body) => body.items)
}

export function updateReviewSchedule(
  scheduleId: string,
  input: {
    state: ReviewScheduleState
    expectedRevision: number
    dueAt?: string
    reason?: string
  },
  signal?: AbortSignal,
): Promise<ReviewSchedule> {
  return request('POST', `/api/review-schedules/${encodeURIComponent(scheduleId)}`, {
    json: input,
    signal,
  })
}

export function deferReviewCheck(
  scheduleId: string,
  input: { expectedRevision: number; dueAt?: string; reason?: string },
  signal?: AbortSignal,
): Promise<ReviewSchedule> {
  return request('POST', `/api/review-schedules/${encodeURIComponent(scheduleId)}/defer`, {
    json: input,
    signal,
  })
}

export function ignoreReviewCheck(
  scheduleId: string,
  input: { expectedRevision: number; reason?: string },
  signal?: AbortSignal,
): Promise<ReviewSchedule> {
  return request('POST', `/api/review-schedules/${encodeURIComponent(scheduleId)}/ignore`, {
    json: input,
    signal,
  })
}

export function listLegacyReviewTasks(
  options: { documentId?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<LegacyReviewList> {
  const query: Record<string, string> = {}
  if (options.documentId) query.documentId = options.documentId
  if (options.limit !== undefined) query.limit = String(options.limit)
  return request<LegacyReviewList>('GET', '/api/review/legacy-tasks', {
    ...(Object.keys(query).length ? { query } : {}),
    signal: options.signal,
  })
}

export function getLegacyReviewTask(
  reviewTaskId: string,
  signal?: AbortSignal,
): Promise<LegacyReviewItem> {
  return request<LegacyReviewItem>(
    'GET',
    `/api/review/legacy-tasks/${encodeURIComponent(reviewTaskId)}`,
    { signal },
  )
}
