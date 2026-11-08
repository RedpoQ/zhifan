import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { listLegacyReviewTasks, listReviewSessions } from '@/lib/clients/review'
import { ReviewPage } from './ReviewPage'

vi.mock('@/lib/clients/review', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/clients/review')>()),
  listReviewSessions: vi.fn(),
  listLegacyReviewTasks: vi.fn(),
}))

const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listLegacyReviewTasksMock = vi.mocked(listLegacyReviewTasks)

function renderReview() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>)
}

function session(id: string, state: string, title = `会话 ${id}`) {
  return {
    id,
    scopeKind: 'note' as const,
    scope: { kind: 'note', noteId: 'note_1' },
    state,
    revision: 1,
    activityId: null,
    title,
    createdAt: '2026-11-01T00:00:00Z',
    updatedAt: '2026-11-02T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
  }
}

function legacyItem(reviewTaskId: string, legacyStatus: string, documentTitle = `资料 ${reviewTaskId}`) {
  return {
    source: 'legacy_weakness',
    reviewTaskId,
    legacyStatus,
    documentTitle,
    questionStem: null,
    learningUnitTitle: null,
    legacyShape: 'legacy_weakness',
  }
}

const EMPTY_LEGACY = {
  items: [],
  counts: { legacy_weakness: 0, legacy_recall: 0 },
  readOnly: true as const,
  copiedState: false as const,
  legacyStatuses: ['pending', 'in_progress', 'awaiting_validation', 'validated'] as never,
  mastery: null,
}

beforeEach(() => {
  vi.clearAllMocks()
  listReviewSessionsMock.mockResolvedValue([])
  listLegacyReviewTasksMock.mockResolvedValue(EMPTY_LEGACY)
})

describe('ReviewPage', () => {
  it('offers learning and legacy-queue entries when there is nothing to review', async () => {
    renderReview()

    expect(await screen.findByTestId('review-empty')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '去学习' })).toHaveAttribute('href', '/learning')
    expect(screen.getAllByRole('link', { name: '打开旧复习队列' })[0]).toHaveAttribute('href', '/weakness')
    // 结束一次复习 ≠ 掌握：页面不出现掌握结论。
    expect(screen.queryByText(/已掌握/)).not.toBeInTheDocument()
    expect(screen.queryByTestId('review-group-pending')).not.toBeInTheDocument()
  })

  it('reports each interface failure separately instead of an empty queue', async () => {
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))
    renderReview()

    expect(await screen.findByText('读取复习会话失败：会话接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('review-empty')).not.toBeInTheDocument()
    expect(await screen.findByText(/旧复习队列目前为空/)).toBeInTheDocument()
    // 会话读取失败时不能把旧队列以外的内容画成 0。
    expect(screen.queryByTestId('review-read-scope')).not.toBeInTheDocument()
  })

  it('按后端状态分组：待处理 / 待验证 / 历史记录，且旧队列与新会话分块呈现', async () => {
    listReviewSessionsMock.mockResolvedValue([
      session('s_prepared', 'prepared', '准备中的会话'),
      session('s_active', 'active', '进行中的会话'),
      session('s_completed', 'completed', '已结束的会话'),
      session('s_abandoned', 'abandoned', '已放弃的会话'),
    ] as never)
    listLegacyReviewTasksMock.mockResolvedValue({
      ...EMPTY_LEGACY,
      items: [
        legacyItem('t_pending', 'pending', '旧任务-待开始'),
        legacyItem('t_in_progress', 'in_progress', '旧任务-复习中'),
        legacyItem('t_awaiting', 'awaiting_validation', '旧任务-待验证'),
        legacyItem('t_validated', 'validated', '旧任务-已验证'),
      ] as never,
      counts: { legacy_weakness: 4, legacy_recall: 0 },
    })

    renderReview()

    const pending = await screen.findByTestId('review-group-pending')
    expect(within(pending).getByTestId('review-group-pending-count')).toHaveTextContent('4 条')
    expect(within(pending).getByText('准备中的会话')).toBeInTheDocument()
    expect(within(pending).getByText('进行中的会话')).toBeInTheDocument()
    expect(within(pending).getByText('旧任务-待开始')).toBeInTheDocument()
    expect(within(pending).getByText('旧任务-复习中')).toBeInTheDocument()
    expect(within(pending).queryByText('已结束的会话')).not.toBeInTheDocument()

    const awaiting = screen.getByTestId('review-group-awaiting_validation')
    expect(within(awaiting).getByTestId('review-group-awaiting_validation-count')).toHaveTextContent('1 条')
    expect(within(awaiting).getByText('旧任务-待验证')).toBeInTheDocument()
    expect(within(awaiting).getByText('没有处于该状态的复习会话。')).toBeInTheDocument()

    const history = screen.getByTestId('review-group-history')
    expect(within(history).getByTestId('review-group-history-count')).toHaveTextContent('3 条')
    expect(within(history).getByText('已结束的会话')).toBeInTheDocument()
    expect(within(history).getByText('已放弃的会话')).toBeInTheDocument()
    expect(within(history).getByText('旧任务-已验证')).toBeInTheDocument()

    // 旧队列与新会话在每组里各占一个子块，不合并成一个列表。
    expect(within(pending).getByText(/复习会话 · 2 条/)).toBeInTheDocument()
    expect(within(pending).getByText(/旧复习队列（兼容）· 2 条/)).toBeInTheDocument()

    // 事实计数替换旧的“N 条待处理记录”标签。
    expect(screen.queryByText(/旧队列中有/)).not.toBeInTheDocument()
    const summary = screen.getByTestId('review-legacy-summary')
    expect(summary).toHaveTextContent('待处理 2 条')
    expect(summary).toHaveTextContent('待验证 1 条')
    expect(summary).toHaveTextContent('历史记录 1 条')
  })

  it('不展示掌握率、记忆强度或完成百分比', async () => {
    listReviewSessionsMock.mockResolvedValue([session('s_completed', 'completed')] as never)
    renderReview()

    const history = await screen.findByTestId('review-group-history')
    expect(history).toHaveTextContent('只是活动记录，不代表已经掌握')
    for (const pattern of [/%/, /掌握率/, /记忆强度/, /完成度/]) {
      expect(screen.queryByText(pattern)).not.toBeInTheDocument()
    }
  })

  it('无法识别的状态归入“状态未知”，不猜成待处理', async () => {
    listReviewSessionsMock.mockResolvedValue([session('s_odd', 'paused_by_backend', '状态古怪的会话')] as never)
    listLegacyReviewTasksMock.mockResolvedValue({
      ...EMPTY_LEGACY,
      items: [legacyItem('t_odd', 'some_new_status', '旧任务-未知状态')] as never,
      counts: { legacy_weakness: 1, legacy_recall: 0 },
    })

    renderReview()

    const unknown = await screen.findByTestId('review-group-unknown')
    expect(within(unknown).getByText('状态古怪的会话')).toBeInTheDocument()
    expect(within(unknown).getByText('旧任务-未知状态')).toBeInTheDocument()
    // 原值照实显示，不翻译成已知状态。
    expect(within(unknown).getByText(/paused_by_backend/)).toBeInTheDocument()
    expect(within(unknown).getByText(/some_new_status/)).toBeInTheDocument()

    expect(screen.getByTestId('review-group-pending')).toBeInTheDocument()
    const pending = screen.getByTestId('review-group-pending')
    expect(within(pending).queryByText('状态古怪的会话')).not.toBeInTheDocument()
    expect(within(pending).queryByText('旧任务-未知状态')).not.toBeInTheDocument()
  })
})
