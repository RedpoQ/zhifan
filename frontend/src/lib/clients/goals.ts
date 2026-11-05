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
  'INVALID_PLAN_TASK',
  'INVALID_PLAN_TRANSITION',
  'INVALID_PHASE_STATUS',
  'GOAL_ARCHIVED',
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
