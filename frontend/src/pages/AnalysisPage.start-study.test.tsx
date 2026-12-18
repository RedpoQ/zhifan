/**
 * Issue #288 P3：资料侧的显式学习动作。
 *
 * 「已组织教学的单元」上有一个真实按钮「开始学习」，它创建或复用该单元的学习
 * 线程并落到 `/threads/:id`（两条旅程共用同一个工作台）。阅读、切章节、打开
 * 学习地图都不经过这个动作，所以都不会建线程。
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  TeachingOutlineResponse,
} from '@/lib/api-types'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { AnalysisPage } from '@/pages/AnalysisPage'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: true })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

vi.mock('@/lib/study-thread/open-unit-thread', () => ({
  findOrCreateUnitThread: vi.fn(),
}))

const DOCUMENT: DocumentDetailResponse = {
  id: 'doc-1',
  title: '计算机网络基础',
  fileName: 'network.md',
  pageCount: 1,
  chunkCount: 6,
  status: 'ready',
  createdAt: '2026-11-10T00:00:00Z',
}

const UNIT: LearningUnitResponse = {
  id: 'lu-1',
  documentId: 'doc-1',
  title: '一、分层模型',
  summary: '摘要',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [{ page: 1, excerpt: '原文', chunkId: 'chunk-1' }],
  status: 'active',
}

function LocationProbe() {
  const location = useLocation()
  return <p data-testid="path">{location.pathname}</p>
}

const UNIT_2: LearningUnitResponse = {
  id: 'lu-2',
  documentId: 'doc-1',
  title: '二、传输层',
  summary: '第二单元摘要',
  keyPoints: [],
  difficulties: [],
  sourceRefs: [{ page: 2, excerpt: '第二段原文', chunkId: 'chunk-2' }],
  status: 'active',
}

function ThreadWithReturn() {
  const location = useLocation()
  return (
    <div>
      <p data-testid="path">{location.pathname}</p>
      <Link to="/analysis/doc-1">返回学习地图</Link>
    </div>
  )
}

const READING_OUTLINE: TeachingOutlineResponse = {
  documentId: 'doc-1',
  organizedRanges: [],
  unorganizedRanges: [],
  organizedChunkCount: 0,
  totalChunkCount: 4,
  sections: [
    {
      key: 'network / 一、分层模型',
      title: '一、分层模型',
      section: 'network / 一、分层模型',
      chunkIds: ['chunk-1', 'chunk-2'],
      charCount: 40,
      pageStart: 1,
      pageEnd: 1,
      unitIds: [],
    },
    {
      key: 'network / 二、传输层',
      title: '二、传输层',
      section: 'network / 二、传输层',
      chunkIds: ['chunk-3', 'chunk-4'],
      charCount: 40,
      pageStart: 1,
      pageEnd: 1,
      unitIds: [],
    },
  ],
}

function renderMap() {
  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/threads/:threadId" element={<ThreadWithReturn />} />
        <Route path="/read/:documentId" element={<LocationProbe />} />
        <Route path="/read/:documentId/:unitId" element={<LocationProbe />} />
        <Route path="/recall/:documentId/:unitId" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  resetUnitsPolicyCache()
  vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
  vi.mocked(api.getDocumentById).mockResolvedValue(DOCUMENT)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [UNIT],
    total: 1,
  })
  vi.mocked(api.getWeaknessItems).mockResolvedValue({
    documentId: 'doc-1',
    items: [],
    total: 0,
  })
  vi.mocked(api.getTeachingOutline).mockResolvedValue(READING_OUTLINE)
  vi.mocked(findOrCreateUnitThread).mockResolvedValue('thread-9')
})

describe('starting a study thread from an organized unit', () => {
  it('offers the explicit action on both the row and the detail panel', async () => {
    renderMap()

    const buttons = await screen.findAllByRole('button', { name: '开始学习' })
    expect(buttons).toHaveLength(2)
    // 只出现在「单元学习方式」这一组动作里，不是页头或全局导航。
    for (const button of buttons) {
      expect(button.closest('nav')?.getAttribute('aria-label')).toBe('单元学习方式')
    }
  })

  it('marks each unit action group with its unit and place', async () => {
    renderMap()

    const groups = await screen.findAllByRole('navigation', { name: '单元学习方式' })
    expect(groups).toHaveLength(2)
    expect(groups.map((group) => group.getAttribute('data-unit-actions-place'))).toEqual([
      'row',
      'panel',
    ])
    for (const group of groups) {
      expect(group.getAttribute('data-unit-id')).toBe('lu-1')
    }
    expect(screen.getByTestId('start-unit-study-row')).toBeInTheDocument()
    expect(screen.getByTestId('start-unit-study-panel')).toBeInTheDocument()
  })

  it('creates or reopens the unit thread and lands on the shared workbench', async () => {
    const user = userEvent.setup()
    renderMap()

    await user.click((await screen.findAllByRole('button', { name: '开始学习' }))[0])

    expect(await screen.findByTestId('path')).toHaveTextContent('/threads/thread-9')
    expect(findOrCreateUnitThread).toHaveBeenCalledTimes(1)
    expect(vi.mocked(findOrCreateUnitThread).mock.calls[0][0]).toMatchObject({
      id: 'lu-1',
      documentId: 'doc-1',
      title: '一、分层模型',
    })
  })

  it('ignores a second click while the first one is still opening', async () => {
    const user = userEvent.setup()
    let release: (threadId: string) => void = () => {}
    vi.mocked(findOrCreateUnitThread).mockImplementation(
      () => new Promise<string>((resolve) => { release = resolve }),
    )
    renderMap()

    const button = (await screen.findAllByRole('button', { name: '开始学习' }))[0]
    await user.click(button)
    await user.click(button)

    expect(findOrCreateUnitThread).toHaveBeenCalledTimes(1)
    release('thread-9')
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/threads/thread-9'))
  })

  it('shows the failure instead of navigating when the thread cannot be opened', async () => {
    const user = userEvent.setup()
    vi.mocked(findOrCreateUnitThread).mockRejectedValue(new Error('读取学习线程失败'))
    renderMap()

    await user.click((await screen.findAllByRole('button', { name: '开始学习' }))[0])

    expect(await screen.findByRole('alert')).toHaveTextContent('读取学习线程失败')
    expect(screen.queryByTestId('path')).toBeNull()
  })

  it('does not create a thread from the imported reading entry before teaching exists', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    const user = userEvent.setup()
    renderMap()

    await screen.findByText('已导入，可以阅读')
    await user.click(screen.getByRole('link', { name: '一、分层模型' }))
    expect(await screen.findByTestId('path')).toHaveTextContent('/read/doc-1')
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
  })

  it('does not reopen or create a thread just by refreshing or returning to an organized map', async () => {
    const first = renderMap()
    await screen.findAllByRole('button', { name: '开始学习' })
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
    first.unmount()

    renderMap()
    await screen.findAllByRole('button', { name: '开始学习' })
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(screen.queryByTestId('path')).toBeNull()
  })

  it('does not touch study threads when the unit is only read', async () => {
    const user = userEvent.setup()
    renderMap()

    await user.click((await screen.findAllByRole('link', { name: '阅读完整正文' }))[0])

    expect(await screen.findByTestId('path')).toHaveTextContent('/read/doc-1/lu-1')
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})


function twoUnitMap() {
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    units: [UNIT, UNIT_2],
    total: 2,
  })
}

function rowTrigger(index: number): HTMLElement {
  return globalThis.document.querySelectorAll<HTMLElement>('article[data-unit-id] > div details > summary')[index]
}

function detailPanel(): HTMLElement {
  return globalThis.document.querySelector<HTMLElement>('[data-unit-detail-status="ready"]')!
}

describe('chapter menu keyboard and chapter identity', () => {
  it('opens by keyboard, selects that chapter, and Escape closes to the trigger', async () => {
    const user = userEvent.setup()
    twoUnitMap()
    renderMap()

    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('article[data-unit-id]')).toHaveLength(2),
    )
    const trigger = rowTrigger(1)
    trigger.focus()
    await user.keyboard('{Enter}')

    const details = trigger.closest('details')!
    expect(details).toHaveAttribute('open')
    expect(detailPanel()).toHaveAttribute('data-unit-id', UNIT_2.id)
    expect(detailPanel()).toHaveTextContent(UNIT_2.title)
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()

    await user.keyboard('{Escape}')

    expect(details).not.toHaveAttribute('open')
    expect(trigger).toHaveFocus()
  })

  it('selects a chapter action with the keyboard from the open menu', async () => {
    const user = userEvent.setup()
    twoUnitMap()
    renderMap()

    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('article[data-unit-id]')).toHaveLength(2),
    )
    const trigger = rowTrigger(1)
    const rowMenu = trigger.closest('details')!
    trigger.focus()
    await user.keyboard('{Enter}')
    expect(rowMenu).toHaveAttribute('open')
    const recall = within(rowMenu).getByRole('link', { name: '直接主动回忆' })
    recall.focus()
    expect(recall).toHaveFocus()
    await user.keyboard('{Enter}')

    expect(await screen.findByTestId('path')).toHaveTextContent('/recall/doc-1/lu-2')
  })

  it('closes when clicking outside the menu', async () => {
    const user = userEvent.setup()
    twoUnitMap()
    renderMap()

    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('article[data-unit-id]')).toHaveLength(2),
    )
    const trigger = rowTrigger(0)
    await user.click(trigger)
    const details = trigger.closest('details')!
    expect(details).toHaveAttribute('open')

    await user.click(screen.getByRole('heading', { name: '学习单元' }))

    expect(details).not.toHaveAttribute('open')
  })

  it('runs the detail action for the chapter selected by opening its menu', async () => {
    const user = userEvent.setup()
    twoUnitMap()
    renderMap()

    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('article[data-unit-id]')).toHaveLength(2),
    )
    await user.click(rowTrigger(1))
    const panel = detailPanel()
    const panelActions = panel.querySelector('nav[aria-label="单元学习方式"]') as HTMLElement
    expect(panelActions).toHaveAttribute('data-unit-id', UNIT_2.id)
    await user.click(panelActions.querySelector('[data-testid="start-unit-study-panel"]')!)

    expect(await screen.findByTestId('path')).toHaveTextContent('/threads/thread-9')
    expect(findOrCreateUnitThread).toHaveBeenCalledTimes(1)
    expect(vi.mocked(findOrCreateUnitThread).mock.calls[0][0]).toMatchObject({
      id: UNIT_2.id,
      documentId: 'doc-1',
      title: UNIT_2.title,
    })
  })

  it('reopens the same thread when starting study again from the map', async () => {
    const user = userEvent.setup()
    twoUnitMap()
    renderMap()

    await user.click((await screen.findAllByRole('button', { name: '开始学习' }))[0])
    expect(await screen.findByTestId('path')).toHaveTextContent('/threads/thread-9')

    await user.click(screen.getByRole('link', { name: '返回学习地图' }))
    await user.click((await screen.findAllByRole('button', { name: '开始学习' }))[0])

    expect(await screen.findByTestId('path')).toHaveTextContent('/threads/thread-9')
    expect(findOrCreateUnitThread).toHaveBeenCalledTimes(2)
    expect(vi.mocked(findOrCreateUnitThread).mock.calls[1][0]).toMatchObject({ id: UNIT.id })
  })
})
