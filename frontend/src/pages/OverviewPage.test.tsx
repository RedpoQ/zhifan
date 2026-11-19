import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import { getGoal, listGoals } from '@/lib/clients/goals'
import { listReviewSchedules, listReviewSessions } from '@/lib/clients/review'
import { OverviewPage } from './OverviewPage'

vi.mock('@/lib/api', () => ({ getDocuments: vi.fn() }))
vi.mock('@/lib/clients/goals', () => ({
  listGoals: vi.fn(),
  getGoal: vi.fn(),
  LIFECYCLE_LABELS: { active: '进行中', paused: '暂停', completed: '已完成', archived: '归档' },
}))
vi.mock('@/lib/clients/review', () => ({
  listReviewSessions: vi.fn(),
  listReviewSchedules: vi.fn(),
}))

// 时钟可注入：截止文案不随真实日期漂移。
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

function renderOverview() {
  return render(<MemoryRouter><OverviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listGoalsMock.mockResolvedValue({ goals: [], total: 0 })
  // 本文件的用例都不读计划项：没有已采纳计划的目标不会触发这次读取。
  getGoalMock.mockRejectedValue(new Error('测试未提供目标详情'))
  getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
  listReviewSessionsMock.mockResolvedValue([])
  listReviewSchedulesMock.mockResolvedValue([])
})

describe('OverviewPage', () => {
  it('shows real counts from the existing clients without inventing progress', async () => {
    listGoalsMock.mockResolvedValue({
      goals: [{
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
      }],
      total: 1,
    })
    getDocumentsMock.mockResolvedValue({
      documents: [{
        id: 'doc_1',
        title: '第一章',
        fileName: 'chapter1.pdf',
        pageCount: 10,
        chunkCount: 20,
        status: 'ready',
        createdAt: '2026-11-02T00:00:00Z',
      }],
      total: 1,
    })
    listReviewSessionsMock.mockResolvedValue([{
      id: 'session_1',
      scopeKind: 'concept',
      scope: { kind: 'concept', conceptId: 'c1' } as never,
      state: 'active',
      revision: 2,
      activityId: null,
      title: '指针与引用',
      createdAt: '2026-11-03T00:00:00Z',
      updatedAt: '2026-11-03T00:00:00Z',
      startedAt: '2026-11-03T00:00:00Z',
      endedAt: null,
      mastery: null,
      capabilityConclusion: null,
    }])

    renderOverview()

    expect(await screen.findByTestId('overview-fact-goals')).toHaveTextContent('共 1 个目标。')
    // 没有截止日期就是一个明确的 not_set，不说成“还剩 0 天”。
    const goalRow = await within(screen.getByTestId('overview-fact-goals')).findByRole('listitem')
    expect(goalRow).toHaveTextContent('数据结构')
    expect(goalRow.querySelector('[data-deadline-status]')).toHaveAttribute(
      'data-deadline-status',
      'not_set',
    )
    expect(await screen.findByTestId('overview-fact-scene')).toHaveTextContent(/共 1 份资料/)
    const activity = await screen.findByTestId('overview-activity')
    expect(within(activity).getByRole('link', { name: '第一章' })).toHaveAttribute('href', '/analysis/doc_1')
    expect(within(activity).getAllByRole('listitem').some((item) => item.textContent?.includes('复习会话'))).toBe(true)
    expect(within(activity).getByRole('link', { name: '指针与引用' })).toHaveAttribute('href', '/review')
    // 不把“任务完成/复习会话”包装成掌握度。
    expect(screen.queryByText(/已掌握|进度/)).not.toBeInTheDocument()
  })

  it('shows goal deadlines through the shared local-date entry', async () => {
    listGoalsMock.mockResolvedValue({
      goals: [{
        id: 'goal_1',
        createdAt: '2026-11-01T00:00:00Z',
        intentStatus: 'current',
        name: '通过数据结构考试',
        shortName: '数据结构',
        goalKind: 'exam',
        deadline: '2026-11-30',
        weeklyBudgetMinutes: null,
        intentVersionNo: 1,
        lifecycleStatus: 'active',
        planRevisionNo: null,
        completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
      }],
      total: 1,
    })

    renderOverview()

    // 固定时钟 2026-11-07 → 2026-11-30 是 23 个日历日。
    const goalRow = await within(screen.getByTestId('overview-fact-goals')).findByRole('listitem')
    const deadline = goalRow.querySelector('[data-deadline-status]')
    expect(deadline).toHaveAttribute('data-deadline-status', 'remaining')
    expect(deadline).toHaveTextContent('截止 2026-11-30（还剩 23 天）')
  })

  it('gives executable empty states for goals, documents and activity', async () => {
    renderOverview()

    expect(await screen.findByTestId('overview-no-goals')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '新建目标' })).toHaveAttribute('href', '/goals')
    expect(await screen.findByTestId('overview-no-documents')).toBeInTheDocument()
    for (const link of screen.getAllByRole('link', { name: '导入资料' })) {
      expect(link).toHaveAttribute('href', '/upload')
    }
    expect(await screen.findByTestId('overview-no-activity')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '去学习' })).toHaveAttribute('href', '/learning')
    expect(await screen.findByTestId('overview-no-current-document')).toBeInTheDocument()
  })

  it('lays the four cards out in two columns at the 1200px default window, not only from xl', async () => {
    const { container } = renderOverview()
    await screen.findByTestId('overview-no-current-document')

    const grid = container.querySelector('[data-testid="overview-page"] > div.grid') as HTMLElement | null
    expect(grid).not.toBeNull()
    // 产品默认窗口是 1200px（tauri.conf），落在 xl(1280) 下方：两列必须从 lg(1024) 起生效。
    expect(grid).toHaveClass('lg:grid-cols-2')
    expect(grid!.className).not.toMatch(/(^|\s)xl:grid-cols-2(\s|$)/)
  })

  it('shows a per-card error state instead of pretending the list is empty', async () => {
    getDocumentsMock.mockRejectedValue(new Error('后端不可用'))
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))

    renderOverview()

    expect(await within(screen.getByTestId('overview-fact-scene')).findByRole('alert')).toHaveTextContent(
      '读取失败：后端不可用',
    )
    const activityAlert = within(screen.getByTestId('overview-fact-activity')).getByRole('alert')
    expect(activityAlert).toHaveTextContent('资料读取失败：后端不可用')
    expect(activityAlert).toHaveTextContent('复习会话读取失败：会话接口不可用')
    expect(screen.queryByTestId('overview-no-documents')).not.toBeInTheDocument()
    expect(screen.queryByTestId('overview-no-activity')).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: '重试' }).length).toBeGreaterThan(0)
    // 目标仍然独立加载成功。
    await waitFor(() => expect(screen.getByTestId('overview-no-goals')).toBeInTheDocument())
  })
})
