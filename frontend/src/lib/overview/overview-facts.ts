/**
 * 概览首屏的派生规则（纯函数，无请求、无状态）。
 *
 * 首屏只回答两件事：**现在做这一件**（主行动槽）与**凭什么**（依据行）。
 * 所以这里只允许两类输入：读到的事实（会话 / 排期 / 资料 / 目标）和本机的
 * 会话指针 ID。由此推出三条约束：
 *
 * - **不排序队列、不预测到期、不算掌握度**：到期只数「`state = scheduled` 且
 *   排期日期 ≤ 今天」的条数，分母就是本次读取上限；
 * - **窗口不是全量**：会话（10 条）与排期（50 条）都是 `LIMIT n` 的窗口，满员时
 *   只能陈述「本次读到的 N 条」，不得断言「服务端没有」（同 `next-step.ts` 的
 *   `truncated` 判据）；
 * - **读不到就不派生**：任一侧读取失败且无法从另一侧得出结论时返回
 *   `unreadable`，由调用方显示降级文案。宁可不给建议，也不给一个看起来能点的
 *   假按钮（`DECISION_UX_DIRECTION.md` §4.3）；
 * - **依据只能由输入事实拼接**：目标下一步的句子必须能回指计划项状态或
 *   `planRevisionNo` / `intentStatus` / `completionConfirmation` 某个真实字段。
 */

import type { DocumentListItem } from '@/lib/api-types'
import type { GoalDetail, GoalSummary, PlanTask } from '@/lib/clients/goals'
import type { ReviewSchedule, ReviewSession } from '@/lib/clients/review'
import { calendarDayDelta } from '@/lib/local-date'
import { dueDateLabel } from '@/lib/review/review-facts'

/** 一次读取的结果。概览的每个数据源各自持有一份，互不牵连。 */
export type ReadState<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

/** 会话列表的读取上限。写在界面上，因为「进行中 / 待开始 / 已结束」只在这 N 条里数。 */
export const SESSION_READ_LIMIT = 10

/** 排期列表的读取上限。到期条数的分母上界就是它。 */
export const SCHEDULE_READ_LIMIT = 50

/**
 * 一个 `LIMIT n` 窗口是不是「满员」，也就是可能还有记录没读到。
 *
 * 唯一判据：**条数达到请求上限**。满员时只能陈述本次读到的这一窗口；不满员就说明
 * 这就是全部——这时说「服务端没有」才是真话。判据与
 * `lib/workspace/next-step.ts#noteReviewSteps` 的 `truncated` 是同一份，因此
 * 不同的读取上限（概览 10/50、复习页 20/50）共用这一个函数，不各写一遍 `>=`。
 */
export function windowTruncated(items: readonly unknown[], limit: number): boolean {
  return items.length >= limit
}

/**
 * 会话窗口是不是满员。接口按 `created_at DESC, id DESC LIMIT n` 返回
 * （`review_session_repository.py`），截断时没读到的是**更早**的记录。
 */
export function sessionWindowTruncated(sessions: readonly ReviewSession[]): boolean {
  return windowTruncated(sessions, SESSION_READ_LIMIT)
}

/**
 * 排期窗口同理，且方向相反：`list_schedules` 按 `due_at` 升序（无日期最后）返回，
 * 截断时留下的是**最早到期**的那些，没读到的是**更晚到期 / 无日期**的排期。
 */
export function scheduleWindowTruncated(schedules: readonly ReviewSchedule[]): boolean {
  return windowTruncated(schedules, SCHEDULE_READ_LIMIT)
}

/**
 * 读取单个目标计划项的接口路径（来源行与失败依据共用一份，避免两处写法漂移）。
 * 这里不带真实 id：界面上写的是「哪个接口」，不是某一次调用的 URL。
 */
export const PLAN_READ_PATH = 'GET /api/goals/{goalId}'

export type SessionCounts = {
  active: number
  prepared: number
  finished: number
  total: number
}

/** 会话按状态分组。`completed` 与 `abandoned` 都只表示活动结束，合到「已结束」。 */
export function sessionCounts(sessions: readonly ReviewSession[]): SessionCounts {
  const counts: SessionCounts = { active: 0, prepared: 0, finished: 0, total: sessions.length }
  for (const session of sessions) {
    if (session.state === 'active') counts.active += 1
    else if (session.state === 'prepared') counts.prepared += 1
    else counts.finished += 1
  }
  return counts
}

export type DueFacts = {
  /** `state = scheduled` 且排期日期 ≤ 今天的条数。 */
  due: number
  /** 本次读到的 `scheduled` 排期条数。 */
  scheduled: number
  /** 读到但解析不出日历日的排期条数：不猜日期，单独说。 */
  undated: number
}

/**
 * 一条排期在「今天」的三种真实归属：`due`（日期已到）、`later`（日期未到）、
 * `undated`（读到但解析不出日历日）。不是 `scheduled` 的排期（`reviewed` /
 * `deferred` / `ignored`）不参与到期计数，返回 `null`。
 *
 * 只有日历日比较（`dueDateLabel` 取日期、`calendarDayDelta` 求差），所以 `dueAt`
 * 是 `YYYY-MM-DD` 还是完整 ISO 都得到同一个答案；解析不出日期的一律记成
 * `undated`，**不**当成「今天到期」，也**不**当成 0。
 */
function dueBucketOf(
  schedule: ReviewSchedule,
  todayLocalDate: string,
): 'due' | 'later' | 'undated' | null {
  if (schedule.state !== 'scheduled') return null
  const label = dueDateLabel(schedule.dueAt, todayLocalDate)
  if (!label) return 'undated'
  return calendarDayDelta(todayLocalDate, label.date) <= 0 ? 'due' : 'later'
}

/**
 * 已到期的那几条排期本身（不只是条数）。
 *
 * 与 {@link dueFacts} 共用同一个判据（`dueBucketOf`）：需要「哪几条到期」的地方
 * 不必再自己写一遍日期比较，条数与列表永远对得上。
 */
export function dueScheduleRows(
  schedules: readonly ReviewSchedule[],
  todayLocalDate: string,
): ReviewSchedule[] {
  return schedules.filter((schedule) => dueBucketOf(schedule, todayLocalDate) === 'due')
}

/** 到期事实。`due` 的条数与 `dueScheduleRows(...).length` 恒等。 */
export function dueFacts(
  schedules: readonly ReviewSchedule[],
  todayLocalDate: string,
): DueFacts {
  let due = 0
  let scheduled = 0
  let undated = 0

  for (const schedule of schedules) {
    const bucket = dueBucketOf(schedule, todayLocalDate)
    if (bucket === null) continue
    scheduled += 1
    if (bucket === 'undated') undated += 1
    else if (bucket === 'due') due += 1
  }

  return { due, scheduled, undated }
}

/**
 * 到期事实的**观测**：`dueFacts` 的读数加上「这个读数覆盖了多少」。
 *
 * `truncated` 为真时 `due` 是下界：调用方只能说「本次读到的 N 条里没有到期」，
 * 不能说「没有到期」。
 */
export type DueObservation = DueFacts & { truncated: boolean }

/** 排期一侧的读取结果：读不到 / 读取中都不等于「没有到期」。 */
export type DueRead =
  | { status: 'ready'; facts: DueObservation }
  | { status: 'loading' }
  | { status: 'error' }

/**
 * 主行动槽的内容。
 *
 * 三种可执行状态各对应一条真实落点，`kind` 与界面上的主按钮一一对应：
 * `review` → 去复习（`/review`）、`resume` → 继续上次（`/analysis/:id`）、
 * `import` → 导入资料（`/upload`）。另外两种不是建议，而是**没有建议**：
 * `loading` 与 `unreadable`。
 *
 * 每种可执行状态都把**依据所需的事实**带上（窗口是否满员、到期读数、指针为什么
 * 没构成「继续上次」），因为依据句只能由这些真实字段拼接，不能由调用方再猜一遍。
 */
export type PrimaryAction =
  | { kind: 'loading' }
  | { kind: 'unreadable'; message: string }
  | {
      kind: 'review'
      /** 触发槽位的会话；只因为「有到期排期」而进复习时为 `null`。 */
      session: ReviewSession | null
      /** 会话窗口里的状态计数；会话列表读不到时为 `null`（不填 0）。 */
      counts: SessionCounts | null
      /** 本次读到的到期事实（与块 ① 同一份 `dueFacts`）；排期读不到时为 `null`。 */
      due: DueObservation | null
      /** 会话窗口满员：`counts` 只覆盖本次读到的会话。 */
      sessionsTruncated: boolean
    }
  | {
      kind: 'resume'
      document: DocumentListItem
      /** 会话窗口满员：可能还有更早的待处理会话没读到。 */
      sessionsTruncated: boolean
    }
  | {
      kind: 'import'
      documentsKnownEmpty: boolean
      /** 指针为什么没构成「继续上次」：三种真实原因各有一句依据。 */
      pointer: PointerReason
      /** 本次读到的会话条数与窗口事实（会话一侧在这里必然已读到）。 */
      sessionsRead: number
      sessionsTruncated: boolean
      /** 排期一侧的事实：读不到 / 读取中都记成「不知道」，不记成「没有到期」。 */
      due: DueRead
    }

/**
 * 「继续上次」没有成立的真实原因：
 * `none` = 本机没有记录当前资料；`missing` = 记录的资料已不在服务端列表里；
 * `not-ready` = 资料还在列表里，但还没解析完（`status !== 'ready'`）。
 */
export type PointerReason = 'none' | 'missing' | 'not-ready'

export type PrimaryActionInput = {
  sessions: ReadState<readonly ReviewSession[]>
  /** 已加载的排期：到期是主行动槽的事实之一，不是页面自己的装饰。 */
  schedules: ReadState<readonly ReviewSchedule[]>
  /** 本次渲染的本地日历日（`lib/local-date`），到期比较只用它。 */
  todayLocalDate: string
  documents: ReadState<{ documents: readonly DocumentListItem[]; total: number }>
  /** 本机会话指针里的资料 ID（`lib/document-session.ts`）。 */
  currentDocumentId: string | null
}

/**
 * 槽决策，优先级固定（`DECISION_UX_DIRECTION.md` §2/§4.4）：
 *
 * 1. 有 `prepared` / `active` 复习会话 → 去复习；
 * 2. 否则有到期排期（`state = scheduled` 且日期 ≤ 今天）→ 去复习；
 * 3. 否则指针指向的资料仍在服务端列表里且 `ready` → 继续上次；
 * 4. 否则 → 导入资料。
 *
 * 到期判据**只有 `dueFacts` 一份**（块 ① 用的是同一个函数），所以槽位说的
 * 「到期 N 条」和屏幕上那块数字永远一致。
 *
 * 三条边界：会话窗口满员（`truncated`）时不得断言「服务端没有待处理会话」；
 * 排期读不到或窗口满员时不得断言「没有到期」；会话列表失败但文档一侧仍能给出
 * 「继续上次」时照常给（不因为另一个接口坏了就把已知的事也藏起来）；两侧都失败则
 * `unreadable`。
 */
export function derivePrimaryAction({
  sessions,
  schedules,
  todayLocalDate,
  documents,
  currentDocumentId,
}: PrimaryActionInput): PrimaryAction {
  const counts = sessions.status === 'ready' ? sessionCounts(sessions.data) : null
  const sessionsTruncated = sessions.status === 'ready' && sessionWindowTruncated(sessions.data)
  const due: DueObservation | null =
    schedules.status === 'ready'
      ? { ...dueFacts(schedules.data, todayLocalDate), truncated: scheduleWindowTruncated(schedules.data) }
      : null

  if (sessions.status === 'ready') {
    const pending = sessions.data.filter(
      (session) => session.state === 'active' || session.state === 'prepared',
    )
    if (pending.length > 0) {
      const session = [...pending].sort(byPendingPriority)[0]
      return { kind: 'review', session, counts, due, sessionsTruncated }
    }
  }

  // 到期与待处理同等：都是「去复习」。计数直接来自上面的 `dueFacts`。
  if (due && due.due > 0) {
    return { kind: 'review', session: null, counts, due, sessionsTruncated }
  }

  if (documents.status === 'ready' && currentDocumentId) {
    const document =
      documents.data.documents.find((item) => item.id === currentDocumentId) ?? null
    if (document && document.status === 'ready') {
      return { kind: 'resume', document, sessionsTruncated }
    }
  }

  const failure = sessions.status === 'error' ? sessions : documents.status === 'error' ? documents : null
  if (failure) return { kind: 'unreadable', message: failure.message }

  if (sessions.status === 'loading' || documents.status === 'loading') return { kind: 'loading' }

  // 走到这里：会话与资料两侧都已读到，排期可能读到 / 读取中 / 读不到。
  const documentsKnownEmpty =
    documents.status === 'ready' && documents.data.total === 0 && documents.data.documents.length === 0
  const pointer: PointerReason = !currentDocumentId
    ? 'none'
    : documents.status === 'ready' &&
        documents.data.documents.some((item) => item.id === currentDocumentId)
      ? 'not-ready'
      : 'missing'

  return {
    kind: 'import',
    documentsKnownEmpty,
    pointer,
    sessionsRead: sessions.status === 'ready' ? sessions.data.length : 0,
    sessionsTruncated,
    due: due ? { status: 'ready', facts: due } : { status: schedules.status === 'loading' ? 'loading' : 'error' },
  }
}

/** `active` 先于 `prepared`；同组内建档更早的先（`DESIGN_B_TASK_FIRST.md` §7.2）。 */
function byPendingPriority(a: ReviewSession, b: ReviewSession): number {
  const rank = (session: ReviewSession) => (session.state === 'active' ? 0 : 1)
  return rank(a) - rank(b) || a.createdAt.localeCompare(b.createdAt)
}

/** 目标计划项的读取结果。本页最多为**一个**目标读计划（`DESIGN_B_TASK_FIRST.md` §7.1 规则 10）。 */
export type PlanDetailState =
  | { status: 'none' }
  | { status: 'loading'; goalId: string }
  | { status: 'ready'; goalId: string; data: GoalDetail }
  | { status: 'error'; goalId: string; message: string }

/**
 * 本页要读计划项的那个目标：优先 `active` / `paused` 且已有已采纳计划的，
 * 否则任何已有已采纳计划的。返回 `null` 表示这一屏不需要读计划项——
 * 「最多 1 次 `getGoal`」是这一屏的读取边界，不是可选优化。
 */
export function pickPlanGoalId(goals: readonly GoalSummary[]): string | null {
  const withPlan = goals.filter((goal) => goal.planRevisionNo !== null)
  const active = withPlan.find(
    (goal) => goal.lifecycleStatus === 'active' || goal.lifecycleStatus === 'paused',
  )
  return (active ?? withPlan[0])?.id ?? null
}

export type GoalNextStep = {
  action: string
  basis: string
}

/** 计划项状态的机器值：依据行必须说原始状态，不翻译成「快做完了」这类判断。 */
function statusOf(task: PlanTask): string {
  return task.status
}

/**
 * 一个目标的下一步与依据。
 *
 * 顺序就是「先补结构、再谈推进」：意图缺失 → 完成条件要重新确认 → 没有已采纳
 * 计划 → 计划项真实状态。每一句的依据都能回指一个字段或一条任务状态；
 * 读不到就写读不到，不推测。
 */
export function goalNextStep(goal: GoalSummary, detail: PlanDetailState): GoalNextStep {
  if (goal.intentStatus === 'missing') {
    return {
      action: '补上目标意图（名称与完成条件）',
      basis: '依据：这个目标的 intentStatus 为 missing，还没有意图版本。',
    }
  }

  if (goal.completionConfirmation.status === 'reconfirm_required') {
    return {
      action: '重新确认完成条件',
      basis: '依据：完成条件改过之后还没有重新确认（completionConfirmation.status = reconfirm_required）。',
    }
  }

  if (goal.planRevisionNo === null) {
    return {
      action: '保存并采纳一份计划',
      basis: '依据：planRevisionNo 为空，这个目标还没有已采纳的计划。',
    }
  }

  if (detail.status === 'loading' && detail.goalId === goal.id) {
    return {
      action: '正在读取计划项…',
      basis: `依据：planRevisionNo = ${goal.planRevisionNo}，下一步要等计划项读回来。`,
    }
  }

  if (detail.status === 'error' && detail.goalId === goal.id) {
    return {
      action: '计划读取失败：这里只写计划状态，不猜下一步',
      basis: `依据：${PLAN_READ_PATH} 读取失败（${detail.message}）。`,
    }
  }

  if (detail.status !== 'ready' || detail.goalId !== goal.id) {
    return {
      action: '读不到计划项：本页只读取了一个目标的计划项',
      basis: `依据：planRevisionNo = ${goal.planRevisionNo}，但本页最多为一个目标读计划项（${PLAN_READ_PATH}），这个目标不在其中。`,
    }
  }

  const plan = detail.data.plan
  if (!plan) {
    return {
      action: '计划项读不到：这里不推测下一步',
      basis: `依据：planRevisionNo = ${goal.planRevisionNo}，但详情里没有已采纳计划的任务列表。`,
    }
  }

  const tasks = plan.tasks ?? []
  const inProgress = tasks.find((task) => task.status === 'in_progress')
  if (inProgress) {
    return {
      action: `继续进行中的任务「${inProgress.title}」`,
      basis: `依据：第 ${plan.revisionNo} 版计划里该项任务状态为 ${statusOf(inProgress)}。`,
    }
  }

  const todo = tasks
    .filter((task) => task.status === 'todo')
    .sort((a, b) => a.sortOrder - b.sortOrder)[0]
  if (todo) {
    return {
      action: `开始下一项「${todo.title}」`,
      basis: `依据：第 ${plan.revisionNo} 版计划里没有进行中的任务，下一项状态为 ${statusOf(todo)}。`,
    }
  }

  return {
    action: '核对完成条件，再决定目标状态',
    basis:
      tasks.length === 0
        ? `依据：第 ${plan.revisionNo} 版计划已采纳，但还没有任务项。`
        : `依据：第 ${plan.revisionNo} 版计划的 ${tasks.length} 项任务都已结束（done / skipped / cancelled）。`,
  }
}
