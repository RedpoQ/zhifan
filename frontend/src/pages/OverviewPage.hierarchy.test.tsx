import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import type { DocumentListItem } from '@/lib/api-types'
import { getGoal, listGoals } from '@/lib/clients/goals'
import { listReviewSchedules, listReviewSessions } from '@/lib/clients/review'
import { getCurrentDocumentFromStorage, saveCurrentDocumentId } from '@/lib/document-session'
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

const getDocumentsMock = vi.mocked(getDocuments)
const listGoalsMock = vi.mocked(listGoals)
const getGoalMock = vi.mocked(getGoal)
const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listReviewSchedulesMock = vi.mocked(listReviewSchedules)

function documentItem(id: string, title: string): DocumentListItem {
  return {
    id,
    title,
    fileName: `${id}.pdf`,
    pageCount: 3,
    chunkCount: 6,
    status: 'ready',
    createdAt: '2026-11-02T00:00:00Z',
  }
}

function renderOverview() {
  return render(<MemoryRouter><OverviewPage /></MemoryRouter>)
}

/** 「主按钮」= 实心 `--primary` 底的控件；secondary/ghost 都不算。 */
function primaryControls(container: HTMLElement): Element[] {
  return Array.from(container.querySelectorAll('button, a')).filter((element) =>
    (element.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
  )
}

/**
 * 卡片重量（F13）：主层级 `SURFACE_SECTION` 带 `shadow-card`，次层级只有浅底色。
 * 空状态卡片是补充信息，不能跟页面主区同重。
 */
function cardToneFor(element: Element | null): 'primary' | 'supporting' | 'missing' {
  const card = element?.closest('section')
  if (!card) return 'missing'
  return (card.getAttribute('class') ?? '').includes('shadow-card') ? 'primary' : 'supporting'
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  listGoalsMock.mockResolvedValue({ goals: [], total: 0 })
  // 本文件的用例都不读计划项：没有已采纳计划的目标不会触发这次读取。
  getGoalMock.mockRejectedValue(new Error('测试未提供目标详情'))
  getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })
  listReviewSessionsMock.mockResolvedValue([])
  listReviewSchedulesMock.mockResolvedValue([])
})

describe('OverviewPage current-document pointer', () => {
  it('drops a pointer whose document is no longer in the server list', async () => {
    // 遗留指针：localStorage 里有 doc_stale，服务端资料列表里没有它。
    saveCurrentDocumentId('doc_stale')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })

    const { container } = renderOverview()

    // 无当前资料的分支，且屏幕上不出现裸 id（原来会深链到 /analysis/doc_stale）。
    expect(await screen.findByTestId('overview-no-current-document')).toBeInTheDocument()
    expect(container.textContent).not.toContain('doc_stale')
    await waitFor(() => expect(getCurrentDocumentFromStorage()).toBeNull())
  })

  it('keeps the pointer when the server list still contains it', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })

    renderOverview()

    expect(await screen.findByText('第一章', { selector: 'span.font-medium' })).toBeInTheDocument()
    expect(screen.queryByTestId('overview-no-current-document')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '学习地图' })).toHaveAttribute(
      'href',
      '/analysis/doc_1',
    )
    expect(getCurrentDocumentFromStorage()?.id).toBe('doc_1')
  })

  it('neither claims nor erases the pointer while the list is unreadable', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockRejectedValue(new Error('列表接口不可用'))

    const { container } = renderOverview()

    // 读不到列表就无法校验：既不说“没有当前资料”，也不把裸 id 当作标题。
    await waitFor(() =>
      expect(within(screen.getByTestId('overview-fact-activity')).getByRole('alert')).toHaveTextContent(
        /资料读取失败/,
      ),
    )
    expect(screen.queryByTestId('overview-no-current-document')).not.toBeInTheDocument()
    expect(container.textContent).not.toContain('doc_1')
    expect(getCurrentDocumentFromStorage()?.id).toBe('doc_1')
  })

  it('clearing is silent: no toast, no alert, page keeps rendering', async () => {
    saveCurrentDocumentId('doc_stale')
    getDocumentsMock.mockResolvedValue({ documents: [], total: 0 })

    renderOverview()

    expect(await screen.findByTestId('overview-no-current-document')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})

describe('OverviewPage action hierarchy', () => {
  it('keeps at most one primary action on an empty overview', async () => {
    const { container } = renderOverview()

    expect(await screen.findByTestId('overview-no-documents')).toBeInTheDocument()
    expect(await screen.findByTestId('overview-no-activity')).toBeInTheDocument()
    expect(await screen.findByTestId('overview-no-goals')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryAllByRole('status')).toHaveLength(0))

    expect(primaryControls(container)).toHaveLength(1)
  })

  it('offers “导入资料” exactly once on an empty overview', async () => {
    renderOverview()

    expect(await screen.findByTestId('overview-no-documents')).toBeInTheDocument()

    const importLinks = screen.getAllByRole('link', { name: '导入资料' })
    expect(importLinks).toHaveLength(1)
    expect(importLinks[0]).toHaveAttribute('href', '/upload')
  })

  it('keeps at most one primary action when a current document exists', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })

    const { container } = renderOverview()

    expect(await screen.findByRole('link', { name: '学习地图' })).toBeInTheDocument()
    expect(primaryControls(container)).toHaveLength(1)
  })
})

// ---------------------------------------------------------------------------
// F13：空状态卡片不能跟主区同重。空数据库时四张卡都是“还没有……”——
// 每一张都应降到 `tone="supporting"`；有内容时回到主层级。
// ---------------------------------------------------------------------------

describe('OverviewPage card weight', () => {
  it('drops every empty-state card to the supporting tone', async () => {
    const { container } = renderOverview()

    expect(await screen.findByTestId('overview-no-current-document')).toBeInTheDocument()
    expect(await screen.findByTestId('overview-no-goals')).toBeInTheDocument()
    expect(await screen.findByTestId('overview-no-documents')).toBeInTheDocument()
    expect(await screen.findByTestId('overview-no-activity')).toBeInTheDocument()

    for (const testId of [
      'overview-no-current-document',
      'overview-no-goals',
      'overview-no-documents',
      'overview-no-activity',
    ]) {
      expect(cardToneFor(screen.getByTestId(testId)), testId).toBe('supporting')
    }

    // 四张卡都降级后，页面上不再有任何 `shadow-card` 级别的卡片。
    expect(container.querySelectorAll('.shadow-card')).toHaveLength(0)
  })

  it('keeps the primary tone once a card actually has content', async () => {
    saveCurrentDocumentId('doc_1')
    getDocumentsMock.mockResolvedValue({ documents: [documentItem('doc_1', '第一章')], total: 1 })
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

    renderOverview()

    const currentDocument = await screen.findByText('第一章', { selector: 'span.font-medium' })
    const goalsCardBody = await screen.findByText('共 1 个目标。')
    expect(cardToneFor(currentDocument)).toBe('primary')
    expect(cardToneFor(goalsCardBody)).toBe('primary')
  })

  it('does not fake an empty state while a card is still loading', async () => {
    listGoalsMock.mockReturnValue(new Promise(() => {}))

    renderOverview()

    // 读取中不是“空”：目标卡不得降级为 supporting（用于空状态的重量）。
    const loading = await screen.findByText('正在读取目标…')
    expect(cardToneFor(loading)).toBe('primary')
  })
})

/**
 * A3：1440×900 下「在学资料」「最近活动」两张空状态卡被网格拉成与「继续学习」同高，
 * 内容只有一行却留大片空白。空状态卡应该按内容高度收敛——修法是让网格不拉伸子项，
 * 不是给空状态卡塞占位内容或固定高度。
 */
describe('OverviewPage card heights', () => {
  it('does not stretch empty-state cards to the tallest card in the row', async () => {
    renderOverview()

    const grid = await screen.findByTestId('overview-card-grid')
    // 网格不再把子项拉齐到行高（`items-stretch` 是默认值，正是问题本身）。
    expect(grid.className).toContain('items-start')
    expect(grid.className).not.toContain('items-stretch')
    // 也不允许用固定行高 / 占位凑齐：卡内没有 h-full 之类的等高声明。
    const cards = Array.from(grid.querySelectorAll('section'))
    expect(cards.length).toBeGreaterThanOrEqual(4)
    for (const card of cards) {
      expect(card.className).not.toContain('h-full')
      expect(card.className).not.toMatch(/\bmin-h-\[/)
    }
  })
})
