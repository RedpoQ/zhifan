/**
 * Timed self-test HTTP/IPC client (`/api/self-tests`).
 *
 * The backend owns the fixed Question snapshot and the persisted timer; this
 * client only transports drafts, doubt/skip flags and submissions through the
 * shared Transport (architecture gate G9). It never decides a verdict or a
 * remaining time on its own.
 */
import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'

export type SelfTestScopeKind = 'document' | 'learning_unit'
export type SelfTestStatus = 'prepared' | 'active' | 'submitted'
export type SelfTestItemStatus = 'answered' | 'skipped' | 'unanswered'
export type SelfTestResult = 'correct' | 'partial' | 'wrong' | 'unknown'

export type SelfTestItem = {
  id: string
  sequence: number
  questionId: string
  type: string
  interactionMode: string
  stem: string
  options: { key: string; text: string }[]
  difficulty: string | null
  draftAnswer: string
  draftAnswerPayload: Record<string, unknown>
  markedDoubt: boolean
  skipped: boolean
}

export type SelfTestProgressCounts = {
  total: number
  answered: number
  skipped: number
  unanswered: number
  markedDoubt: number
}

export type SelfTestFeedbackCounts = SelfTestProgressCounts & {
  correct: number
  partial: number
  wrong: number
  unknown: number
}

export type SelfTestFeedbackItem = {
  itemId: string
  questionId: string
  sequence: number
  status: SelfTestItemStatus
  result: SelfTestResult | null
  attemptId: string | null
  markedDoubt: boolean
  skipped: boolean
  missingPoints: string[]
  errorReason: string
  evaluation: Record<string, unknown>
  explanation: string
  sourceRefs: { page?: unknown; excerpt?: unknown; chunkId?: unknown }[]
  review: Record<string, unknown> | null
}

export type SelfTestFeedback = {
  submittedAt: string
  counts: SelfTestFeedbackCounts
  items: SelfTestFeedbackItem[]
  schedulingAdvanced: false
  formalEvidenceWritten: false
}

export type SelfTestSession = {
  id: string
  scopeKind: SelfTestScopeKind
  scopeId: string
  title: string | null
  status: SelfTestStatus
  durationSeconds: number
  startedAt: string | null
  deadlineAt: string | null
  serverNow: string
  remainingSeconds: number | null
  expired: boolean
  revision: number
  items: SelfTestItem[]
  counts: SelfTestProgressCounts
  feedback?: SelfTestFeedback
  replayed?: boolean
}

export type CreateSelfTestInput = {
  scopeKind: SelfTestScopeKind
  scopeId: string
  durationSeconds?: number
  maxItems?: number
  title?: string
  idempotencyKey?: string
}

export type UpdateSelfTestItemInput = {
  answer?: string
  answerPayload?: Record<string, unknown>
  markedDoubt?: boolean
  skipped?: boolean
}

export type SubmitSelfTestInput = { idempotencyKey?: string }

export class SelfTestApiError extends Error {
  readonly code: string | null
  readonly status: number

  constructor(message: string, code: string | null, status: number) {
    super(message)
    this.name = 'SelfTestApiError'
    this.code = code
    this.status = status
  }
}

export function newSelfTestIdempotencyKey(prefix = 'self-test'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function readError(response: TransportResponse): { code: string | null; message: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: null, message: '请求失败，请稍后重试' }
  }
  const detail = (parsed as { detail?: unknown } | null)?.detail
  const record = (detail && typeof detail === 'object' ? detail : null) as
    | { code?: unknown; message?: unknown }
    | null
  return {
    code: typeof record?.code === 'string' ? record.code : null,
    message:
      typeof record?.message === 'string' && record.message
        ? record.message
        : typeof detail === 'string'
          ? detail
          : '请求失败，请稍后重试',
  }
}

async function request<T>(
  method: 'GET' | 'POST' | 'PUT',
  path: string,
  options: { json?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await getTransport().send({
    method,
    path,
    ...(options.json !== undefined ? { json: options.json } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
  })
  if (response.status < 200 || response.status >= 300) {
    const { code, message } = readError(response)
    throw new SelfTestApiError(
      createApiError(code ?? undefined, message).message,
      code,
      response.status,
    )
  }
  return JSON.parse(response.text) as T
}

export function createSelfTest(
  input: CreateSelfTestInput,
  signal?: AbortSignal,
): Promise<SelfTestSession> {
  return request<SelfTestSession>('POST', '/api/self-tests', { json: input, signal })
}

export function getSelfTest(
  selfTestId: string,
  signal?: AbortSignal,
): Promise<SelfTestSession> {
  return request<SelfTestSession>(
    'GET',
    `/api/self-tests/${encodeURIComponent(selfTestId)}`,
    { signal },
  )
}

export function startSelfTest(
  selfTestId: string,
  signal?: AbortSignal,
): Promise<SelfTestSession> {
  return request<SelfTestSession>(
    'POST',
    `/api/self-tests/${encodeURIComponent(selfTestId)}/start`,
    { signal },
  )
}

export function updateSelfTestItem(
  selfTestId: string,
  itemId: string,
  input: UpdateSelfTestItemInput,
  signal?: AbortSignal,
): Promise<SelfTestSession> {
  return request<SelfTestSession>(
    'PUT',
    `/api/self-tests/${encodeURIComponent(selfTestId)}/items/${encodeURIComponent(itemId)}`,
    { json: input, signal },
  )
}

export function submitSelfTest(
  selfTestId: string,
  input: SubmitSelfTestInput,
  signal?: AbortSignal,
): Promise<SelfTestSession> {
  return request<SelfTestSession>(
    'POST',
    `/api/self-tests/${encodeURIComponent(selfTestId)}/submit`,
    { json: input, signal },
  )
}
