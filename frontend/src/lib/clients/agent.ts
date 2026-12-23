import { AGENT_ERROR_CODES, createApiError } from '@/lib/api-errors'
import type { ReadingSelectionRequest } from '@/lib/workspace/reading-selection'
import type { CentralWorkbenchState } from '@/lib/study-thread/thread-workbench-bridge'
import type { AgentCapability } from '@/lib/api-types'
import { AGENT_RUN_START_TIMEOUT_MS } from '@/lib/request-timeouts'
import { getTransport, type TransportResponse } from '@/lib/transport'
import {
  peekConversationArtifactSeed,
  takeConversationTranscriptSeed,
  takeLearningContextSeed,
} from '@/lib/clients/thread-read-seed'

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
  /** Provider-level detail from the terminal event, e.g. 401 from the gateway. */
  httpStatus: number | null
  providerCode: string | null
  /** Frozen per-tool decisions recorded with the run at creation time. */
  toolPolicy?: {
    source: string
    decisions: {
      tool: string
      allowed: boolean
      reason: string
      depends_on: string | null
    }[]
  } | null
  lastSeq: number
  createdAt: string
  updatedAt: string
  /**
   * How much of the conversation this run actually sent (null for an older
   * server or a run read back before the field existed). The panel must say
   * "only the last N turns were sent" rather than let the model silently see
   * less than the user does.
   */
  historyMessages?: number | null
  historyOmitted?: number | null
  historyHasOlder?: boolean | null
  historyTruncated?: boolean | null
  /**
   * The learning context this run actually sent, read back from the run's own
   * stored context (never re-resolved). Null/absent when the run carried no
   * goal or material, or the server predates the field. The panel labels it
   * "实际发送" and names this run.
   */
  learningContext?: LearningContextPreview | null
}

/**
 * What this build can actually do, as three independent facts.
 *
 * `credential_configured` means "the selected provider has a readable key"; it
 * has never meant "a run can start". `runtime_ready` is the fact that matters
 * for sending, and `reason` says which fact is blocking (`no_runtime` /
 * `no_profile` / `no_active_provider` / `no_credential`) so the panel can
 * explain it in the user's own language.
 *
 * The type is owned by `lib/api-types.ts`; this client re-exports it instead of
 * keeping a second copy that can drift from the wire contract.
 */
export type { AgentCapability }

export type EventPage = {
  runId: string
  events: AgentEvent[]
  nextCursor: number
  hasMore: boolean
}

export type CoachReviewSubmissionRef =
  | { kind: 'practice_pack_item'; itemId: string }
  | { kind: 'openui_observation'; observationId: string; artifactId: string }

export type RequestCoachReviewInput = {
  threadId: string
  threadRevision: number
  submissionRef: CoachReviewSubmissionRef
  context?: { centralWorkbench?: CentralWorkbenchState }
}

/**
 * 点评的判定基准。三个值互不替代：
 *
 * - `judged`：有已提交的正式判定，点评引用它；
 * - `pending_judgement`：本该判定但拿不到（只有观察记录 / 题面不可判 / 判定被拒），
 *   所以「等一下会到」是有意义的；
 * - `not_judged_by_design`：题目类型声明不判定（开放讨论题，不计入复习），
 *   它永远不会产出判定，等下去没有意义。
 *
 * 前两者描述「还欠一个判定」，第三者是「本来就不需要判定」，界面文案不能混用。
 */
export type CoachReviewBasis = 'judged' | 'pending_judgement' | 'not_judged_by_design'

/** `Record` 的键类型让集合自证完整：漏一个基准就是编译错误。 */
const COACH_REVIEW_BASES: Record<CoachReviewBasis, true> = {
  judged: true,
  pending_judgement: true,
  not_judged_by_design: true,
}

function isCoachReviewBasis(value: unknown): value is CoachReviewBasis {
  return typeof value === 'string' && Object.hasOwn(COACH_REVIEW_BASES, value)
}

/**
 * 解码服务端给的 `reviewBasis`。
 *
 * 读到本客户端还不认识的基准（服务端又加了新值）时返回 `null`，不抛错也不猜：
 * `null` 只表示「这个基准读不懂」，界面因此不给具体断言，而不是把未知值当成
 * 「待判断」或「已判定」说出去。
 */
export function decodeCoachReviewBasis(value: unknown): CoachReviewBasis | null {
  return isCoachReviewBasis(value) ? value : null
}

export type RequestCoachReviewResult = {
  runId: string
  conversationId: string
  /** 服务端声明的判定基准；客户端读不懂时为 `null`。 */
  reviewBasis: CoachReviewBasis | null
}

export type CoachRecommendationKind = 'practice_question' | 'explain_step'
export type CoachRecommendationStatus = 'available' | 'accepted' | 'expired'

export type CoachRecommendation = {
  recommendationId: string
  threadId: string
  threadRevision: number
  kind: CoachRecommendationKind
  title: string
  reason: string
  status: CoachRecommendationStatus
  /**
   * 真正「发起这一步解释」的那次 run（只对 `kind === 'explain_step'` 有意义），
   * 从未发起为 `null`。它是服务端投影：`status === 'accepted'` 只代表接受回执，
   * 不代表这一步解释已经发出，所以面板不能拿 `accepted` 当「已发起」。
   */
  explainRunId?: string | null
}

export type MessageView = {
  id: string
  conversationId: string
  seq: number
  role: string
  content: string
  refs: Record<string, unknown>[]
  createdAt: string | null
  recommendations?: CoachRecommendation[]
}

export type MessagePage = {
  conversationId: string
  messages: MessageView[]
  nextCursor: number
  hasMore: boolean
}

/** One card owned by a conversation, recovered from its runs' events. */
export type ConversationArtifactRef = {
  artifactId: string
  kind?: string
  artifactKind?: string | null
  rendererKind?: string | null
  title?: string | null
  revision?: number | null
}

export type ConversationArtifacts = {
  conversationId: string
  artifacts: ConversationArtifactRef[]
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

export type ProviderProfileView = {
  profileId: string
  provider: string
  modelId: string
  baseUrl: string
  protocol: string
  /** Name of the environment variable holding the key, never the key itself. */
  apiKeyEnv: string | null
  capabilities: string[]
  maxOutputTokens: number | null
  hasCredentialRef: boolean
}

export type RunUsageCall = {
  id: string
  runId: string
  providerProfileId: string
  provider: string
  modelId: string
  startedAt: string
  endedAt: string | null
  durationMs: number | null
  status: string
  promptTokens: number | null
  completionTokens: number | null
  totalTokens: number | null
  usageSource: 'provider' | 'unknown'
  costEstimate: number | null
  costCurrency: string | null
  priceVersion: string | null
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
  /** True when at least one call was not measured, so totals are unknown. */
  partial: boolean
}

export type RunUsagePage = {
  summary: RunUsage
  calls: RunUsageCall[]
  nextCursor: string | null
  hasMore: boolean
}

export type ConfirmResult = {
  actionId: string
  authorizationRef: string
  expiresAt: string
  actionCategory: string
  scope: Record<string, unknown>
}

/**
 * 确认/拒绝随请求带上的**作用域**：这次决定针对哪一次运行、哪一段对话。
 *
 * 服务端把这两个字段当**可选**的配对核对（旧服务端忽略未知 body 字段），但生产
 * 前端对真实 `actionId` 总是传它们：没有作用域，服务端无法判断这次确认是不是针对
 * 它以为的那次运行/那段对话，而一次确认是有副作用的。
 *
 * 边界：只传标识，不传任何内容、不传 `callId`。`callId` 是运行时内部标识，
 * 永远不能当动作标识用。
 */
export type ActionScopeInput = {
  runId?: string | null
  conversationId?: string | null
}

export type RejectResult = { actionId: string; status: string }

function actionScopeBody(scope: ActionScopeInput | undefined): Record<string, string> {
  const body: Record<string, string> = {}
  if (scope?.runId) body.runId = scope.runId
  if (scope?.conversationId) body.conversationId = scope.conversationId
  return body
}

export type TeachingMode = 'guided' | 'direct_answer' | 'independent_practice'

export type CreateRunInput = {
  input: string
  conversationId?: string
  profileId?: string
  runtimeKind?: string
  teachingMode?: TeachingMode
  /** Stable ids + the preview stamp only — never text. */
  context?: Record<string, unknown>
  idempotencyKey?: string
}

/**
 * The learning context a run may carry, as the server resolved it.
 *
 * `stamp` is what makes "previewed one text, sent another" impossible: the run
 * echoes it back and the server refuses (`409 STALE_CONTEXT`) when the goal or
 * material changed in between.
 */
export type LearningContextSelection = {
  goalId?: string | null
  documentId?: string | null
  learningUnitId?: string | null
  studyThreadId?: string | null
  noteId?: string | null
  submissionObservationId?: string
  submissionArtifactId?: string
  /** The one reading selection confirmed in the workspace preview (#831). */
  selection?: ReadingSelectionRequest | null
  /** Today's unbound global navigation: no goal, material or thread binding. */
  scope?: 'global'
}

export type LearningThreadNoteView = {
  noteId: string
  state: string
  revision: number | null
  title: string | null
  excerpt: string | null
  truncated: boolean
  fingerprint: string | null
  limitChars: number
}

export type LearningThreadCheckpointView = {
  id: string
  sequence: number | null
  entryKind: string
  learnerQuote: string
  evidenceQuote: string | null
  checkpointSummary: string | null
  nextAction: string | null
  source: Record<string, unknown> | null
  createdAt: string | null
}

export type LearningThreadContextView = {
  id: string
  revision: number
  updatedAt: string | null
  conversationId: string | null
  title: string | null
  problemStatement: string | null
  checkpointSummary: string | null
  nextAction: string | null
  sourceState: string
  source: Record<string, unknown> | null
  noteId: string | null
  noteState: string
  note: LearningThreadNoteView | null
  checkpoints: LearningThreadCheckpointView[]
  omittedCheckpoints: number
  checkpointLimit: number
  referencedSubmission?: {
    observationId: string
    artifactId: string
    componentId: string
    observedRevision: number
    text: string
  } | null
}

export type LearningGoalView = {
  id: string
  name: string
  intentVersionNo: number
  goalKind: string | null
  shortName: string | null
  deadline: string | null
  lifecycleStatus: string | null
  description: string | null
  descriptionTruncated: boolean
}

export type LearningMaterialOutlineSegmentView = {
  index: number
  section: string | null
  sections: string[]
  charCount: number
  charStart: number
  charEnd: number
}

export type LearningMaterialView = {
  documentId: string
  learningUnitId: string
  contentRevisionId: string | null
  documentTitle: string
  unitTitle: string
  excerpt: string
  charCount: number
  truncated: boolean
  unitStatus: string
  fingerprint: string
  limitChars: number
  limitations: string[]
  segmentIndex?: number
  segmentCount?: number
  segmentCharStart?: number
  segmentCharEnd?: number
  totalChars?: number
  nextSegment?: number | null
  outline?: LearningMaterialOutlineSegmentView[]
}

export type LearningSelectionView = {
  documentId: string
  learningUnitId: string
  contentRevisionId: string | null
  documentTitle: string
  unitTitle: string
  blockId: string
  chunkIds: string[]
  pageNumber: number | null
  locationType?: string | null
  section: string | null
  charStart: number
  charEnd: number
  quote: string
  fingerprint: string
}

export type RecallRefView = {
  domain: string
  id: string
  versionNo: number | null
}

export type RecallCandidateView = {
  kind: string
  ref: RecallRefView
  matchedKeys: string[]
  scope: Record<string, unknown>
  occurredOn: string | null
  summary: string
  provenance: {
    owner: string
    readAt: string
    sourceState: string
  }
  verbatimAllowed: boolean
  /** `scope` for the run's own keys, `explicit_grant` for a granted source. */
  authorizedBy?: string
}

export type RecallProjectionView = {
  state: 'recalled' | 'none' | 'unavailable' | string
  candidates: RecallCandidateView[]
  recalledIds: string[]
  omitted: number
  omittedChars: number
  superseded: number
  readAt: string
  budget: { items: number; chars: number }
}

export type PersonalFactSourceView = {
  domain: string
  id: string
  owner: string
  timestamp?: string | null
}

export type PersonalFactItemView = {
  kind: string
  text: string
  source: PersonalFactSourceView
  sourceRef: string
  authorization: {
    basis: string
    scope?: Record<string, unknown>
    inScope?: boolean
    crossScope?: boolean
    crossScopeRequiresExplicitGrant?: boolean
    revocationApplies?: boolean
  }
  verification: string
  state?: string
  stance?: string
  contradictsRef?: string
  supersededBy?: {
    sourceRef: string
    result?: string
    occurredAt?: string | null
    reason?: string
  }
  timestamp?: string | null
}

export type PersonalFactGroupView = {
  state: 'provided' | 'unknown' | 'none' | string
  reason: string | null
  items: PersonalFactItemView[]
  omitted: number
  limitItems?: number
  limitCharsPerItem?: number
  qualification?: string
}

export type PersonalFactsView = {
  source: string
  timestamp: string
  scope: Record<string, unknown>
  readOnly: boolean
  notEvidence: boolean
  limitations: string[]
  background: PersonalFactGroupView
  prerequisites: PersonalFactGroupView
  priorJudgments: PersonalFactGroupView
  counterEvidence: PersonalFactGroupView
  corrections: PersonalFactGroupView
}

export type LearningContextPreview = {
  goal: LearningGoalView | null
  material: LearningMaterialView | null
  selection?: LearningSelectionView | null
  thread?: LearningThreadContextView | null
  /**
   * The bounded learning-state snapshot exactly as the prompt carries it. Every
   * field is shown in the panel; facts the server marks unavailable are
   * `null`, `{ state: 'not_provided', reason }` or `omitted > 0` and are never
   * displayed as 0.
   */
  learningState?: Record<string, unknown> | null
  /** The bounded prior-record projection actually sent to the model. */
  recall?: RecallProjectionView | null
  /** B01 personalized facts projected from existing owners (read-only, not evidence). */
  personalFacts?: PersonalFactsView | null
  /** Includes `snapshotAt`: required when sending (missing → 422, stale → 409). */
  stamp: Record<string, string | number | null>
}

export type MemoryControlItem = {
  id: string
  action: string
  scopeKey: string
  sourceRef: string
  createdAt: string
}

export type MemoryControlsView = {
  scopeKey: string
  grants: MemoryControlItem[]
  revocations: MemoryControlItem[]
}

export type MemoryControlContext = {
  goalId?: string | null
  documentId?: string | null
  learningUnitId?: string | null
  studyThreadId?: string | null
}

export class AgentApiError extends Error {
  readonly code: string | null
  readonly status: number
  readonly reason: string | null
  /**
   * For `CONVERSATION_BUSY`: the run that is still active. The panel needs it to
   * offer "stop that run", because a hung runtime keeps the run active until a
   * cancel arrives; a bare 409 would be a dead end.
   */
  readonly runId: string | null

  constructor(
    message: string,
    code: string | null,
    status: number,
    reason: string | null,
    runId: string | null = null,
  ) {
    super(message)
    this.name = 'AgentApiError'
    this.code = code
    this.status = status
    this.reason = reason
    this.runId = runId
  }
}

type ErrorDetail = {
  code?: unknown
  message?: unknown
  reason?: unknown
  runId?: unknown
}

function readError(response: TransportResponse): {
  code: string | null
  reason: string | null
  message: string
  runId: string | null
} {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: null, reason: null, message: '请求失败，请稍后重试', runId: null }
  }
  const detail = (parsed as { detail?: unknown } | null)?.detail
  const record = (detail && typeof detail === 'object' ? detail : null) as ErrorDetail | null
  const rawCode = record?.code
  const code = typeof rawCode === 'string' && AGENT_ERROR_CODES.has(rawCode) ? rawCode : null
  const reason = typeof record?.reason === 'string' ? record.reason : null
  const runId = typeof record?.runId === 'string' && record.runId ? record.runId : null
  const message =
    typeof record?.message === 'string'
      ? record.message
      : typeof detail === 'string'
        ? detail
        : '请求失败，请稍后重试'
  return { code, reason, message, runId }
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
    const { code, reason, message, runId } = readError(response)
    throw new AgentApiError(
      createApiError(code ?? undefined, message).message,
      code,
      response.status,
      reason,
      runId,
    )
  }
  if (!response.text) {
    return undefined as T
  }
  return JSON.parse(response.text) as T
}

export function getAgentCapability(signal?: AbortSignal): Promise<AgentCapability> {
  return request<AgentCapability>('GET', '/api/agent/capability', { signal })
}

export function createRun(input: CreateRunInput, signal?: AbortSignal): Promise<RunView> {
  const payload: CreateRunInput = {
    ...input,
    ...(input.teachingMode ? { teachingMode: input.teachingMode } : {}),
  }
  // 这条 POST 要等 launch 握手（后端 30 s），与传输层默认上限等宽就会必然超时，
  // 而失败后 run 其实已经在跑（#149 R-02）。
  return request<RunView>('POST', '/api/agent/runs', {
    json: payload,
    signal,
    timeoutMs: AGENT_RUN_START_TIMEOUT_MS,
  })
}

export async function requestCoachReview(
  input: RequestCoachReviewInput,
  signal?: AbortSignal,
): Promise<RequestCoachReviewResult> {
  const body = await request<{ runId: string; conversationId: string; reviewBasis?: unknown }>(
    'POST',
    '/api/agent/coach-reviews',
    { json: input, signal },
  )
  return {
    runId: body.runId,
    conversationId: body.conversationId,
    reviewBasis: decodeCoachReviewBasis(body.reviewBasis),
  }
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

/**
 * 确认一个提议。HTTP 200 只代表「服务端收下了这次确认、授权已签发」，
 * 改动是否落地要看这次运行之后的 `tool_result`（applied / already_applied / failed）。
 */
export function confirmAction(
  actionId: string,
  options: { scope?: ActionScopeInput; signal?: AbortSignal } = {},
): Promise<ConfirmResult> {
  return request<ConfirmResult>(
    'POST',
    `/api/agent/actions/${encodeURIComponent(actionId)}/confirm`,
    { json: actionScopeBody(options.scope), signal: options.signal },
  )
}

/** 拒绝一个提议。只有响应 `status === 'rejected'` 才算拒绝生效。 */
export function rejectAction(
  actionId: string,
  options: { reason?: string; scope?: ActionScopeInput; signal?: AbortSignal } = {},
): Promise<RejectResult> {
  const reason = options.reason ?? 'user'
  return request<RejectResult>(
    'POST',
    `/api/agent/actions/${encodeURIComponent(actionId)}/reject`,
    { json: { reason, ...actionScopeBody(options.scope) }, signal: options.signal },
  )
}

export function listTools(signal?: AbortSignal): Promise<ToolView[]> {
  return request<{ tools: ToolView[] }>('GET', '/api/agent/tools', { signal }).then(
    (body) => body.tools,
  )
}

export function getRunUsage(
  runId: string,
  options: { cursor?: string; limit?: number; signal?: AbortSignal } = {},
): Promise<RunUsagePage> {
  const query: Record<string, string> = {}
  if (options.cursor !== undefined) {
    query.cursor = options.cursor
  }
  if (options.limit !== undefined) {
    query.limit = String(options.limit)
  }
  return request<RunUsagePage>(
    'GET',
    `/api/agent/runs/${encodeURIComponent(runId)}/usage`,
    { ...(Object.keys(query).length ? { query } : {}), signal: options.signal },
  )
}

export function listProfiles(signal?: AbortSignal): Promise<ProviderProfileView[]> {
  return request<{ profiles: ProviderProfileView[] }>('GET', '/api/agent/profiles', {
    signal,
  }).then((body) => body.profiles)
}

export async function listMessages(
  conversationId: string,
  options: { cursor?: number; limit?: number; signal?: AbortSignal } = {},
): Promise<MessagePage> {
  const seeded = await takeConversationTranscriptSeed(conversationId, options.cursor ?? 0)
  if (seeded) {
    return {
      conversationId,
      messages: seeded.messages,
      nextCursor: seeded.nextCursor,
      hasMore: seeded.hasMore,
    }
  }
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

/**
 * A conversation's own cards from its runs' `artifact_ready` events.
 *
 * The narrow restore path: unlike paging every message, this still finds a card
 * from an older run (including a database written before messages carried
 * artifact refs), and it can never return another conversation's card.
 */
export function listConversationArtifacts(
  conversationId: string,
  signal?: AbortSignal,
): Promise<ConversationArtifactRef[]> {
  const seeded = peekConversationArtifactSeed(conversationId)
  if (seeded) return Promise.resolve(seeded)
  return request<ConversationArtifacts>(
    'GET',
    `/api/conversations/${encodeURIComponent(conversationId)}/artifacts`,
    { signal },
  ).then((body) => body.artifacts ?? [])
}

/**
 * Read-only preview of exactly what a run with this selection would send.
 *
 * Same Application function as `POST /agent/runs`, so the excerpt shown here is
 * the excerpt the model receives. Pairing it with `stamp` is what lets the panel
 * refuse to send newer content the user never looked at.
 */
export async function getLearningContext(
  selection: LearningContextSelection,
  signal?: AbortSignal,
): Promise<LearningContextPreview> {
  const seedable =
    selection.studyThreadId !== null &&
    selection.studyThreadId !== undefined &&
    !selection.goalId &&
    !selection.documentId &&
    !selection.learningUnitId &&
    !selection.selection &&
    !selection.scope &&
    !selection.submissionObservationId
  if (seedable) {
    const seeded = await takeLearningContextSeed(selection.studyThreadId as string)
    if (seeded) return seeded
  }
  const query: Record<string, string> = {}
  if (selection.goalId) query.goalId = selection.goalId
  if (selection.documentId && selection.learningUnitId) {
    query.documentId = selection.documentId
    query.learningUnitId = selection.learningUnitId
  }
  if (selection.studyThreadId) query.studyThreadId = selection.studyThreadId
  if (selection.submissionObservationId && selection.submissionArtifactId) {
    query.submissionObservationId = selection.submissionObservationId
    query.submissionArtifactId = selection.submissionArtifactId
  }
  if (selection.selection) {
    const picked = selection.selection
    query.selectionDocumentId = picked.documentId
    query.selectionLearningUnitId = picked.learningUnitId
    query.selectionContentRevisionId = picked.contentRevisionId
    query.selectionBlockId = picked.blockId
    query.selectionCharStart = String(picked.charStart)
    query.selectionCharEnd = String(picked.charEnd)
    query.selectionQuote = picked.quote
  }
  if (selection.scope === 'global') query.scope = 'global'
  return request<LearningContextPreview>('GET', '/api/agent/learning-context', {
    ...(Object.keys(query).length ? { query } : {}),
    signal,
  })
}

function memoryScopeQuery(selection: MemoryControlContext): Record<string, string> {
  const query: Record<string, string> = {}
  if (selection.goalId) query.goalId = selection.goalId
  if (selection.documentId && selection.learningUnitId) {
    query.documentId = selection.documentId
    query.learningUnitId = selection.learningUnitId
  }
  if (selection.studyThreadId) query.studyThreadId = selection.studyThreadId
  return query
}

/** Explicit per-scope memory controls (grants + global revocations). */
export function getMemoryControls(
  selection: MemoryControlContext,
  signal?: AbortSignal,
): Promise<MemoryControlsView> {
  const query = memoryScopeQuery(selection)
  return request<MemoryControlsView>('GET', '/api/agent/memory/controls', {
    ...(Object.keys(query).length ? { query } : {}),
    signal,
  })
}

/** Grant one existing source ref for this exact resolved scope only. */
export function grantMemorySource(
  input: MemoryControlContext & { sourceRef: string },
  signal?: AbortSignal,
): Promise<MemoryControlItem> {
  return request<MemoryControlItem>('POST', '/api/agent/memory/grant', {
    json: {
      ...(input.goalId ? { goalId: input.goalId } : {}),
      ...(input.documentId ? { documentId: input.documentId } : {}),
      ...(input.learningUnitId ? { learningUnitId: input.learningUnitId } : {}),
      ...(input.studyThreadId ? { studyThreadId: input.studyThreadId } : {}),
      sourceRef: input.sourceRef,
    },
    signal,
  })
}

/** Revoke one source ref globally; history stays, future recall stops. */
export function revokeMemorySource(
  sourceRef: string,
  signal?: AbortSignal,
): Promise<MemoryControlItem> {
  return request<MemoryControlItem>('POST', '/api/agent/memory/revoke', {
    json: { sourceRef },
    signal,
  })
}
