import { createApiError } from '@/lib/api-errors'
import { getTransport, type TransportResponse } from '@/lib/transport'

/**
 * Goal and planning domain client.
 *
 * This is the only module that talks to `/api/goals/*`. It goes through the
 * shared `getTransport()` (HTTP in the browser, IPC on the desktop), so pages and
 * components never touch `fetch` or `invoke` (gate G9 / contract §9.2).
 *
 * Shape notes taken from the frozen contracts and plan §5.1/§5.2:
 * - a goal is identified by a stable `id`; the editable fields live in the
 *   newest `intent` version, and every intent is immutable history;
 * - `lifecycleStatus` is derived from an append-only event stream;
 * - a `proposal` plan changes nothing; accepting it creates a new accepted
 *   revision whose tasks start as `todo`;
 * - a task's `done` never means the goal is done, so the task response carries
 *   the goal status it did *not* change.
 */

export type GoalKind = 'exam' | 'project' | 'open_learning'
export type LifecycleStatus = 'active' | 'paused' | 'completed' | 'archived'
export type TaskStatus = 'todo' | 'in_progress' | 'done' | 'skipped' | 'cancelled'
export type PhaseStatus = 'planned' | 'active' | 'completed' | 'skipped'

export const GOAL_KIND_LABELS: Record<GoalKind, string> = {
  exam: '考试',
  project: '作品',
  open_learning: '开放学习',
}

export const LIFECYCLE_LABELS: Record<LifecycleStatus, string> = {
  active: '进行中',
  paused: '已暂停',
  completed: '目标已完成',
  archived: '已归档',
}

export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  todo: '待开始',
  in_progress: '进行中',
  done: '已完成',
  skipped: '已跳过',
  cancelled: '已取消',
}

export type GoalIntent = {
  id: string
  goalId: string
  versionNo: number
  name: string
  shortName: string | null
  description: string
  goalKind: GoalKind
  deadline: string | null
  weeklyBudgetMinutes: number | null
  completionCriteria: string | null
  source: string
  migrationVersion: string | null
  createdAt: string
}

export type LifecycleEvent = {
  id: string
  eventKind: string
  fromStatus: LifecycleStatus | null
  toStatus: LifecycleStatus
  note: string | null
  occurredAt: string
  createdAt: string
}

export type GoalCapability = {
  id: string
  goalId: string
  name: string
  description: string
  sortOrder: number
  createdAt: string
  updatedAt: string
}

export type GoalPhase = {
  id: string
  goalId: string
  name: string
  description: string
  status: PhaseStatus
  sortOrder: number
  startOn: string | null
  endOn: string | null
  createdAt: string
  updatedAt: string
}

export type PlanTask = {
  id: string
  planRevisionId: string
  goalId: string
  phaseId: string | null
  capabilityId: string | null
  title: string
  description: string
  status: TaskStatus
  sortOrder: number
  dueOn: string | null
  estimatedMinutes: number | null
  completedAt: string | null
  createdAt: string
  updatedAt: string
}

export type PlanRevision = {
  id: string
  goalId: string
  revisionNo: number | null
  proposalRevisionId: string | null
  title: string
  summary: string
  createdAt: string
  acceptedAt: string | null
  status: 'proposal' | 'accepted'
  tasks?: PlanTask[]
}

export type GoalPlan = PlanRevision & { revisionNo: number; tasks: PlanTask[] }

/**
 * 完成确认的三态（`docs/architecture/DESKTOP_V1_CONTRACTS.md` §10.3）。
 *
 * 由后端在读取时计算，前端只如实展示：`unknown` 是**承诺**（历史或未完成
 * 目标不回填、不推断），不是一个待办；`reconfirm_required` 可由用户显式重新确认
 * （`POST /api/goals/{goal_id}/completion-confirmation`），确认后派生值回到 `confirmed`。
 */
export type CompletionConfirmationStatus = 'unknown' | 'confirmed' | 'reconfirm_required'

export type CompletionConfirmation = {
  intentVersionId: string | null
  confirmedAt: string | null
  status: CompletionConfirmationStatus
}

/**
 * 一次**显式追加**的确认行（`POST .../completion-confirmation` 的 `confirmation`）。
 *
 * 这是一行记录，不是派生态：`confirmationNo` 是该目标的第几次确认，
 * `intentVersionId` 是被用户断言为「完成条件」的那一版。
 */
export type CompletionConfirmationRecord = {
  id: string
  goalId: string
  confirmationNo: number
  intentVersionId: string
  confirmedAt: string
  createdAt: string
}

/**
 * `POST /api/goals/{goalId}/completion-confirmation` 的响应：两种状态都是**成功**，
 * 区别只在这次请求是否真的写了新行（重放/同一版本重复确认返回 `already_confirmed`）。
 * `goal` 是写入后的事务内详情，调用方要展示的结果以它为准。
 */
export type CompletionConfirmationWrite = {
  status: 'applied' | 'already_confirmed'
  confirmation: CompletionConfirmationRecord
  goal: GoalDetail
}

export type GoalStrictModel = {
  goalVersionCount: number
  capabilityModel: 'not_established' | 'sealed_versions_present'
  intentBinding: string
}

export type GoalDetail = {
  id: string
  createdAt: string
  intentStatus: 'current' | 'missing'
  intent: GoalIntent | null
  intentVersions: GoalIntent[]
  lifecycleStatus: LifecycleStatus | 'unspecified'
  lifecycleEvents: LifecycleEvent[]
  capabilities: GoalCapability[]
  phases: GoalPhase[]
  planRevisions: PlanRevision[]
  plan: GoalPlan | null
  strictModel: GoalStrictModel
  completionConfirmation: CompletionConfirmation
}

export type GoalSummary = {
  id: string
  createdAt: string
  intentStatus: 'current' | 'missing'
  name: string | null
  shortName: string | null
  goalKind: GoalKind | null
  deadline: string | null
  weeklyBudgetMinutes: number | null
  intentVersionNo: number | null
  lifecycleStatus: LifecycleStatus | 'unspecified'
  planRevisionNo: number | null
  completionConfirmation: CompletionConfirmation
}

export type GoalList = { goals: GoalSummary[]; total: number }

export type GoalWrite = { status: 'applied' | 'unchanged'; goal: GoalDetail }

export type PlanTaskWrite = {
  status: 'applied' | 'unchanged'
  task: PlanTask
  goal: {
    id: string
    lifecycleStatus: LifecycleStatus | 'unspecified'
    statusChanged: false
    capabilityConcluded: false
  }
}

export type CreateGoalInput = {
  name: string
  goalKind: GoalKind
  shortName?: string | null
  description?: string | null
  deadline?: string | null
  weeklyBudgetMinutes?: number | null
  completionCriteria?: string | null
  // Optional client-chosen request identifier, forwarded as-is. Replaying the
  // same id with the same input returns the existing goal instead of creating a
  // second one; a different input under the same id is an IDEMPOTENCY_CONFLICT
  // (HTTP 409). Omitted → the server generates the id, as before.
  goalId?: string | null
}

export type UpdateIntentInput = {
  name?: string | null
  shortName?: string | null
  description?: string | null
  goalKind?: GoalKind | null
  deadline?: string | null
  weeklyBudgetMinutes?: number | null
  completionCriteria?: string | null
  expectedVersionNo?: number
}

export type PlanTaskInput = {
  title: string
  description?: string | null
  phaseId?: string | null
  capabilityId?: string | null
  dueOn?: string | null
  estimatedMinutes?: number | null
  sortOrder?: number
}

const KNOWN_CODES = new Set([
  'RESOURCE_NOT_FOUND',
  'REVISION_CONFLICT',
  'IDEMPOTENCY_CONFLICT',
  'MIGRATION_REQUIRED',
  'INVALID_GOAL_INPUT',
  'INVALID_GOAL_KIND',
  'INVALID_LIFECYCLE_TRANSITION',
  'INVALID_COMPLETION_CONFIRMATION',
  'INVALID_PLAN_TASK',
  'INVALID_PLAN_TRANSITION',
  'INVALID_PHASE_STATUS',
  'INVALID_BUDGET_INPUT',
  'INVALID_EXTERNAL_RECORD',
  'INVALID_DEDUPE_KEY',
  'GOAL_ARCHIVED',
  'INVALID_EVIDENCE_LINK',
  'OBJECTIVE_VERSION_NOT_FOUND',
  'OBJECTIVE_VERSION_STALE',
  'EVIDENCE_SCOPE_MISMATCH',
  'EVIDENCE_OBJECTIVE_CONFLICT',
])

export class GoalApiError extends Error {
  readonly code: string | null
  readonly status: number

  constructor(message: string, code: string | null, status: number) {
    super(message)
    this.name = 'GoalApiError'
    this.code = code
    this.status = status
  }
}

function readError(response: TransportResponse): { code: string | null; message: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(response.text)
  } catch {
    return { code: null, message: '请求失败，请稍后重试' }
  }
  const detail = (parsed as { detail?: unknown } | null)?.detail
  const record = (detail && typeof detail === 'object' ? detail : null) as {
    code?: unknown
    message?: unknown
  } | null
  const rawCode = record?.code
  const code = typeof rawCode === 'string' && KNOWN_CODES.has(rawCode) ? rawCode : null
  const message =
    typeof record?.message === 'string'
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
    throw new GoalApiError(createApiError(code ?? undefined, message).message, code, response.status)
  }
  if (!response.text) {
    return undefined as T
  }
  return JSON.parse(response.text) as T
}

function goalPath(goalId: string): string {
  return `/api/goals/${encodeURIComponent(goalId)}`
}

export function listGoals(
  options: { lifecycleStatus?: LifecycleStatus; signal?: AbortSignal } = {},
): Promise<GoalList> {
  return request<GoalList>('GET', '/api/goals', {
    ...(options.lifecycleStatus ? { query: { lifecycle: options.lifecycleStatus } } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
  })
}

export function getGoal(goalId: string, signal?: AbortSignal): Promise<GoalDetail> {
  return request<GoalDetail>('GET', goalPath(goalId), { signal })
}

export function createGoal(input: CreateGoalInput, signal?: AbortSignal): Promise<GoalDetail> {
  return request<GoalDetail>('POST', '/api/goals', { json: input, signal })
}

export function updateGoalIntent(
  goalId: string,
  input: UpdateIntentInput,
  signal?: AbortSignal,
): Promise<GoalWrite> {
  return request<GoalWrite>('POST', `${goalPath(goalId)}/intent`, { json: input, signal })
}

export function changeGoalLifecycle(
  goalId: string,
  input: { status: LifecycleStatus; note?: string | null; expectedStatus?: LifecycleStatus },
  signal?: AbortSignal,
): Promise<GoalWrite> {
  return request<GoalWrite>('POST', `${goalPath(goalId)}/lifecycle`, {
    json: input,
    signal,
  })
}

/**
 * 显式追加一次完成条件确认（ADR 2026-11-08 方案 A）。
 *
 * `expectedIntentVersionNo` 必须来自**刚读到的** `GoalDetail.intent.versionNo`：
 * 它是「用户确认的是哪一版」的断言，猜一个值等于伪造那次确认。本函数不读版本，
 * 也不提供默认值。`expectedConfirmationNo` 是可选的「我看到的确认序号」前置校验，
 * 读取投影里没有这个字段，所以调用方按需显式传入。
 */
export function confirmGoalCompletion(
  goalId: string,
  input: { expectedIntentVersionNo: number; expectedConfirmationNo?: number },
  signal?: AbortSignal,
): Promise<CompletionConfirmationWrite> {
  return request<CompletionConfirmationWrite>(
    'POST',
    `${goalPath(goalId)}/completion-confirmation`,
    { json: input, signal },
  )
}

export function createGoalCapability(
  goalId: string,
  input: { name: string; description?: string | null; sortOrder?: number },
  signal?: AbortSignal,
): Promise<GoalCapability> {
  return request<GoalCapability>('POST', `${goalPath(goalId)}/capabilities`, {
    json: input,
    signal,
  })
}

export function createGoalPhase(
  goalId: string,
  input: {
    name: string
    description?: string | null
    status?: PhaseStatus
    sortOrder?: number
    startOn?: string | null
    endOn?: string | null
  },
  signal?: AbortSignal,
): Promise<GoalPhase> {
  return request<GoalPhase>('POST', `${goalPath(goalId)}/phases`, { json: input, signal })
}

export function proposePlan(
  goalId: string,
  input: { title: string; summary?: string | null; tasks?: PlanTaskInput[] },
  signal?: AbortSignal,
): Promise<{ status: 'applied'; proposal: PlanRevision; goal: GoalDetail }> {
  return request('POST', `${goalPath(goalId)}/plans`, { json: input, signal })
}

export function acceptPlan(
  goalId: string,
  revisionId: string,
  signal?: AbortSignal,
): Promise<{ status: 'applied' | 'already_applied'; revision: PlanRevision; goal: GoalDetail }> {
  return request('POST', `${goalPath(goalId)}/plans/${encodeURIComponent(revisionId)}/accept`, {
    json: {},
    signal,
  })
}

export function listPlanTasks(
  goalId: string,
  revisionId: string,
  signal?: AbortSignal,
): Promise<{ planRevisionId: string; goalId: string; revisionNo: number | null; tasks: PlanTask[] }> {
  return request('GET', `${goalPath(goalId)}/plans/${encodeURIComponent(revisionId)}/tasks`, {
    signal,
  })
}

export function updatePlanTask(
  goalId: string,
  taskId: string,
  input: {
    status?: TaskStatus
    title?: string
    description?: string | null
    dueOn?: string | null
    estimatedMinutes?: number | null
    expectedStatus?: TaskStatus
  },
  signal?: AbortSignal,
): Promise<PlanTaskWrite> {
  return request<PlanTaskWrite>(
    'POST',
    `${goalPath(goalId)}/plan-tasks/${encodeURIComponent(taskId)}`,
    { json: input, signal },
  )
}

// ---------------------------------------------------------------------------
// W5-06: self-reported learning outside the app (parse first, then one write)
// ---------------------------------------------------------------------------

export type ReportQuantity = {
  value: number
  unit: string
  span: string
}

export type ExternalReportParse = {
  parserVersion: string
  occurredOn: string | null
  occurredOnSource: string | null
  durationMinutes: number | null
  durationParts: { minutes: number; span: string }[]
  topics: string[]
  quantities: ReportQuantity[]
  accuracyPercent: number | null
  reportedPercentages: number[]
  reportedScores: number[]
  unparsedText: string | null
  assumptions: string[]
  ambiguities: string[]
  sourceType: 'user_report'
  verification: 'not_verified'
  capabilityClaim: null
}

export type ExternalReportRecord = {
  id: string
  activityId: string | null
  rawText: string
  parsed: Record<string, unknown>
  occurredOn: string | null
  timezone: string | null
  reportedAt: string
  /**
   * Where the learner said they learned it (#118). The server always sends it;
   * `null` means "not recorded". Optional only so a response fixture written
   * before the field existed still type-checks.
   */
  platform?: string | null
  /**
   * The original page, when there is one (#118). Same rule: the server always
   * sends it, `null` means "not recorded".
   */
  sourceUrl?: string | null
  sourceType: 'user_report'
  dedupeKey: string
  createdAt: string
  verification: 'not_verified'
}

export type ExternalReportWrite = {
  status: 'applied' | 'already_applied'
  parse: ExternalReportParse
  activity: {
    id: string
    activityKind: string
    goalIds: string[]
    status: string
    resources: { kind: string; id: string; revision: string | null }[]
  }
  record: ExternalReportRecord
  verification: 'not_verified'
  capabilityClaim: null
}

export type RecordExternalReportInput = {
  rawText: string
  dedupeKey: string
  occurredOn?: string | null
  timezone?: string | null
  reportedAt?: string | null
  activityId?: string | null
  resourceRef?: { kind: string; id: string; revision?: string | null } | null
  durationMinutes?: number | null
  topics?: string[] | null
  referenceDate?: string | null
  /** Optional provenance (#118); blank or omitted means "not recorded". */
  platform?: string | null
  sourceUrl?: string | null
}

export function parseExternalReport(
  input: { rawText: string; referenceDate?: string | null },
  signal?: AbortSignal,
): Promise<ExternalReportParse> {
  return request<ExternalReportParse>('POST', '/api/external-learning-reports/parse', {
    json: input,
    signal,
  })
}

export function recordExternalReport(
  input: RecordExternalReportInput,
  signal?: AbortSignal,
): Promise<ExternalReportWrite> {
  return request<ExternalReportWrite>('POST', '/api/external-learning-reports', {
    json: input,
    signal,
  })
}

export type ExternalLearningRecordWrite = {
  status: 'applied' | 'already_applied'
  activity: ExternalReportWrite['activity']
  record: ExternalReportRecord
}

export function createExternalLearningRecord(
  input: {
    rawText: string
    dedupeKey: string
    parsed?: Record<string, unknown>
    /** Optional provenance (#118); blank or omitted means "not recorded". */
    platform?: string | null
    sourceUrl?: string | null
  },
  signal?: AbortSignal,
): Promise<ExternalLearningRecordWrite> {
  return request<ExternalLearningRecordWrite>('POST', '/api/external-learning-records', {
    json: {
      rawText: input.rawText,
      dedupeKey: input.dedupeKey,
      ...(input.parsed !== undefined ? { parsed: input.parsed } : {}),
      ...(input.platform !== undefined ? { platform: input.platform } : {}),
      ...(input.sourceUrl !== undefined ? { sourceUrl: input.sourceUrl } : {}),
    },
    signal,
  })
}

export function getExternalLearningRecord(
  recordId: string,
  signal?: AbortSignal,
): Promise<ExternalReportRecord> {
  return request<ExternalReportRecord>(
    'GET',
    `/api/external-learning-records/${encodeURIComponent(recordId)}`,
    { signal },
  )
}

// ---------------------------------------------------------------------------
// W5-07: read-only progress projection (four independent components)
// ---------------------------------------------------------------------------

export type ActivityCompletion = {
  kind: 'activity_completion'
  activities: number
  byStatus: Record<string, number>
  byKind: Record<string, number>
  activitiesWithDuration: number
  recordedMinutes: number | null
  observations: number
  note: string
  combinedWithOthers: false
}

export type TaskCompletion = {
  kind: 'task_completion'
  planRevisionNo: number | null
  planRevisionId?: string
  tasks: number
  byStatus: Record<string, number>
  tasksWithEstimate?: number
  note: string
  combinedWithOthers: false
}

export type SelfReportClaim = {
  recordId: string
  reportedAt: string
  occurredOn: string | null
  sourceType: 'user_report'
  verification: 'not_verified'
  accuracyPercent: number | null
  reportedPercentages: number[]
  durationMinutes: number | null
  topics: string[]
  parserVersion: string | null
  masteryPercent: null
}

export type SelfReportProgress = {
  kind: 'self_report'
  records: number
  recentClaims: SelfReportClaim[]
  reportedPercentages: number[]
  sourceType: 'user_report'
  verification: 'not_verified'
  note: string
  combinedWithOthers: false
}

export type EvidenceObjectiveProfile = {
  objectiveId?: string
  objectiveVersionId: string
  status: 'bounded_profile' | 'unavailable'
  supported?: boolean
  contested?: boolean
  coverageStatus?: string
  supportingCount?: number
  counterCount?: number
  /** The exact Attempts behind the counts: the goal reads the same evidence. */
  supportingAttemptIds?: string[]
  counterAttemptIds?: string[]
  limitations?: string[]
  masteryPercent?: null
}

export type EvidenceConclusion = {
  kind: 'evidence_conclusion'
  status: 'not_established' | 'sealed_model_present'
  goalVersionId?: string
  goalVersionNo?: number
  goalVersionCount?: number
  objectiveProfiles: EvidenceObjectiveProfile[]
  combinedPercentage: null
  limitations: string[]
  note: string
  combinedWithOthers: false
}

export type GoalProgress = {
  projectionVersion: string
  readOnly: true
  goal: {
    id: string
    intentStatus: 'current' | 'missing'
    intentVersionNo: number | null
    name: string | null
    shortName: string | null
    goalKind: GoalKind | null
    deadline: string | null
    weeklyBudgetMinutes: number | null
    lifecycleStatus: LifecycleStatus | 'unspecified'
    capabilityNames: string[]
    phaseNames: string[]
  }
  progress: {
    activityCompletion: ActivityCompletion
    taskCompletion: TaskCompletion
    selfReport: SelfReportProgress
    evidenceConclusion: EvidenceConclusion
  }
  components: string[]
  combinedPercentage: null
  limitations: string[]
}

export type ProgressOverviewEntry = {
  goalId: string
  intentStatus: 'current' | 'missing'
  name: string | null
  shortName: string | null
  goalKind: GoalKind | null
  deadline: string | null
  weeklyBudgetMinutes: number | null
  lifecycleStatus: LifecycleStatus | 'unspecified'
  activityCompletion: { kind: 'activity_completion'; activities: number }
  taskCompletion: { kind: 'task_completion'; planRevisionNo: number | null; tasks: number; done: number }
  selfReport: { kind: 'self_report'; records: number; verification: 'not_verified' }
  evidenceConclusion: {
    kind: 'evidence_conclusion'
    status: 'not_established' | 'sealed_model_present'
    sealedGoalVersionCount: number
    combinedPercentage: null
  }
}

export type ProgressOverview = {
  projectionVersion: string
  readOnly: true
  goals: ProgressOverviewEntry[]
  total: number
  components: string[]
  combinedPercentage: null
  externalRecords: { total: number; linked: number; unlinked: number }
  limitations: string[]
}

export type BudgetGoal = {
  goalId: string
  name: string | null
  lifecycleStatus: LifecycleStatus | 'unspecified'
  deadline: string | null
  weeklyBudgetMinutes: number | null
  intentVersionNo: number | null
}

export type BudgetConflict = {
  code: 'weekly_budget_exceeds_available_time'
  committedMinutes: number
  availableMinutes: number
  overageMinutes: number
  detail: string
  goalIds: string[]
}

export type BudgetSuggestion = {
  code: string
  goalId?: string
  message: string
  fromMinutes?: number
  toMinutes?: number
  reductionMinutes?: number
  deadlineUnchanged?: string | null
}

export type BudgetConflictResult = {
  projectionVersion: string
  readOnly: true
  status: 'conflict' | 'no_conflict' | 'unknown_available_time' | 'no_budgeted_goals'
  goals: BudgetGoal[]
  budgetedGoals: BudgetGoal[]
  unbudgetedGoals: BudgetGoal[]
  committedWeeklyMinutes: number
  availableWeeklyMinutes: number | null
  headroomMinutes?: number
  deadlinesUnchanged: true
  note: string
  conflicts: BudgetConflict[]
  suggestions: BudgetSuggestion[]
}

export function getGoalProgress(goalId: string, signal?: AbortSignal): Promise<GoalProgress> {
  return request<GoalProgress>('GET', `${goalPath(goalId)}/progress`, { signal })
}

export function getGoalsProgress(signal?: AbortSignal): Promise<ProgressOverview> {
  return request<ProgressOverview>('GET', '/api/goals/progress', { signal })
}

/**
 * 可关联的已有能力版本（已密封）。
 *
 * 只读、与具体目标无关：新建目标前就要能选。有资料的版本 `linkable` 为假时
 * `freshness` 说明原因（资料已重新解析），列表仍显示它，而不是让它凭空消失。
 * 无资料版本（#719）`documentIds` 为空、`linkable` 为真：它的边身份是版本自身。
 */
export type EvidenceCandidate = {
  objectiveVersionId: string
  objectiveId: string
  versionNo: number
  actionText: string
  contentText: string
  documentIds: string[]
  documentTitles: string[]
  learningUnitCount: number
  freshness: 'current' | 'stale' | 'unavailable' | 'unknown' | 'not_applicable'
  linkable: boolean
  claimProfile: {
    status: 'bounded_profile'
    supported: boolean
    contested: boolean
    coverageStatus: string
    supportingCount: number
    counterCount: number
    limitations: string[]
    masteryPercent: null
  } | null
}

export type EvidenceCandidateList = {
  readOnly: true
  candidates: EvidenceCandidate[]
  total: number
  limit: number
  limitations: string[]
  note: string
}

export function listEvidenceCandidates(signal?: AbortSignal): Promise<EvidenceCandidateList> {
  return request<EvidenceCandidateList>('GET', '/api/goals/evidence-candidates', { signal })
}

export type EvidenceLinkInput = {
  /** Already sealed capability versions the user picked by hand. */
  objectiveVersionIds: string[]
  /**
   * The material scope the goal covers; every chosen material version must sit
   * inside it. Empty is legal when every chosen version is material-free (#719):
   * then the edge identity is the version itself, not a document.
   */
  documentIds: string[]
}

export type EvidenceLinkWrite = {
  status: 'applied' | 'unchanged'
  goalVersion: {
    id: string
    goalId: string
    versionNo: number
    outcomeText: string
    mode: 'exam' | 'mastery'
    deadline: string | null
    scopeJson: string
    sealedAt: string | null
    objectiveBindings: { goalVersionId: string; objectiveId: string; objectiveVersionId: string }[]
  }
  goal: GoalDetail
}

/**
 * 显式把已有能力版本关联到目标（#392）。
 *
 * 关联本身不产生证据：它只声明“这个目标的证据栏读这几个版本”。同一组版本重发
 * 返回 `unchanged`，不会堆出重复的历史版本。
 */
export function linkGoalEvidence(
  goalId: string,
  input: EvidenceLinkInput,
  signal?: AbortSignal,
): Promise<EvidenceLinkWrite> {
  return request<EvidenceLinkWrite>('POST', `${goalPath(goalId)}/evidence-links`, {
    json: input,
    signal,
  })
}

export function getBudgetConflicts(
  availableWeeklyMinutes: number | null,
  signal?: AbortSignal,
): Promise<BudgetConflictResult> {
  return request<BudgetConflictResult>('GET', '/api/goals/budget-conflicts', {
    ...(availableWeeklyMinutes !== null
      ? { query: { availableWeeklyMinutes: String(availableWeeklyMinutes) } }
      : {}),
    signal,
  })
}
