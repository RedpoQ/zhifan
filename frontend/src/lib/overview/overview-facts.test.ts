import { describe, expect, it } from 'vitest'

import type { DocumentListItem } from '@/lib/api-types'
import type { GoalSummary, PlanTask } from '@/lib/clients/goals'
import type { ReviewSchedule, ReviewSession } from '@/lib/clients/review'

import {
  derivePrimaryAction,
  dueFacts,
  goalNextStep,
  pickPlanGoalId,
  SCHEDULE_READ_LIMIT,
  scheduleWindowTruncated,
  SESSION_READ_LIMIT,
  sessionCounts,
  sessionWindowTruncated,
  type PlanDetailState,
  type PrimaryActionInput,
  type ReadState,
} from './overview-facts'

/**
 * 概览首屏派生规则的定向测试。
 *
 * 这里固定的是**规则**（谁先谁后、读到什么才说什么），不是渲染：
 * - 主行动槽的优先级：待处理复习 > 上次资料 > 导入资料；读不到事实就不派生；
 * - 到期条数只在 `scheduled` 且日期 ≤ 今天的范围内数，解析不出日期就单列；
 * - 目标下一步只由计划项真实状态拼接依据，缺什么就说什么缺失。
 */

function document(id: string, status: DocumentListItem['status'] = 'ready'): DocumentListItem {
  return {
    id,
    title: `资料 ${id}`,
    fileName: `${id}.pdf`,
    pageCount: 1,
    chunkCount: 1,
    status,
    createdAt: '2026-11-02T00:00:00Z',
  }
}

function session(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 'session_1',
    scopeKind: 'concept',
    scope: { kind: 'concept', conceptId: 'c1' } as never,
    state: 'active',
    revision: 1,
    activityId: null,
    title: null,
    createdAt: '2026-11-03T00:00:00Z',
    updatedAt: '2026-11-03T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function schedule(overrides: Partial<ReviewSchedule> = {}): ReviewSchedule {
  return {
    id: 'schedule_1',
    sessionId: 'session_1',
    scopeKind: 'concept',
    scope: null,
    dueAt: '2026-11-07',
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision: 1,
    createdAt: '2026-11-03T00:00:00Z',
    updatedAt: '2026-11-03T00:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function goal(overrides: Partial<GoalSummary> = {}): GoalSummary {
  return {
    id: 'goal_1',
    createdAt: '2026-11-01T00:00:00Z',
    intentStatus: 'current',
    name: '通过数据结构考试',
    shortName: '数据结构',
    goalKind: 'exam',
    deadline: null,
    weeklyBudgetMinutes: null,
    intentVersionNo: 1,
    lifecycleStatus: 'active',
    planRevisionNo: null,
    completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
    ...overrides,
  }
}

function task(overrides: Partial<PlanTask> = {}): PlanTask {
  return {
    id: 'task_1',
    planRevisionId: 'plan_1',
    goalId: 'goal_1',
    phaseId: null,
    capabilityId: null,
    title: '第 2 章习题',
    description: '',
    status: 'in_progress',
    sortOrder: 1,
    dueOn: null,
    estimatedMinutes: null,
    completedAt: null,
    createdAt: '2026-11-01T00:00:00Z',
    updatedAt: '2026-11-01T00:00:00Z',
    ...overrides,
  }
}

const READY_SESSIONS = (sessions: ReviewSession[]) => ({ status: 'ready' as const, data: sessions })
const READY_DOCUMENTS = (documents: DocumentListItem[]) => ({
  status: 'ready' as const,
  data: { documents, total: documents.length },
})
const READY_SCHEDULES = (schedules: ReviewSchedule[]) => ({ status: 'ready' as const, data: schedules })
const LOADING = { status: 'loading' as const }
const FAILED = { status: 'error' as const, message: '接口不可用' }
const TODAY = '2026-11-07'

/**
 * 默认「排期读到 0 条、窗口未满」的派生调用。
 *
 * `schedules` 与 `todayLocalDate` 仍是**必填**输入：到期是主行动槽的事实之一，
 * 不能靠默认值静默省略；这个包装只是让每个用例只写自己关心的那一侧。
 */
function derive(
  input: Omit<PrimaryActionInput, 'schedules' | 'todayLocalDate'> & {
    schedules?: ReadState<readonly ReviewSchedule[]>
    todayLocalDate?: string
  },
) {
  return derivePrimaryAction({ schedules: READY_SCHEDULES([]), todayLocalDate: TODAY, ...input })
}

/** 10 / 50 条窗口的构造器：满员窗口是本文件的一等用例。 */
function sessionsOf(count: number, overrides: Partial<ReviewSession> = {}): ReviewSession[] {
  return Array.from({ length: count }, (_, index) => session({ id: `s_${index}`, ...overrides }))
}

function schedulesOf(count: number, overrides: Partial<ReviewSchedule> = {}): ReviewSchedule[] {
  return Array.from({ length: count }, (_, index) => schedule({ id: `s_${index}`, ...overrides }))
}

describe('sessionCounts', () => {
  it('splits the four session states into active / prepared / finished', () => {
    expect(
      sessionCounts([
        session({ id: 'a', state: 'active' }),
        session({ id: 'b', state: 'prepared' }),
        session({ id: 'c', state: 'completed' }),
        session({ id: 'd', state: 'abandoned' }),
      ]),
    ).toEqual({ active: 1, prepared: 1, finished: 2, total: 4 })
  })
})

describe('dueFacts', () => {
  it('counts only scheduled dates on or before today, and keeps undated ones separate', () => {
    expect(
      dueFacts(
        [
          schedule({ id: 'today', dueAt: '2026-11-07' }),
          schedule({ id: 'overdue', dueAt: '2026-11-01' }),
          schedule({ id: 'tomorrow', dueAt: '2026-11-08' }),
          schedule({ id: 'undated', dueAt: null }),
          schedule({ id: 'deferred', dueAt: '2026-11-01', state: 'deferred' }),
        ],
        '2026-11-07',
      ),
    ).toEqual({ due: 2, scheduled: 4, undated: 1 })
  })

  it('never guesses a date out of an unparsable dueAt', () => {
    expect(dueFacts([schedule({ dueAt: 'not-a-date' })], '2026-11-07')).toEqual({
      due: 0,
      scheduled: 1,
      undated: 1,
    })
  })
})

describe('derivePrimaryAction', () => {
  it('prefers a pending review session over the recovered scene', () => {
    const action = derive({
      sessions: READY_SESSIONS([session({ state: 'prepared', id: 'b' }), session({ state: 'active', id: 'a' })]),
      documents: READY_DOCUMENTS([document('doc_1')]),
      currentDocumentId: 'doc_1',
    })

    expect(action.kind).toBe('review')
    if (action.kind !== 'review') throw new Error('expected review')
    // active 先于 prepared：进行中的那一轮才是「接着做」。
    expect(action.session?.id).toBe('a')
    expect(action.counts).toEqual({ active: 1, prepared: 1, finished: 0, total: 2 })
  })

  it('recovers the last document only when the server list still has it and it is ready', () => {
    expect(
      derive({
        sessions: READY_SESSIONS([]),
        documents: READY_DOCUMENTS([document('doc_1')]),
        currentDocumentId: 'doc_1',
      }).kind,
    ).toBe('resume')

    // 指针指向的资料已不在列表里：不回退到它。
    expect(
      derive({
        sessions: READY_SESSIONS([]),
        documents: READY_DOCUMENTS([document('doc_1')]),
        currentDocumentId: 'doc_stale',
      }).kind,
    ).toBe('import')

    // 还在解析的资料不是「继续上次」的落点。
    expect(
      derive({
        sessions: READY_SESSIONS([]),
        documents: READY_DOCUMENTS([document('doc_1', 'processing')]),
        currentDocumentId: 'doc_1',
      }).kind,
    ).toBe('import')
  })

  it('falls back to import, flagging whether the emptiness is actually known', () => {
    const knownEmpty = derive({
      sessions: READY_SESSIONS([]),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
    })
    expect(knownEmpty).toEqual({
      kind: 'import',
      documentsKnownEmpty: true,
      pointer: 'none',
      sessionsRead: 0,
      sessionsTruncated: false,
      due: { status: 'ready', facts: { due: 0, scheduled: 0, undated: 0, truncated: false } },
    })

    const unknownEmpty = derive({
      sessions: READY_SESSIONS([]),
      documents: READY_DOCUMENTS([document('doc_1')]),
      currentDocumentId: null,
    })
    expect(unknownEmpty).toEqual({
      kind: 'import',
      documentsKnownEmpty: false,
      pointer: 'none',
      sessionsRead: 0,
      sessionsTruncated: false,
      due: { status: 'ready', facts: { due: 0, scheduled: 0, undated: 0, truncated: false } },
    })
  })

  it('keeps the review action even when the document list failed', () => {
    expect(
      derive({
        sessions: READY_SESSIONS([session({ state: 'active' })]),
        documents: FAILED,
        currentDocumentId: null,
      }).kind,
    ).toBe('review')
  })

  it('derives nothing at all when both read paths failed', () => {
    expect(
      derive({ sessions: FAILED, documents: FAILED, currentDocumentId: null }),
    ).toEqual({ kind: 'unreadable', message: '接口不可用' })
    expect(
      derive({ sessions: FAILED, documents: READY_DOCUMENTS([]), currentDocumentId: null })
        .kind,
    ).toBe('unreadable')
    expect(
      derive({ sessions: LOADING, documents: LOADING, currentDocumentId: null }).kind,
    ).toBe('loading')
  })

  it('sends the slot to review when a schedule is due, even without a pending session', () => {
    const action = derive({
      sessions: READY_SESSIONS([session({ state: 'completed' })]),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
      schedules: READY_SCHEDULES([
        schedule({ id: 'due', dueAt: '2026-11-07' }),
        schedule({ id: 'later', dueAt: '2026-11-09' }),
      ]),
    })

    // 「有到期 **或** 待处理 → 去复习」（`DECISION_UX_DIRECTION.md` §2/§4.4）。
    expect(action.kind).toBe('review')
    if (action.kind !== 'review') throw new Error('expected review')
    // 只因为到期进复习：没有触发它的会话，条数与页面用同一份 `dueFacts`。
    expect(action.session).toBeNull()
    expect(action.due).toEqual({ due: 1, scheduled: 2, undated: 0, truncated: false })
  })

  it('prefers a pending session over a due schedule, and still reports the due count', () => {
    const action = derive({
      sessions: READY_SESSIONS([session({ state: 'prepared' })]),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
      schedules: READY_SCHEDULES([schedule({ dueAt: '2026-11-06' })]),
    })

    expect(action.kind).toBe('review')
    if (action.kind !== 'review') throw new Error('expected review')
    expect(action.session?.id).toBe('session_1')
    expect(action.due?.due).toBe(1)
  })

  it('never reads a full session window as the whole server', () => {
    const action = derive({
      sessions: READY_SESSIONS(sessionsOf(SESSION_READ_LIMIT, { state: 'completed' })),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
    })

    expect(action.kind).toBe('import')
    if (action.kind !== 'import') throw new Error('expected import')
    // 满员 ⇒ 更早的会话没读到：调用方只能陈述窗口，不得断言「没有」。
    expect(action.sessionsRead).toBe(SESSION_READ_LIMIT)
    expect(action.sessionsTruncated).toBe(true)
  })

  it('names the three real reasons a pointer did not become “继续上次”', () => {
    const pointerOf = (
      documents: ReturnType<typeof READY_DOCUMENTS>,
      currentDocumentId: string | null,
    ) => {
      const action = derive({ sessions: READY_SESSIONS([]), documents, currentDocumentId })
      if (action.kind !== 'import') throw new Error('expected import')
      return action.pointer
    }

    expect(pointerOf(READY_DOCUMENTS([]), null)).toBe('none')
    // 指针指向的资料已不在列表里。
    expect(pointerOf(READY_DOCUMENTS([document('doc_1')]), 'doc_stale')).toBe('missing')
    // 资料还在列表里，但没 ready（刚上传 / 解析中）。
    expect(pointerOf(READY_DOCUMENTS([document('doc_1', 'processing')]), 'doc_1')).toBe('not-ready')
  })

  it('does not claim “没有到期” when the schedule read is unknown', () => {
    // 排期读不到不阻止「继续上次」：那一侧的事不因此被藏起来。
    expect(
      derive({
        sessions: READY_SESSIONS([]),
        documents: READY_DOCUMENTS([document('doc_1')]),
        currentDocumentId: 'doc_1',
        schedules: FAILED,
      }).kind,
    ).toBe('resume')

    const importAction = derive({
      sessions: READY_SESSIONS([]),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
      schedules: FAILED,
    })
    expect(importAction.kind).toBe('import')
    if (importAction.kind !== 'import') throw new Error('expected import')
    expect(importAction.due).toEqual({ status: 'error' })
  })

  it('reports a full schedule window as a lower bound, not as “no due”', () => {
    const action = derive({
      sessions: READY_SESSIONS([]),
      documents: READY_DOCUMENTS([]),
      currentDocumentId: null,
      schedules: READY_SCHEDULES(schedulesOf(SCHEDULE_READ_LIMIT, { dueAt: '2026-11-20' })),
    })

    expect(action.kind).toBe('import')
    if (action.kind !== 'import') throw new Error('expected import')
    expect(action.due).toEqual({
      status: 'ready',
      facts: { due: 0, scheduled: SCHEDULE_READ_LIMIT, undated: 0, truncated: true },
    })
  })
})

describe('window truncation', () => {
  it('flags a session list that reached the read limit', () => {
    expect(sessionWindowTruncated([])).toBe(false)
    expect(sessionWindowTruncated(sessionsOf(SESSION_READ_LIMIT - 1))).toBe(false)
    expect(sessionWindowTruncated(sessionsOf(SESSION_READ_LIMIT))).toBe(true)
  })

  it('flags a schedule list that reached the read limit', () => {
    expect(scheduleWindowTruncated([])).toBe(false)
    expect(scheduleWindowTruncated(schedulesOf(SCHEDULE_READ_LIMIT - 1))).toBe(false)
    expect(scheduleWindowTruncated(schedulesOf(SCHEDULE_READ_LIMIT))).toBe(true)
  })
})

describe('pickPlanGoalId', () => {
  it('reads the plan of at most one goal, preferring an active one with an accepted plan', () => {
    expect(pickPlanGoalId([goal({ id: 'a', planRevisionNo: null })])).toBeNull()
    expect(
      pickPlanGoalId([
        goal({ id: 'archived', lifecycleStatus: 'archived', planRevisionNo: 3 }),
        goal({ id: 'active', planRevisionNo: 2 }),
      ]),
    ).toBe('active')
    expect(pickPlanGoalId([goal({ id: 'archived', lifecycleStatus: 'archived', planRevisionNo: 3 })])).toBe(
      'archived',
    )
  })
})

describe('goalNextStep', () => {
  const NONE: PlanDetailState = { status: 'none' }

  it('names the missing intent before anything else', () => {
    expect(goalNextStep(goal({ intentStatus: 'missing', planRevisionNo: 2 }), NONE)).toEqual({
      action: '补上目标意图（名称与完成条件）',
      basis: '依据：这个目标的 intentStatus 为 missing，还没有意图版本。',
    })
  })

  it('asks for a re-confirmation when the completion criteria changed', () => {
    const step = goalNextStep(
      goal({
        planRevisionNo: 2,
        completionConfirmation: { intentVersionId: 'v2', confirmedAt: null, status: 'reconfirm_required' },
      }),
      NONE,
    )
    expect(step.action).toBe('重新确认完成条件')
    expect(step.basis).toContain('reconfirm_required')
  })

  it('states that there is no accepted plan instead of guessing tasks', () => {
    expect(goalNextStep(goal({ planRevisionNo: null }), NONE)).toEqual({
      action: '保存并采纳一份计划',
      basis: '依据：planRevisionNo 为空，这个目标还没有已采纳的计划。',
    })
  })

  it('derives the step from the real plan tasks, one status at a time', () => {
    const detail = (tasks: PlanTask[]): PlanDetailState => ({
      status: 'ready',
      goalId: 'goal_1',
      data: {
        id: 'goal_1',
        createdAt: '2026-11-01T00:00:00Z',
        intentStatus: 'current',
        intent: null,
        intentVersions: [],
        lifecycleStatus: 'active',
        lifecycleEvents: [],
        capabilities: [],
        phases: [],
        planRevisions: [],
        plan: {
          id: 'plan_1',
          goalId: 'goal_1',
          revisionNo: 2,
          proposalRevisionId: null,
          title: '第 2 版计划',
          summary: '',
          createdAt: '2026-11-01T00:00:00Z',
          acceptedAt: '2026-11-01T00:00:00Z',
          status: 'accepted',
          tasks,
        },
        strictModel: { goalVersionCount: 0, capabilityModel: 'not_established', intentBinding: 'none' },
        completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
      },
    })

    expect(
      goalNextStep(
        goal({ planRevisionNo: 2 }),
        detail([task({ status: 'done' }), task({ id: 't2', status: 'in_progress', title: '第 2 章习题' })]),
      ),
    ).toEqual({
      action: '继续进行中的任务「第 2 章习题」',
      basis: '依据：第 2 版计划里该项任务状态为 in_progress。',
    })

    expect(
      goalNextStep(
        goal({ planRevisionNo: 2 }),
        detail([task({ id: 't2', status: 'done' }), task({ id: 't3', status: 'todo', title: '写总结' })]),
      ).action,
    ).toBe('开始下一项「写总结」')

    expect(
      goalNextStep(goal({ planRevisionNo: 2 }), detail([task({ status: 'done' }), task({ id: 't2', status: 'skipped' })]))
        .action,
    ).toBe('核对完成条件，再决定目标状态')
  })

  it('says what it cannot read instead of inventing a next step', () => {
    const failed: PlanDetailState = { status: 'error', goalId: 'goal_1', message: '接口不可用' }
    expect(goalNextStep(goal({ planRevisionNo: 2 }), failed).action).toBe(
      '计划读取失败：这里只写计划状态，不猜下一步',
    )

    // 另一个有已采纳计划的目标：本页只读了一个目标的计划项，就说清这个边界。
    const otherGoal: PlanDetailState = { status: 'ready', goalId: 'goal_other', data: {} as never }
    expect(goalNextStep(goal({ id: 'goal_2', planRevisionNo: 3 }), otherGoal).action).toBe(
      '读不到计划项：本页只读取了一个目标的计划项',
    )
  })
})
