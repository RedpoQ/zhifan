import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import type { DocumentListItem } from '@/lib/api-types'
import {
  getGoal,
  listGoals,
  type GoalDetail,
  type GoalSummary,
  type PlanTask,
} from '@/lib/clients/goals'
import {
  listReviewSchedules,
  listReviewSessions,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { saveCurrentDocumentId } from '@/lib/document-session'
import { OverviewPage } from './OverviewPage'

/**
 * 概览首屏（`docs/ux/DECISION_UX_DIRECTION.md` §2/§4.4 + `DESIGN_B_TASK_FIRST.md` §3）：
 *
 * - **一个主行动槽**，槽内容由真实数据决定（有 prepared/active 复习 → 去复习；
 *   否则有上次资料 → 继续上次；否则 → 导入资料）；
 * - **三块事实**（今天的复习事实 / 目标下一步 / 上次停在这里），每块带「数据来源」行；
 * - 任一接口读不到时显示**降级文案**，不显示 0。
 *
 * 与 `OverviewPage.hierarchy.test.tsx` 的分工：那边固定「卡片重量 / 主按钮唯一性」的
 * 既有判据，这里固定本轮的**槽决策、数据溯源与降级**判据。
 */

vi.mock('@/lib/api', () => ({ getDocuments: vi.fn() }))
vi.mock('@/lib/clients/goals', () => ({
  listGoals: vi.fn(),
  getGoal: vi.fn(),
  LIFECYCLE_LABELS: { active: '进行中', paused: '已暂停', completed: '目标已完成', archived: '已归档' },
}))
vi.mock('@/lib/clients/review', () => ({
  listReviewSessions: vi.fn(),
  listReviewSchedules: vi.fn(),
}))

// 时钟可注入：到期条数与截止文案不随真实日期漂移。
vi.mock('@/lib/local-date', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/local-date')>()
  return {
    ...actual,
    readClock: () => ({
      nowInstant: '2026-11-07T04:00:00.000Z',
      deviceTimeZone: 'Asia/Taipei',
      todayLocalDate: '2026-11-07',
    }),
  }
})

const getDocumentsMock = vi.mocked(getDocuments)
const listGoalsMock = vi.mocked(listGoals)
const getGoalMock = vi.mocked(getGoal)
const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listReviewSchedulesMock = vi.mocked(listReviewSchedules)

function documentItem(
  id: string,
  title: string,
  status: DocumentListItem['status'] = 'ready',
): DocumentListItem {
  return {
    id,
    title,
    fileName: `${id}.pdf`,
    pageCount: 3,
    chunkCount: 6,
    status,
    createdAt: '2026-11-02T00:00:00Z',
  }
}

function sessionItem(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 'session_1',
    scopeKind: 'concept',
    scope: { kind: 'concept', conceptId: 'c1' } as never,
    state: 'active',
    revision: 1,
    activityId: null,
    title: '指针与引用',
    createdAt: '2026-11-03T00:00:00Z',
    updatedAt: '2026-11-03T00:00:00Z',
    startedAt: '2026-11-03T00:00:00Z',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function scheduleItem(overrides: Partial<ReviewSchedule> = {}): ReviewSchedule {
  return {
    id: 'schedule_1',
    sessionId: 'session_1',
    scopeKind: 'concept',
    scope: { kind: 'concept', conceptId: 'c1' } as never,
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

function goalSummary(overrides: Partial<GoalSummary> = {}): GoalSummary {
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

function planTask(overrides: Partial<PlanTask> = {}): PlanTask {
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

function goalDetail(tasks: PlanTask[]): GoalDetail {
  return {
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
  }
}

/** 「主按钮」= 实心 `--primary` 底的控件（与 hierarchy 测试同一判据）。 */
function primaryControls(container: HTMLElement): Element[] {
  return Array.from(container.querySelectorAll('button, a')).filter((element) =>
    (element.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
  )
}

function renderOverview() {
  return render(<MemoryRouter><OverviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  listGoalsMock.mockResolvedValue({ goals: [], total: 0 })
  getGoalMock.mockRejectedValue(new Error('测试未提供目标详情'))
  getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
  listReviewSessionsMock.mockResolvedValue([])
  listReviewSchedulesMock.mockResolvedValue([])
})

/* ------------------------------------------------------------------ *
 * ① 单主行动槽：三种决策各一条
 * ------------------------------------------------------------------ */

describe('OverviewPage primary action slot', () => {
  it('puts “去复习” in the slot while a prepared/active session exists', async () => {
    listReviewSessionsMock.mockResolvedValue([sessionItem({ state: 'active' })])

    const { container } = renderOverview()

    const primary = await screen.findByRole('link', { name: '去复习' })
    expect(primary).toHaveAttribute('href', '/review')
    expect(primaryControls(container)).toHaveLength(1)
    // 槽内写清依据：为什么是复习，而不是别的事。
    expect(await screen.findByText(/prepared \/ active/)).toBeInTheDocument()
  })

  it('falls back to “继续上次” when there is no session but the pointer is still valid', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })

    const { container } = renderOverview()

    const primary = await screen.findByRole('link', { name: '继续上次' })
    expect(primary).toHaveAttribute('href', '/analysis/doc_1')
    expect(primaryControls(container)).toHaveLength(1)
    expect(await screen.findByText(/本机记录的当前资料仍在服务端资料列表里/)).toBeInTheDocument()
  })

  it('falls back to “导入资料” when there is neither a session nor a resumable scene', async () => {
    const { container } = renderOverview()

    const primary = await screen.findByRole('link', { name: '导入资料' })
    expect(primary).toHaveAttribute('href', '/upload')
    expect(primaryControls(container)).toHaveLength(1)
  })

  it('never renders a second primary control in any of the three decisions', async () => {
    listReviewSessionsMock.mockResolvedValue([sessionItem({ state: 'prepared' })])
    const review = renderOverview()
    await screen.findByRole('link', { name: '去复习' })
    expect(primaryControls(review.container)).toHaveLength(1)
    review.unmount()

    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })
    listReviewSessionsMock.mockResolvedValue([])
    const resume = renderOverview()
    await screen.findByRole('link', { name: '继续上次' })
    expect(primaryControls(resume.container)).toHaveLength(1)
    resume.unmount()

    window.localStorage.clear()
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
    const coldStart = renderOverview()
    await screen.findByRole('link', { name: '导入资料' })
    expect(primaryControls(coldStart.container)).toHaveLength(1)
  })
})

/* ------------------------------------------------------------------ *
 * ①b 窗口与到期：主行动槽与块 ① 必须用同一份事实（B1 / S2 / S4）
 * ------------------------------------------------------------------ */

describe('OverviewPage action slot on bounded windows', () => {
  it('sends the slot to review when a schedule is due, even if every session ended', async () => {
    // 终态会话 + 隔天到期的排期：块 ① 说「到期 1 条」，槽不能再给「导入资料」。
    listReviewSessionsMock.mockResolvedValue([sessionItem({ state: 'completed' })])
    listReviewSchedulesMock.mockResolvedValue([scheduleItem({ dueAt: '2026-11-07' })])

    renderOverview()

    expect(await screen.findByRole('link', { name: '去复习' })).toHaveAttribute('href', '/review')
    // 到期条数与槽位来自同一个 `dueFacts`：同屏不自相矛盾。
    expect(await screen.findByTestId('overview-review-due')).toHaveTextContent('到期 1 条')
    const slot = screen.getByTestId('overview-primary-action')
    expect(slot).toHaveAttribute('data-slot-kind', 'review')
    expect(slot).toHaveTextContent('有 1 条排期已到复习日期')
    expect(slot).toHaveTextContent('日期 ≤ 2026-11-07')
  })

  it('never claims the server has no prepared/active session when the 10-session window is full', async () => {
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 10 }, (_, index) =>
        sessionItem({ id: `session_${index}`, state: 'completed' }),
      ),
    )

    renderOverview()

    expect(await screen.findByTestId('overview-review-counts')).toHaveTextContent('已读 10 条')
    // 窗口满员：只能说「本次读到的 10 条里没有」，不得断言服务端没有。
    const noPending = await screen.findByTestId('overview-no-pending-sessions')
    expect(noPending).toHaveTextContent(
      '本次读到的最近 10 条里没有待处理的复习会话；更早的记录未读取',
    )
    expect(screen.queryByText(/服务端没有/)).not.toBeInTheDocument()
    // 槽位依据同样只陈述窗口，不把 10 条当成全量。
    const slot = screen.getByTestId('overview-primary-action')
    expect(slot).toHaveAttribute('data-slot-kind', 'import')
    expect(slot).toHaveTextContent('复习会话只读到最近 10 条')
    expect(slot).not.toHaveTextContent('GET /api/review-sessions 没有 prepared / active')
  })

  it('does not promise a “see all” entry that does not exist when the session window is full', async () => {
    // 复习页同样只有读取上限、没有分页/加载更多：把更早的会话说成「去复习页看全部」是假承诺。
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 10 }, (_, index) =>
        sessionItem({ id: `session_${index}`, state: 'completed' }),
      ),
    )

    renderOverview()

    const note = await screen.findByTestId('overview-slot-window-note')
    expect(note).toHaveTextContent('更早的会话未读取')
    expect(note).toHaveTextContent('复习页同样按读取上限只显示最近一窗，不是全部')
    expect(note).not.toHaveTextContent('看全部')
    expect(within(note).getByRole('link', { name: '去复习页' })).toHaveAttribute('href', '/review')
  })

  it('says which side of the schedule window is missing when the 50-schedule window is full', async () => {
    // `list_schedules` 按 `due_at` 升序返回：满员时留下的是**最早到期**的那些，
    // 没读到的是**更晚**的排期（方向不能说反）。
    listReviewSessionsMock.mockResolvedValue([sessionItem({ state: 'completed' })])
    listReviewSchedulesMock.mockResolvedValue(
      Array.from({ length: 50 }, (_, index) =>
        scheduleItem({ id: `schedule_${index}`, dueAt: '2026-12-01' }),
      ),
    )

    renderOverview()

    const truncated = await screen.findByTestId('overview-review-due-truncated')
    expect(truncated).toHaveTextContent('更晚的排期未读取')
    expect(truncated).not.toHaveTextContent('更早的排期未读取')

    const slot = screen.getByTestId('overview-primary-action')
    expect(slot).toHaveTextContent('更晚的排期未读取')
    expect(slot).not.toHaveTextContent('更早的排期未读取')
  })

  it('says the window is complete when fewer than the limit came back', async () => {
    listReviewSessionsMock.mockResolvedValue([sessionItem({ state: 'completed' })])

    renderOverview()

    // 3 条 < 上限 10 ⇒ 接口返回的就是全部，这时「服务端没有」是成立的。
    expect(await screen.findByTestId('overview-no-pending-sessions')).toHaveTextContent(
      '服务端没有 prepared / active 的回合',
    )
  })

  it('names the real reason when the pointer document is still parsing (S4)', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({
      documents: [documentItem('doc_1', '第一章', 'processing')],
      total: 1,
    })

    renderOverview()

    const slot = await screen.findByTestId('overview-primary-action')
    expect(slot).toHaveAttribute('data-slot-kind', 'import')
    // 第三种真实原因：资料还在列表里，但还没 ready。
    expect(slot).toHaveTextContent('本机记录的当前资料还在解析中')
    expect(slot).not.toHaveTextContent('本机指针为空')
    expect(slot).not.toHaveTextContent('指向的资料已不在资料列表里')
  })

  it('does not assert “no due” when the schedule read failed', async () => {
    listReviewSchedulesMock.mockRejectedValue(new Error('排期接口不可用'))

    renderOverview()

    const slot = await screen.findByTestId('overview-primary-action')
    expect(slot).toHaveAttribute('data-slot-kind', 'import')
    expect(slot).toHaveTextContent('排期读取失败，无法判断是否有到期排期')
    expect(slot).not.toHaveTextContent('没有到期')
  })
})

/* ------------------------------------------------------------------ *
 * ② 三块事实的数据来源行
 * ------------------------------------------------------------------ */

describe('OverviewPage fact provenance', () => {
  it('labels every fact block with the interface it was read from', async () => {
    renderOverview()

    // 块 ① 今天的复习事实：会话 + 排期两个接口，各自带读取上限。
    const reviewFacts = await screen.findByTestId('overview-fact-review-source')
    expect(reviewFacts.textContent).toContain('GET /api/review-sessions')
    expect(reviewFacts.textContent).toContain('本次读取上限 10 条')
    expect(reviewFacts.textContent).toContain('GET /api/review-schedules')
    expect(reviewFacts.textContent).toContain('本次读取上限 50 条')

    // 块 ② 目标下一步：目标列表 + 最多一个目标的计划项。
    const goalFacts = await screen.findByTestId('overview-fact-goals-source')
    expect(goalFacts.textContent).toContain('GET /api/goals')
    expect(goalFacts.textContent).toContain('GET /api/goals/{goalId}')

    // 块 ③ 上次停在这里：本机指针 + 资料列表校验。
    const scene = await screen.findByTestId('overview-fact-scene-source')
    expect(scene.textContent).toContain('zhifan.current-document')
    expect(scene.textContent).toContain('GET /api/documents')
  })

  it('counts due schedules as a bounded fact, not as a prediction', async () => {
    listReviewSchedulesMock.mockResolvedValue([
      scheduleItem({ id: 'schedule_today', dueAt: '2026-11-07' }),
      scheduleItem({ id: 'schedule_overdue', dueAt: '2026-11-05' }),
      scheduleItem({ id: 'schedule_future', dueAt: '2026-11-10' }),
      scheduleItem({ id: 'schedule_undated', dueAt: null }),
      scheduleItem({ id: 'schedule_reviewed', dueAt: '2026-11-06', state: 'reviewed' }),
    ])

    renderOverview()

    // 只有 state=scheduled 且日期 ≤ 今天的两条算到期；其它状态与未来日期不并入。
    expect(await screen.findByTestId('overview-review-due')).toHaveTextContent(
      '到期 2 条（本次读到 4 条 scheduled 排期 / 上限 50 条）',
    )
    // 读到但解析不出日期的排期单独说，不猜一个日期。
    expect(screen.getByTestId('overview-review-due-undated')).toHaveTextContent(
      '其中 1 条没有可用日期：不推测它们该复习了。',
    )
    // 不出现任何「预测 / 明天将到期」的措辞。
    expect(screen.queryByText(/预测|连续 \d+ 天|完成率/)).not.toBeInTheDocument()
  })

  it('derives the goal next step from the real plan task status', async () => {
    listGoalsMock.mockResolvedValue({
      goals: [goalSummary({ planRevisionNo: 2 })],
      total: 1,
    })
    getGoalMock.mockResolvedValue(goalDetail([planTask({ status: 'in_progress', title: '第 2 章习题' })]))

    renderOverview()

    expect(await screen.findByText('下一步：继续进行中的任务「第 2 章习题」')).toBeInTheDocument()
    expect(
      screen.getByText('依据：第 2 版计划里该项任务状态为 in_progress。'),
    ).toBeInTheDocument()
    // 支撑证据如实写「尚未建立」；不出现完成度百分比。
    expect(screen.getByText(/支撑证据：尚未建立/)).toBeInTheDocument()
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument()
    // 只为一个目标读计划项（边界：不含其它目标）。
    expect(getGoalMock).toHaveBeenCalledTimes(1)
  })

  it('marks the scene block as recovery, not a task', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })

    renderOverview()

    expect(await screen.findByTestId('overview-scene-not-task')).toHaveTextContent(
      /现场恢复，不是任务/,
    )
  })
})

/* ------------------------------------------------------------------ *
 * ③ 失败降级：显示“读取失败”，不显示 0
 * ------------------------------------------------------------------ */

describe('OverviewPage failure degradation', () => {
  it('reports an unreadable fact instead of a zero when the interface fails', async () => {
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))
    listReviewSchedulesMock.mockRejectedValue(new Error('排期接口不可用'))
    listGoalsMock.mockRejectedValue(new Error('目标接口不可用'))
    getDocumentsMock.mockRejectedValue(new Error('资料接口不可用'))

    renderOverview()

    expect(
      await screen.findByText('复习会话读取失败：这里不显示任何计数（不填 0）。'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('排期读取失败：这里不显示到期条数（不填 0）。'),
    ).toBeInTheDocument()
    expect(screen.getByText('读取失败：目标接口不可用')).toBeInTheDocument()
    // 资料一侧同样是「读取失败」，而不是「0 份资料」。
    expect(screen.getByText('读取失败：资料接口不可用')).toBeInTheDocument()

    // 失败不得画成 0：既没有计数行，也没有到期行。
    expect(screen.queryByTestId('overview-review-counts')).not.toBeInTheDocument()
    expect(screen.queryByTestId('overview-review-due')).not.toBeInTheDocument()
    expect(screen.queryByText(/共 0 个目标/)).not.toBeInTheDocument()
    expect(screen.queryByText(/共 0 份资料/)).not.toBeInTheDocument()
  })

  it('does not derive a recommendation when both facts are unreadable', async () => {
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))
    getDocumentsMock.mockRejectedValue(new Error('资料接口不可用'))

    const { container } = renderOverview()

    expect(await screen.findByTestId('overview-slot-unreadable')).toBeInTheDocument()
    // 读不到事实就不给主行动，也不猜一个。
    expect(primaryControls(container)).toHaveLength(0)
    expect(screen.queryByRole('link', { name: '导入资料' })).not.toBeInTheDocument()
  })
})

/* ------------------------------------------------------------------ *
 * ④ 布局：lg 两列以内，窄窗口单列，主行动槽不落在两列网格里
 * ------------------------------------------------------------------ */

describe('OverviewPage first-screen layout', () => {
  it('keeps two columns from lg only, and keeps the slot out of the grid', async () => {
    const { container } = renderOverview()

    const grid = await screen.findByTestId('overview-card-grid')
    expect(grid).toHaveClass('lg:grid-cols-2')
    // 1200px 默认窗口落在 xl 下方：任何只从 sm/md/xl 生效的多列都是错的分档。
    expect(grid.className).not.toMatch(/(^|\s)(sm|md|xl|2xl):grid-cols-/)
    // 窄窗口是单列：基础类里没有无前缀的 grid-cols-N。
    expect(grid.className).not.toMatch(/(^|\s)grid-cols-\d/)

    // 主行动槽是整宽的一条，不参与两列网格（否则会被挤成半屏）。
    const slot = container.querySelector('[data-testid="overview-primary-action"]')
    expect(slot).not.toBeNull()
    expect(slot!.closest('[data-testid="overview-card-grid"]')).toBeNull()

    // 三块事实都在同一个网格里。
    for (const testId of [
      'overview-fact-review',
      'overview-fact-goals',
      'overview-fact-scene',
    ]) {
      const block = screen.getByTestId(testId)
      expect(block.closest('[data-testid="overview-card-grid"]')).toBe(grid)
    }
  })

  it('counts exactly three fact blocks and no decorative extra card', async () => {
    renderOverview()

    await waitFor(() => expect(screen.queryAllByRole('status')).toHaveLength(0))
    const factBlocks = document.querySelectorAll('[data-fact-block]')
    expect(Array.from(factBlocks).map((node) => node.getAttribute('data-testid'))).toEqual([
      'overview-fact-review',
      'overview-fact-goals',
      'overview-fact-scene',
    ])
  })
})
