import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { listLegacyReviewTasks, listReviewSessions } from '@/lib/clients/review'
import { ReviewPage } from './ReviewPage'

vi.mock('@/lib/clients/review', () => ({ listReviewSessions: vi.fn(), listLegacyReviewTasks: vi.fn() }))

const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listLegacyReviewTasksMock = vi.mocked(listLegacyReviewTasks)

function renderReview() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  listReviewSessionsMock.mockResolvedValue([])
  listLegacyReviewTasksMock.mockResolvedValue({
    items: [],
    counts: { legacy_weakness: 0, legacy_recall: 0 },
    readOnly: true,
    copiedState: false,
    legacyStatuses: ['pending', 'in_progress', 'awaiting_validation', 'validated'],
    mastery: null,
  })
})

describe('ReviewPage', () => {
  it('offers learning and legacy-queue entries when there is nothing to review', async () => {
    renderReview()

    expect(await screen.findByTestId('review-empty')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '去学习' })).toHaveAttribute('href', '/learning')
    expect(screen.getAllByRole('link', { name: '打开旧复习队列' })[0]).toHaveAttribute('href', '/weakness')
    // 结束一次复习 ≠ 掌握：页面不出现掌握结论。
    expect(screen.queryByText(/已掌握/)).not.toBeInTheDocument()
  })

  it('reports each interface failure separately instead of an empty queue', async () => {
    listReviewSessionsMock.mockRejectedValue(new Error('会话接口不可用'))
    renderReview()

    expect(await screen.findByText('读取复习会话失败：会话接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('review-empty')).not.toBeInTheDocument()
    expect(screen.getByText(/旧复习队列目前为空/)).toBeInTheDocument()
  })

  it('lists sessions and counts the legacy queue read-only', async () => {
    listReviewSessionsMock.mockResolvedValue([{
      id: 'session_1',
      scopeKind: 'note',
      scope: { kind: 'note', noteId: 'note_1' } as never,
      state: 'completed',
      revision: 3,
      activityId: null,
      title: '二分查找',
      createdAt: '2026-11-01T00:00:00Z',
      updatedAt: '2026-11-02T00:00:00Z',
      startedAt: '2026-11-01T00:00:00Z',
      endedAt: '2026-11-02T00:00:00Z',
      mastery: null,
      capabilityConclusion: null,
    }])
    listLegacyReviewTasksMock.mockResolvedValue({
      items: [{ reviewTaskId: 'task_1' } as never],
      counts: { legacy_weakness: 1, legacy_recall: 0 },
      readOnly: true,
      copiedState: false,
      legacyStatuses: ['pending'],
      mastery: null,
    })

    renderReview()

    const sessions = await screen.findByTestId('review-sessions')
    expect(sessions).toHaveTextContent('二分查找')
    expect(sessions).toHaveTextContent('已结束')
    expect(await screen.findByText(/旧队列中有 1 条待处理记录/)).toBeInTheDocument()
  })
})
