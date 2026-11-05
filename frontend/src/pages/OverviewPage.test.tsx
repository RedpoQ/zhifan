import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import { listGoals } from '@/lib/clients/goals'
import { listReviewSessions } from '@/lib/clients/review'
import { OverviewPage } from './OverviewPage'

vi.mock('@/lib/api', () => ({ getDocuments: vi.fn() }))
vi.mock('@/lib/clients/goals', () => ({ listGoals: vi.fn(), LIFECYCLE_LABELS: { active: '进行中', paused: '暂停', completed: '已完成', archived: '归档' } }))
vi.mock('@/lib/clients/review', () => ({ listReviewSessions: vi.fn() }))

const getDocumentsMock = vi.mocked(getDocuments)
const listGoalsMock = vi.mocked(listGoals)
const listReviewSessionsMock = vi.mocked(listReviewSessions)

function renderOverview() {
  return render(<MemoryRouter><OverviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listGoalsMock.mockResolvedValue({ goals: [], total: 0 })
  getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
  listReviewSessionsMock.mockResolvedValue([])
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

    expect(await screen.findByText('共 1 个目标。')).toBeInTheDocument()
    expect(screen.getByText('数据结构')).toBeInTheDocument()
    expect(await screen.findByText(/共 1 份资料/)).toBeInTheDocument()
    const activity = await screen.findByTestId('overview-activity')
    expect(within(activity).getByRole('link', { name: '第一章' })).toHaveAttribute('href', '/analysis/doc_1')
    expect(within(activity).getByText('复习会话')).toBeInTheDocument()
    expect(within(activity).getByRole('link', { name: '指针与引用' })).toHaveAttribute('href', '/review')
    // 不把“任务完成/复习会话”包装成掌握度。
    expect(screen.queryByText(/已掌握|进度/)).not.toBeInTheDocument()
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

  it('shows a per-card error state instead of pretending the list is empty', async () => {
    getDocumentsMock.mockRejectedValue(new Error('后端不可用'))
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))

    renderOverview()

    expect(await screen.findByText('读取失败：后端不可用')).toBeInTheDocument()
    expect(screen.getByText('资料读取失败：后端不可用')).toBeInTheDocument()
    expect(screen.getByText('复习会话读取失败：会话接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('overview-no-documents')).not.toBeInTheDocument()
    expect(screen.queryByTestId('overview-no-activity')).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: '重试' }).length).toBeGreaterThan(0)
    // 目标仍然独立加载成功。
    await waitFor(() => expect(screen.getByTestId('overview-no-goals')).toBeInTheDocument())
  })
})
