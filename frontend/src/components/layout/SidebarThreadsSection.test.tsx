import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'
import type { ReleaseState, UnitRelease } from '@/lib/clients/release'
import { SIDEBAR_MAP_EXPANSION_STORAGE_KEY } from '@/lib/sidebar-map-preferences'

const {
  getDocumentsMock,
  getLearningUnitsMock,
  hideLearningUnitMock,
  mergeLearningUnitsMock,
  listStudyThreadsMock,
  createStudyThreadMock,
  getLearningUnitsReleaseMock,
} = vi.hoisted(() => ({
  getDocumentsMock: vi.fn(),
  getLearningUnitsMock: vi.fn(),
  hideLearningUnitMock: vi.fn(),
  mergeLearningUnitsMock: vi.fn(),
  listStudyThreadsMock: vi.fn(),
  createStudyThreadMock: vi.fn(),
  getLearningUnitsReleaseMock: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getDocuments: getDocumentsMock,
  getLearningUnits: getLearningUnitsMock,
  hideLearningUnit: hideLearningUnitMock,
  mergeLearningUnits: mergeLearningUnitsMock,
}))

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getLearningUnitsRelease: getLearningUnitsReleaseMock }
})

vi.mock('@/lib/clients/study-threads', () => ({
  createStudyThread: createStudyThreadMock,
  listStudyThreads: listStudyThreadsMock,
  nextIdempotencyKey: vi.fn(() => 'idem-1'),
  notifyStudyThreadsChanged: vi.fn(),
  subscribeStudyThreadsChanged: vi.fn(() => () => undefined),
}))

const DOC = {
  id: 'doc-1',
  title: '线性代数导论',
  fileName: 'linear-algebra.pdf',
  pageCount: 12,
  chunkCount: 24,
  status: 'ready' as const,
  createdAt: '2026-11-20T00:00:00Z',
}

const UNIT_1 = {
  id: 'unit-1',
  documentId: 'doc-1',
  title: '第一章 向量空间',
  summary: '向量空间基础',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [],
  status: 'ready' as const,
  dueCount: 1,
}

function releaseFixture(unitId: string, state: ReleaseState): UnitRelease {
  return {
    learningUnitId: unitId,
    state,
    consecutiveIndependentPasses: 0,
    isBlindSpot: false,
    conditions: {
      inSessionIndependentPass: false,
      crossDayIndependentPasses: 0,
      requiredCrossDayIndependentPasses: 2,
    },
  }
}

const UNIT_2 = {
  id: 'unit-2',
  documentId: 'doc-1',
  title: '第二章 线性变换',
  summary: '线性变换基础',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [],
  status: 'ready' as const,
  dueCount: 0,
}

function renderSection(props: { onNavigate?: () => void } = {}) {
  return render(
    <MemoryRouter initialEntries={['/threads/thread-1']}>
      <Routes>
        <Route
          path="*"
          element={<SidebarThreadsSection collapsed={false} onNavigate={props.onNavigate} />}
        />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getDocumentsMock.mockResolvedValue({ documents: [DOC], total: 1 })
  getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units: [UNIT_1, UNIT_2], total: 2 })
  hideLearningUnitMock.mockResolvedValue({ status: 'hidden' })
  getLearningUnitsReleaseMock.mockReset()
  getLearningUnitsReleaseMock.mockImplementation(async (unitIds: string[]) =>
    new Map(unitIds.map((id) => [id, releaseFixture(id, 'not_started')])),
  )
  listStudyThreadsMock.mockResolvedValue({
    threads: [
      {
        id: 'thread-1',
        title: '第一章 向量空间',
        problemStatement: '向量空间基础',
        sourceRef: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      },
    ],
    nextCursor: null,
  })
})

it('reads documents, threads, units and releases only while expanded', async () => {
  const docs = Array.from({ length: 12 }, (_, index) => ({ ...DOC, id: `doc-${index + 1}` }))
  getDocumentsMock.mockResolvedValue({ documents: docs, total: docs.length })
  getLearningUnitsMock.mockImplementation(async (documentId: string) => ({
    documentId,
    units: [UNIT_1, UNIT_2, UNIT_2].map((unit, index) => ({
      ...unit, id: `${documentId}-unit-${index + 1}`, documentId,
    })),
    total: 3,
  }))
  const tree = (collapsed: boolean, refreshNonce = 0) => (
    <MemoryRouter><SidebarThreadsSection collapsed={collapsed} refreshNonce={refreshNonce} /></MemoryRouter>
  )
  const reads = () => [
    getDocumentsMock, listStudyThreadsMock, getLearningUnitsMock, getLearningUnitsReleaseMock,
  ].map((client) => client.mock.calls.length)

  vi.useFakeTimers()
  try {
    const { rerender } = render(tree(true))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(reads()).toEqual([0, 0, 0, 0])

    rerender(tree(false))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(reads()).toEqual([1, 1, 12, 1])
    expect(getLearningUnitsReleaseMock.mock.calls[0]?.[0]).toHaveLength(36)
    expect(screen.getByRole('region', { name: '课程与章节' })).toBeInTheDocument()

    rerender(tree(true, 1))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(reads()).toEqual([1, 1, 12, 1])
    expect(screen.queryByRole('region', { name: '课程与章节' })).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})

describe('SidebarThreadsSection ergonomics and hide confirmation', () => {
  it('uses >=36px (min-h-9) clickable targets on filter tabs and chapter rows', async () => {
    renderSection()
    await screen.findByText('第一章 向量空间')

    const allTab = screen.getByRole('tab', { name: '全部章节' })
    const dueTab = screen.getByRole('tab', { name: /待复查/ })
    expect(allTab).toHaveClass('min-h-9')
    expect(dueTab).toHaveClass('min-h-9')

    const chapterBtn = screen.getByRole('button', { name: /^(待复查)?第一章 向量空间/ })
    expect(chapterBtn).toHaveClass('min-h-9')

    // 核心学习动作（在工作区阅读）始终可见，管理动作放在按意图显隐容器内
    const readBtn = screen.getByRole('button', { name: '在工作区阅读 第一章 向量空间' })
    const manageGroup = screen.getAllByTestId('chapter-manage-actions')[0]!
    expect(manageGroup.contains(readBtn)).toBe(false)
    expect(manageGroup.className).toContain('group-hover:opacity-100')
    expect(manageGroup.className).toContain('group-focus-within:opacity-100')
    expect(readBtn.querySelector('svg')).toHaveAttribute('width', '18')
    expect(readBtn.querySelector('svg')).toHaveAttribute('stroke-width', '1.5')
  })

  it('requires explicit confirmation before hiding a chapter and supports cancel/Escape/filter switch', async () => {
    renderSection()
    await screen.findByText('第一章 向量空间')

    fireEvent.click(screen.getByRole('button', { name: '移除章节 第一章 向量空间' }))
    expect(hideLearningUnitMock).not.toHaveBeenCalled()

    const confirmBox = screen.getByTestId('confirm-hide-unit-unit-1')
    expect(confirmBox).toHaveTextContent('确定移除章节「第一章 向量空间」？')

    // 取消不调用 hideLearningUnit
    fireEvent.click(within(confirmBox).getByRole('button', { name: '取消' }))
    expect(screen.queryByTestId('confirm-hide-unit-unit-1')).toBeNull()
    expect(hideLearningUnitMock).not.toHaveBeenCalled()

    // Esc 取消
    fireEvent.click(screen.getByRole('button', { name: '移除章节 第一章 向量空间' }))
    const confirmBoxForEsc = screen.getByTestId('confirm-hide-unit-unit-1')
    fireEvent.keyDown(confirmBoxForEsc, { key: 'Escape' })
    expect(screen.queryByTestId('confirm-hide-unit-unit-1')).toBeNull()
    expect(hideLearningUnitMock).not.toHaveBeenCalled()

    // 切换筛选清空确认态
    fireEvent.click(screen.getByRole('button', { name: '移除章节 第一章 向量空间' }))
    expect(screen.getByTestId('confirm-hide-unit-unit-1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: /待复查/ }))
    expect(screen.queryByTestId('confirm-hide-unit-unit-1')).toBeNull()
    expect(hideLearningUnitMock).not.toHaveBeenCalled()
  })

  it('calls hideLearningUnit once on confirm and removes the chapter from the list', async () => {
    renderSection()
    await screen.findByText('第一章 向量空间')

    fireEvent.click(screen.getByRole('button', { name: '移除章节 第一章 向量空间' }))
    const confirmBox = screen.getByTestId('confirm-hide-unit-unit-1')
    fireEvent.click(within(confirmBox).getByRole('button', { name: '确认移除' }))

    await waitFor(() => expect(hideLearningUnitMock).toHaveBeenCalledTimes(1))
    expect(hideLearningUnitMock).toHaveBeenCalledWith('unit-1')
    await waitFor(() => expect(screen.queryByRole('button', { name: /^(待复查)?第一章 向量空间/ })).toBeNull())
    expect(screen.getByRole('button', { name: /^第二章 线性变换/ })).toBeInTheDocument()
  })

  it('keeps the chapter and displays an alert when hideLearningUnit fails', async () => {
    hideLearningUnitMock.mockRejectedValueOnce(new Error('network error'))
    renderSection()
    await screen.findByText('第一章 向量空间')

    fireEvent.click(screen.getByRole('button', { name: '移除章节 第一章 向量空间' }))
    const confirmBox = screen.getByTestId('confirm-hide-unit-unit-1')
    fireEvent.click(within(confirmBox).getByRole('button', { name: '确认移除' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('移除章节失败，请稍后重试')
    expect(screen.getByRole('button', { name: /^(待复查)?第一章 向量空间/ })).toBeInTheDocument()
  })

  it.each([
    { label: '0', states: ['not_started', 'not_started'] as const, expected: '已释放 0/2' },
    { label: '部分', states: ['released', 'learning'] as const, expected: '已释放 1/2' },
    { label: '全部', states: ['released', 'released'] as const, expected: '已释放 2/2' },
  ])('显示 $label 释放的真实投影计数', async ({ states, expected }) => {
    getLearningUnitsReleaseMock.mockImplementation(async (unitIds: string[]) =>
      new Map(unitIds.map((id) => [id, releaseFixture(id, states[id === 'unit-1' ? 0 : 1])])),
    )
    renderSection()

    const project = await screen.findByRole('button', { name: new RegExp(expected) })
    expect(project).toHaveTextContent(expected)
    expect(project).not.toHaveTextContent('%')
    expect(getLearningUnitsReleaseMock).toHaveBeenCalledExactlyOnceWith(
      ['unit-1', 'unit-2'], expect.any(AbortSignal),
    )
  })

  it('四种单元状态使用共享映射的符号与文案', async () => {
    const states: ReleaseState[] = ['not_started', 'learning', 'consolidating', 'released']
    const units = states.map((_, index) => ({
      ...UNIT_1,
      id: `unit-${index + 1}`,
      title: `状态单元 ${index + 1}`,
    }))
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units, total: units.length })
    getLearningUnitsReleaseMock.mockImplementation(async (unitIds: string[]) =>
      new Map(unitIds.map((id) => {
        const index = Number(id.slice('unit-'.length)) - 1
        return [id, releaseFixture(id, states[index]!)]
      })),
    )
    renderSection()

    await waitFor(() => expect(screen.getByTestId('unit-release-unit-4')).toHaveTextContent('● 已释放'))
    expect(screen.getByTestId('unit-release-unit-1')).toHaveTextContent('○ 未开始')
    expect(screen.getByTestId('unit-release-unit-2')).toHaveTextContent('◐ 学习中')
    expect(screen.getByTestId('unit-release-unit-3')).toHaveTextContent('◐ 巩固中')
  })

  it('缺少任一投影时不猜项目计数，缺席单元显示不可用', async () => {
    getLearningUnitsReleaseMock.mockResolvedValue(new Map([
      ['unit-1', releaseFixture('unit-1', 'released')],
    ]))
    renderSection()

    await waitFor(() => expect(screen.getByTestId('unit-release-unit-2')).toHaveTextContent('释放状态不可用'))
    expect(screen.getByTestId('unit-release-unit-1')).toHaveTextContent('● 已释放')
    expect(screen.getByRole('button', { name: /线性代数导论/ })).toHaveTextContent('释放状态不可用')
    expect(screen.getByRole('button', { name: /线性代数导论/ })).not.toHaveTextContent('已释放')
  })

  it('项目组支持 Tab 与 Enter 展开收起', async () => {
    const user = userEvent.setup()
    renderSection()
    const project = await screen.findByRole('button', { name: /线性代数导论/ })
    await screen.findByText('第一章 向量空间')

    project.focus()
    expect(project).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(screen.queryByText('第一章 向量空间')).not.toBeInTheDocument()
    expect(project).toHaveAttribute('aria-expanded', 'false')
    await user.keyboard('{Enter}')
    expect(screen.getByText('第一章 向量空间')).toBeInTheDocument()
  })

  it('折叠状态在重新挂载后恢复', async () => {
    const first = renderSection()
    const project = await screen.findByRole('button', { name: /线性代数导论/ })
    fireEvent.click(project)
    expect(screen.queryByText('第一章 向量空间')).not.toBeInTheDocument()
    expect(JSON.parse(window.localStorage.getItem(SIDEBAR_MAP_EXPANSION_STORAGE_KEY)!)).toEqual({
      'doc-1': false,
    })
    first.unmount()

    renderSection()
    await screen.findByRole('button', { name: /线性代数导论/ })
    expect(screen.queryByText('第一章 向量空间')).not.toBeInTheDocument()
  })

  it('超过 20 个单元时默认收起且不渲染单元行', async () => {
    const units = Array.from({ length: 21 }, (_, index) => ({
      ...UNIT_1,
      id: `unit-${index + 1}`,
      title: `大项目单元 ${index + 1}`,
    }))
    getLearningUnitsMock.mockResolvedValue({ documentId: 'doc-1', units, total: units.length })
    const user = userEvent.setup()
    renderSection()

    const project = await screen.findByRole('button', { name: /线性代数导论/ })
    expect(project).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('大项目单元 21')).not.toBeInTheDocument()
    await user.click(project)
    expect(await screen.findByText('大项目单元 21')).toBeInTheDocument()
  })

  it('calls onNavigate when opening an existing chapter thread', async () => {
    const onNavigate = vi.fn()
    renderSection({ onNavigate })
    const chapterBtn = await screen.findByRole('button', { name: /^(待复查)?第一章 向量空间/ })
    expect(chapterBtn.className).toContain('bg-[var(--surface-container)]')
    fireEvent.click(chapterBtn)
    expect(onNavigate).toHaveBeenCalledTimes(1)
  })
})
