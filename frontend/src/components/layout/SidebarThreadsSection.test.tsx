import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SidebarThreadsSection } from '@/components/layout/SidebarThreadsSection'

const {
  getDocumentsMock,
  getLearningUnitsMock,
  hideLearningUnitMock,
  mergeLearningUnitsMock,
  listStudyThreadsMock,
  createStudyThreadMock,
} = vi.hoisted(() => ({
  getDocumentsMock: vi.fn(),
  getLearningUnitsMock: vi.fn(),
  hideLearningUnitMock: vi.fn(),
  mergeLearningUnitsMock: vi.fn(),
  listStudyThreadsMock: vi.fn(),
  createStudyThreadMock: vi.fn(),
}))

vi.mock('@/lib/api', () => ({
  getDocuments: getDocumentsMock,
  getLearningUnits: getLearningUnitsMock,
  hideLearningUnit: hideLearningUnitMock,
  mergeLearningUnits: mergeLearningUnitsMock,
}))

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

describe('SidebarThreadsSection ergonomics and hide confirmation', () => {
  it('uses >=36px (min-h-9) clickable targets on filter tabs and chapter rows', async () => {
    renderSection()
    await screen.findByText('第一章 向量空间')

    const allTab = screen.getByRole('tab', { name: '全部章节' })
    const dueTab = screen.getByRole('tab', { name: /待复查/ })
    expect(allTab).toHaveClass('min-h-9')
    expect(dueTab).toHaveClass('min-h-9')

    const chapterBtn = screen.getByRole('button', { name: /^(待复查)?第一章 向量空间$/ })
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
    await waitFor(() => expect(screen.queryByRole('button', { name: /^(待复查)?第一章 向量空间$/ })).toBeNull())
    expect(screen.getByRole('button', { name: '第二章 线性变换' })).toBeInTheDocument()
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
    expect(screen.getByRole('button', { name: /^(待复查)?第一章 向量空间$/ })).toBeInTheDocument()
  })

  it('calls onNavigate when opening an existing chapter thread', async () => {
    const onNavigate = vi.fn()
    renderSection({ onNavigate })
    const chapterBtn = await screen.findByRole('button', { name: /^(待复查)?第一章 向量空间$/ })
    fireEvent.click(chapterBtn)
    expect(onNavigate).toHaveBeenCalledTimes(1)
  })
})
