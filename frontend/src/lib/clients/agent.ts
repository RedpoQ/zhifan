import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'

/**
 * Agent domain client.
 *
 * This is the only module that talks to `/api/agent/*` and `/api/conversations/*`.
 * It goes through the shared `getTransport()` (HTTP in the browser, IPC on the
 * desktop), so pages and components still never touch `fetch` or `invoke`
 * (architecture gate G9 / contract §9.2).
 *
 * Shape notes taken from the frozen contracts:
 * - the run is created with a fast `202` and read back with `GET`;
 * - events are incremental pages (`after` + `nextCursor`), never a stream,
 *   because the IPC frame protocol has no streaming;
 * - every error body carries `{ code, message }`; the code->text mapping stays
 *   in `api-errors.ts`.
 */

export type RunState =
  | 'queued'
  | 'running'
  | 'awaiting_confirmation'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'interrupted'

export const TERMINAL_RUN_STATES: ReadonlySet<RunState> = new Set<RunState>([
  'completed',
  'failed',
  'cancelled',
  'interrupted',
])

export type AgentEventType =
  | 'text_delta'
  | 'tool_proposed'
  | 'tool_result'
  | 'artifact_ready'
  | 'usage'
  | 'terminal'

export type AgentEvent = {
  runId: string
  seq: number
  type: AgentEventType
  timestamp: string
  payload: Record<string, unknown>
}

export type RunView = {
  runId: string
  conversationId: string
  state: RunState
  runtimeKind: string
  finishReason: string | null
  errorCode: string | null
  errorMessage: string | null
  lastSeq: number
  createdAt: string
  updatedAt: string
}

export type EventPage = {
  runId: string
  events: AgentEvent[]
  nextCursor: number
  hasMore: boolean
}

export type MessageView = {
  id: string
  conversationId: string
  seq: number
  role: string
  content: string
  refs: Record<string, unknown>[]
  createdAt: string | null
}

export type MessagePage = {
  conversationId: string
  messages: MessageView[]
  nextCursor: number
  hasMore: boolean
}

export type ToolView = {
  name: string
  group: string
  risk: 'read' | 'propose' | 'write'
  description: string
  inputSchema: Record<string, unknown>
  requiresGrant: boolean
  available: boolean
  unavailableReason: string | null
  dependsOn: string | null
}

export type RunUsage = {
  runId: string
  calls: number
  usageSource: 'provider' | 'unknown'
  promptTokens: number | null
  completionTokens: number | null
  totalTokens: number | null
  cost: number | null
  costCurrency: string | null
  costSource: string | null
}

export type ConfirmResult = {
  actionId: string
  authorizationRef: string
  expiresAt: string
  actionCategory: string
  scope: Record<string, unknown>
}

export type CreateRunInput = {
  input: string
  conversationId?: string
  profileId?: string
  runtimeKind?: string
  context?: Record<string, unknown>
  idempotencyKey?: string
}

const ERROR_CODES = new Set([
  'RESOURCE_NOT_FOUND',
  'SOURCE_UNAVAILABLE',
  'REVISION_CONFLICT',
  'STALE_CONTEXT',
  'AUTHORIZATION_REQUIRED',
  'MODEL_NOT_CONFIGURED',
  'PROVIDER_UNAVAILABLE',
  'MODEL_CAPABILITY_UNSUPPORTED',
  'IDEMPOTENCY_CONFLICT',
  'RUN_INTERRUPTED',
  'RUN_CANCELLED',
  'MIGRATION_REQUIRED',
  'MIGRATION_FAILED',
])

export class AgentApiError extends Error {
  readonly code: string | null
  readonly status: number
  readonly reason: string | null

  constructor(message: string, code: string | null, status: number, reason: string | null) {
    super(message)
    this.name = 'AgentApiError'
    this.code = code
    this.status = status
    this.reason = reason
  }
}

type ErrorDetail = {
  code?: unknown
  message?: unknown
  reason?: unknown
}

function readError(response: TransportResponse): { code: string | null; reason: string | null; message: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: null, reason: null, message: '请求失败，请稍后重试' }
  }
  const detail = (parsed as { detail?: unknown } | null)?.detail
  const record = (detail && typeof detail === 'object' ? detail : null) as ErrorDetail | null
  const rawCode = record?.code
  const code = typeof rawCode === 'string' && ERROR_CODES.has(rawCode) ? rawCode : null
  const reason = typeof record?.reason === 'string' ? record.reason : null
  const message =
    typeof record?.message === 'string'
      ? record.message
      : typeof detail === 'string'
        ? detail
        : '请求失败，请稍后重试'
  return { code, reason, message }
}

async function request<T>(
  method: 'GET' | 'POST',
  path: string,
  options: { query?: Record<string, string>; json?: unknown; signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<T> {
  const response = await getTransport().send({
    method,
    path,
    ...(options.query ? { query: options.query } : {}),
    ...(options.json !== undefined ? { json: options.json } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
    ...(options.timeoutMs !== undefined ? { timeoutMs: options.timeoutMs } : {}),
  })

  if (response.status < 200 || response.status >= 300) {
    const { code, reason, message } = readError(response)
    throw new AgentApiError(
      createApiError(code ?? undefined, message).message,
      code,
      response.status,
      reason,
    )
  }
  if (!response.text) {
    return undefined as T
  }
  return JSON.parse(response.text) as T
}

export function createRun(input: CreateRunInput, signal?: AbortSignal): Promise<RunView> {
  return request<RunView>('POST', '/api/agent/runs', { json: input, signal })
}

export function getRun(runId: string, signal?: AbortSignal): Promise<RunView> {
  return request<RunView>('GET', `/api/agent/runs/${encodeURIComponent(runId)}`, { signal })
}

export function getRunEvents(
  runId: string,
  after: number,
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<EventPage> {
  const query: Record<string, string> = { after: String(after) }
  if (options.limit !== undefined) {
    query.limit = String(options.limit)
  }
  return request<EventPage>('GET', `/api/agent/runs/${encodeURIComponent(runId)}/events`, {
    query,
    signal: options.signal,
  })
}

export function cancelRun(runId: string, reason = 'user', signal?: AbortSignal): Promise<RunView> {
  return request<RunView>('POST', `/api/agent/runs/${encodeURIComponent(runId)}/cancel`, {
    json: { reason },
    signal,
  })
}

export function confirmAction(actionId: string, signal?: AbortSignal): Promise<ConfirmResult> {
  return request<ConfirmResult>(
    'POST',
    `/api/agent/actions/${encodeURIComponent(actionId)}/confirm`,
    { json: {}, signal },
  )
}

export function rejectAction(actionId: string, reason = 'user', signal?: AbortSignal): Promise<{ actionId: string; status: string }> {
  return request<{ actionId: string; status: string }>(
    'POST',
    `/api/agent/actions/${encodeURIComponent(actionId)}/reject`,
    { json: { reason }, signal },
  )
}

export function listTools(signal?: AbortSignal): Promise<ToolView[]> {
  return request<{ tools: ToolView[] }>('GET', '/api/agent/tools', { signal }).then(
    (body) => body.tools,
  )
}

export function getRunUsage(runId: string, signal?: AbortSignal): Promise<RunUsage> {
  return request<{ summary: RunUsage }>(
    'GET',
    `/api/agent/runs/${encodeURIComponent(runId)}/usage`,
    { signal },
  ).then((body) => body.summary)
}

export function listMessages(
  conversationId: string,
  options: { cursor?: number; limit?: number; signal?: AbortSignal } = {},
): Promise<MessagePage> {
  const query: Record<string, string> = {}
  if (options.cursor !== undefined) {
    query.cursor = String(options.cursor)
  }
  if (options.limit !== undefined) {
    query.limit = String(options.limit)
  }
  return request<MessagePage>(
    'GET',
    `/api/conversations/${encodeURIComponent(conversationId)}/messages`,
    { ...(Object.keys(query).length ? { query } : {}), signal: options.signal },
  )
}
