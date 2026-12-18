import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { buttonVariants } from '@/components/ui/button-variants'
import * as api from '@/lib/api'
import type {
  DocumentDetailResponse,
  LearningUnitResponse,
  TeachingOutlineResponse,
} from '@/lib/api-types'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { AnalysisPage } from '@/pages/AnalysisPage'

/** 学习地图上的 `role="status"` 文案：加载中、重新解析回执共用这个角色。 */
function statusTexts(): string[] {
  return screen.queryAllByRole('status').map((node) => node.textContent ?? '')
}

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getDocumentById: vi.fn(),
  getLearningUnits: vi.fn(),
  getTeachingOutline: vi.fn(),
  getUnitsPolicy: vi.fn(async () => ({ onDemand: false })),
  getWeaknessItems: vi.fn(),
  reprocessDocument: vi.fn(),
}))

const documentFixture: DocumentDetailResponse = {
  id: 'doc-1',
  title: '测试资料',
  fileName: 'test.pdf',
  pageCount: 1,
  chunkCount: 1,
  status: 'ready',
  createdAt: '2026-09-04T00:00:00Z',
}

function learningUnit(overrides: Partial<LearningUnitResponse> = {}): LearningUnitResponse {
  return {
    id: 'lu-1',
    documentId: documentFixture.id,
    title: '主题一',
    summary: '这是当前学习单元的摘要。',
    keyPoints: ['要点一', '要点二'],
    difficulties: ['规则生成的补充句子'],
    sourceRefs: [{ page: 1, excerpt: '原文依据内容', chunkId: 'chunk-1' }],
    status: 'active',
    ...overrides,
  }
}

// 断言用的常量：产品文案与 fixture 数据各一处来源，断言里不再重复写死。
const sentinelKeyPoint = '暂无核心要点'
/** 单元标题行里的同级元素：行文章的 keypoint 计数由页面状态派生。 */
function countsLine(): Element | null {
  return globalThis.document.querySelector('[data-unit-counts-status]')
}
function unitRow(): Element | null {
  return globalThis.document.querySelector('article[data-unit-id]')
}
function detailPanel(): Element | null {
  return globalThis.document.querySelector('[data-unit-detail-status="ready"]')
}

const detailPreviewNote = '仅供预览，不是完整正文或你的能力状态'
const titleOnly = '只用于标题的内容'
const summaryOnly = '只用于摘要的内容'
const heuristicSentence = '仅来自 difficulties 的启发式句子'
const heuristicShown = '仅显示在补充提示中的启发式句子'
const trimmedKeyPoint = '保留 的短要点'
const traceableFallback = '来自原文且可追溯的摘要回退内容'
const heuristicNotSummary = '启发式困难候选句子足够长但不是正式摘要'
const secondKeyPoint = '第二个持久化要点'

/** 头部「待复习点」度量块：`data-weakness-pending-count` 由页面已有状态派生。 */
function pendingMetric(): HTMLElement {
  const metric = globalThis.document.querySelector<HTMLElement>('[data-weakness-pending-count]')
  expect(metric).not.toBeNull()
  return metric as HTMLElement
}

function NavigationTarget() {
  const location = useLocation()
  return <p data-testid="navigation-target">{JSON.stringify(location)}</p>
}

const EMPTY_OUTLINE: TeachingOutlineResponse = {
  documentId: documentFixture.id,
  organizedRanges: [],
  unorganizedRanges: [],
  organizedChunkCount: 0,
  totalChunkCount: 0,
  sections: [],
}

function renderLearningMap(unit: LearningUnitResponse, weaknessUnavailable = false, status = 'ready') {
  vi.mocked(api.getDocumentById).mockResolvedValue({ ...documentFixture, status })
  vi.mocked(api.getTeachingOutline).mockResolvedValue(EMPTY_OUTLINE)
  vi.mocked(api.getLearningUnits).mockResolvedValue({
    documentId: documentFixture.id,
    units: [unit],
    total: 1,
  })

  if (weaknessUnavailable) {
    vi.mocked(api.getWeaknessItems).mockRejectedValue(new Error('weakness data unavailable'))
  } else {
    vi.mocked(api.getWeaknessItems).mockResolvedValue({
      documentId: documentFixture.id,
      items: [],
      total: 0,
    })
  }

  return render(
    <MemoryRouter initialEntries={['/analysis/doc-1']}>
      <Routes>
        <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        <Route path="/read/:documentId/:unitId" element={<NavigationTarget />} />
        <Route path="/recall/:documentId/:unitId" element={<NavigationTarget />} />
        <Route path="/study/:documentId" element={<NavigationTarget />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
})

describe('Learning Map content truthfulness', () => {
  it('keeps detail-panel inner sections flat instead of stacking bordered cards', async () => {
    renderLearningMap(learningUnit())
    await waitFor(() => expect(detailPanel()).not.toBeNull())

    const sections = detailPanel()!.querySelectorAll('[data-detail-section]')
    expect(sections).toHaveLength(2)
    for (const section of sections) {
      expect(section.className).not.toMatch(/(^|\s)border(\s|$)/)
    }
  })

  it('explains that reprocess rebuilds current content while retaining learning history', async () => {
    const user = userEvent.setup()
    vi.mocked(api.reprocessDocument).mockResolvedValue({
      documentId: documentFixture.id,
      chunksCount: 2,
      learningUnitsCount: 1,
      learningUnitTitles: ['新主题'],
      deletedCounts: { pages: 1, chunks: 1 },
      retainedCounts: { questions: 1, answerAttempts: 2 },
      contentRevisionId: 'revision-2',
      warning: null,
    })
    window.localStorage.setItem(
      'zhifan.current-learning-unit',
      JSON.stringify({ documentId: documentFixture.id, unitId: 'lu-old' }),
    )
    renderLearningMap(learningUnit())

    await user.click(await screen.findByRole('button', { name: '重新解析资料' }))

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(dialog).toHaveTextContent(
      '重新解析会按当前规则重建正文并刷新章节定位，已有的学习记录与笔记会保留。',
    )
    expect(within(dialog).getByRole('button', { name: '取消' })).toHaveFocus()
    expect(api.reprocessDocument).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: '继续重新解析' }))

    expect(api.reprocessDocument).toHaveBeenCalledWith(documentFixture.id)
    const receipt = await screen.findByRole('status')
    expect(receipt).toHaveTextContent(/当前内容已重新解析并重建/)
    expect(receipt).toHaveTextContent(/历史作答和复习记录已保留/)
    expect(window.localStorage.getItem('zhifan.current-learning-unit')).toBeNull()
  })

  it('uses a single primary study action hierarchy in rows and responsive detail, with wrapping actions', async () => {
    renderLearningMap(learningUnit())
    const groups = await screen.findAllByRole('navigation', { name: '单元学习方式' })
    expect(groups).toHaveLength(2)
    for (const actions of groups) {
      const startStudy = within(actions).getByRole('button', { name: '开始学习' })
      const reading = within(actions).getByRole('link', { name: '阅读完整正文' })
      const startReview = within(actions).getByRole('button', { name: '为这个单元开始复习' })
      const recall = within(actions).getByRole('link', { name: '直接主动回忆' })
      const ai = within(actions).getByRole('link', { name: 'AI 学习任务（可选）' })
      expect(within(actions).queryByRole('button', { name: '旧版训练' })).toBeNull()
      expect(startStudy).toBeEnabled()
      expect(startStudy).toHaveClass(buttonVariants({ variant: 'default' }))
      expect(startStudy).toHaveClass('bg-[var(--primary)]')
      expect(reading).toHaveAttribute('href', '/read/doc-1/lu-1')
      expect(reading).toHaveClass(buttonVariants({ variant: 'secondary' }))
      expect(startReview).toBeEnabled()
      expect(startReview).toHaveClass(buttonVariants({ variant: 'secondary' }))
      expect(recall).toHaveAttribute('href', '/recall/doc-1/lu-1')
      expect(ai).toHaveAttribute('href', '/recall/doc-1/lu-1?mode=ai')
      expect(ai).toHaveClass('hover:underline')
      for (const secondary of [reading, startReview, recall, ai]) {
        expect(secondary).not.toHaveClass('bg-[var(--primary)]')
      }
      expect(ai.className).not.toMatch(/(^|\s)(\S+:)?bg-\S+/)
      const more = actions.querySelector('details')
      expect(more).not.toBeNull()
      expect(Array.from(actions.children)).toEqual([
        startStudy.parentElement,
        reading,
        more,
      ])
      expect(more).toContainElement(startReview)
      expect(more).toContainElement(recall)
      expect(more).toContainElement(ai)
      expect(actions).toHaveClass('flex-wrap')
    }
    const rowActions = groups.find((nav) => nav.closest('article'))!
    expect(rowActions.closest('aside')).toBeNull()
    for (let node: HTMLElement | null = rowActions; node; node = node.parentElement) {
      expect(node.className).not.toMatch(/(^|\s)(hidden|\S+:hidden)(\s|$)/)
    }
    const panel = groups.find((nav) => nav.closest('aside'))!.closest('aside')!
    expect(panel).toHaveAccessibleName('所选学习单元详情')
    expect(panel).not.toHaveClass('hidden')
    expect(panel.className).not.toMatch(/(^|\s)\S*:hidden(\s|$)/)
    expect(globalThis.document.querySelector('[data-unit-detail-status="ready"]')).toHaveTextContent(
      detailPreviewNote,
    )
    expect(globalThis.document.querySelector('a[href="/history/doc-1"]')).toHaveAttribute(
      'href',
      '/history/doc-1',
    )
  })

  describe.each(['row', 'detail'])('%s learning actions', (surface) => {
    it.each([
      ['阅读完整正文', '/read/doc-1/lu-1', ''],
      ['直接主动回忆', '/recall/doc-1/lu-1', ''],
      ['AI 学习任务（可选）', '/recall/doc-1/lu-1', '?mode=ai'],
    ])('navigates %s directly with the correct unit identity', async (name, pathname, search) => {
      const user = userEvent.setup()
      renderLearningMap(learningUnit())
      const groups = await screen.findAllByRole('navigation', { name: '单元学习方式' })
      const actions = groups.find((nav) => nav.closest(surface === 'row' ? 'article' : 'aside'))!
      await user.click(within(actions).getByRole('link', { name }))
      const location = JSON.parse((await screen.findByTestId('navigation-target')).textContent!)
      expect(location.pathname).toBe(pathname)
      expect(location.search).toBe(search)
      expect(api.generateLearningUnits).not.toHaveBeenCalled()
    })
  })

  it.each(['processing', 'failed', 'unexpected'])('shows actual document status %s rather than parsed success', async (status) => {
    renderLearningMap(learningUnit(), false, status)
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-document-status]')).toHaveAttribute(
        'data-document-status',
        status,
      ),
    )
    expect(globalThis.document.querySelector('[data-document-status]')).toHaveAttribute(
      'data-document-status',
      status,
    )
    expect(globalThis.document.querySelector('[data-document-status="ready"]')).toBeNull()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(globalThis.document.querySelector('a[href="/read/doc-1/lu-1"]')).toBeNull()
    expect(globalThis.document.querySelector('a[href="/history/doc-1"]')).toHaveAttribute(
      'href',
      '/history/doc-1',
    )
  })

  it('keeps unavailable weakness data unknown instead of showing zero or an empty state', async () => {
    renderLearningMap(learningUnit(), true)

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-mistakes-status="error"]')).not.toBeNull(),
    )
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', 'unknown')
    expect(pendingMetric()).toHaveAttribute('data-weakness-status', 'error')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', 'unknown')
    expect(globalThis.document.querySelector('[data-mistakes-status="empty"]')).toBeNull()
  })

  it('shows explicit empty states for successful empty persisted content', async () => {
    renderLearningMap(learningUnit({
      title: '只用于标题的内容',
      summary: '只用于摘要的内容',
      keyPoints: [],
      difficulties: [],
    }))

    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-unit-counts-status]')).toHaveAttribute(
        'data-unit-counts-status',
        'ready',
      ),
    )
    expect(globalThis.document.querySelector('[data-unit-counts-status]')).toHaveAttribute('data-unit-count', '1')
    expect(globalThis.document.querySelector('[data-unit-counts-status]')).toHaveAttribute('data-keypoint-count', '0')
    expect(globalThis.document.querySelector('[data-supplement-status]')).toHaveAttribute('data-supplement-status', 'empty')
    expect(globalThis.document.querySelector('[data-mistakes-status]')).toHaveAttribute('data-mistakes-status', 'empty')
    expect(pendingMetric()).toHaveAttribute('data-weakness-pending-count', '0')

    const detailKeyPoints = globalThis.document.querySelector(
      '[data-unit-detail-status="ready"] [data-keypoint-status]',
    )
    expect(detailKeyPoints).toHaveAttribute('data-keypoint-status', 'empty')
    expect(detailKeyPoints).not.toHaveTextContent(titleOnly)
    expect(detailKeyPoints).not.toHaveTextContent(summaryOnly)
  })

  it('treats the persisted empty key-point sentinel as no key-point data', async () => {
    const sourceFallback = '哨兵场景使用可追溯原文内容'

    renderLearningMap(learningUnit({
      title: '学习单元 1 · ',
      summary: '',
      keyPoints: ['暂无核心要点'],
      difficulties: ['仅来自 difficulties 的启发式句子'],
      sourceRefs: [{ page: 1, excerpt: sourceFallback, chunkId: 'chunk-1' }],
    }))

    await waitFor(() => expect(countsLine()).toHaveAttribute('data-keypoint-count', '0'))
    expect(countsLine()).toHaveAttribute('data-keypoint-count', '0')
    expect(globalThis.document.querySelector(`[title="${sentinelKeyPoint}"]`)).toBeNull()

    await waitFor(() => expect(unitRow()).toHaveAttribute('data-keypoint-status', 'empty'))
    expect(unitRow()).toHaveAttribute('data-keypoint-count', '0')
    expect(unitRow()).toHaveTextContent(sourceFallback)
    expect(unitRow()).not.toHaveTextContent(sentinelKeyPoint)

    const detailKeyPoints = detailPanel()!.querySelector('[data-keypoint-status]')
    expect(detailKeyPoints).toHaveAttribute('data-keypoint-status', 'empty')
    expect(detailKeyPoints).toHaveTextContent(sentinelKeyPoint)
    expect(detailKeyPoints).not.toHaveTextContent(heuristicSentence)

    expect(detailPanel()!.querySelector('[data-supplement-status]')).toHaveAttribute(
      'data-supplement-status',
      'present',
    )
    expect(detailPanel()!.querySelector('[data-supplement-status]')).toHaveTextContent(heuristicSentence)
    // 反向断言：不得出现「核心概念 / 重难点摘要 / 暂无重难点记录」这些旧口径。
    expect(
      screen.queryByText(/核心概念|重难点摘要|暂无重难点记录|个核心概念|个概念$/),
    ).not.toBeInTheDocument()
  })

  it('renders persisted key points and heuristic difficulties under truthful labels', async () => {
    const longKeyPoint = '这是一个超过展示长度的持久化要点文本'

    renderLearningMap(learningUnit({
      title: '真实主题',
      summary: '真实摘要',
      keyPoints: ['  保留   的短要点  ', '第二个持久化要点', longKeyPoint],
      difficulties: ['仅显示在补充提示中的启发式句子'],
    }))

    await waitFor(() => expect(countsLine()).toHaveAttribute('data-keypoint-count', '3'))
    expect(countsLine()).toHaveAttribute('data-keypoint-count', '3')
    expect(unitRow()).toHaveAttribute('data-keypoint-count', '3')
    expect(unitRow()).toHaveTextContent(trimmedKeyPoint)
    expect(unitRow()).toHaveTextContent(secondKeyPoint)
    expect(globalThis.document.querySelector(`[title="${longKeyPoint}"]`)).not.toBeNull()
    expect(detailPanel()!.querySelector('[data-keypoint-status]')).toHaveTextContent(longKeyPoint)

    const detailKeyPoints = detailPanel()!.querySelector('[data-keypoint-status]')
    expect(detailKeyPoints).not.toHaveTextContent(heuristicShown)

    expect(detailPanel()!.querySelector('[data-supplement-status]')).toHaveAttribute(
      'data-supplement-status',
      'present',
    )
    expect(detailPanel()!.querySelector('[data-supplement-status]')).toHaveTextContent(heuristicShown)

    // 反向断言：不得出现旧口径「核心概念 / 个核心概念 / 个概念 / 重难点摘要」。
    expect(
      screen.queryByText(/核心概念|个核心概念|个概念$|重难点摘要/),
    ).not.toBeInTheDocument()
  })

  it('does not promote a heuristic difficulty to the learning-unit summary', async () => {
    renderLearningMap(learningUnit({
      title: '数据结构基础',
      summary: '',
      keyPoints: [],
      difficulties: ['启发式困难候选句子足够长但不是正式摘要'],
      sourceRefs: [{
        page: 1,
        excerpt: '来自原文且可追溯的摘要回退内容',
        chunkId: 'chunk-1',
      }],
    }))

    await waitFor(() => expect(unitRow()).not.toBeNull())
    expect(unitRow()).toHaveTextContent(traceableFallback)
    expect(unitRow()).not.toHaveTextContent(heuristicNotSummary)
  })

  it('does not turn pending unit counts into zero or display actionable stale details', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockReturnValue(new Promise(() => {}))
    await waitFor(() => expect(statusTexts()).toContainEqual(expect.stringContaining('正在加载学习单元')))
    await waitFor(() =>
      expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'pending'),
    )
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'pending')
    expect(countsLine()).not.toHaveAttribute('data-unit-counts-status', 'ready')
    expect(globalThis.document.querySelector('[data-unit-actions-status]')).toBeNull()
  })

  it('does not generate when unit loading fails and recovers on explicit retry', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockRejectedValueOnce(new Error('单元网络失败')).mockResolvedValueOnce({ documentId: 'doc-1', units: [learningUnit()], total: 1 })
    expect(await screen.findByRole('alert')).toHaveTextContent('单元网络失败')
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(globalThis.document.querySelector('[data-unit-actions-status]')).toBeNull()
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'pending')
    await userEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() =>
      expect(globalThis.document.querySelectorAll('[data-unit-actions-status]')).toHaveLength(2),
    )
  })

  it('distinguishes creating rules from loading and acknowledges a confirmed empty result', async () => {
    let finish!: (value: { documentId: string; units: LearningUnitResponse[]; generated: number }) => void
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.generateLearningUnits).mockReturnValue(new Promise((done) => { finish = done }))
    await waitFor(() =>
      expect(statusTexts()).toContainEqual(expect.stringContaining('正在创建并保存规则学习单元')),
    )
    expect(globalThis.document.querySelector('[data-unit-list-status="empty"]')).toBeNull()
    expect(countsLine()).not.toHaveAttribute('data-unit-counts-status', 'ready')
    await act(async () => { finish({ documentId: 'doc-1', units: [], generated: 0 }) })
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-unit-list-status="empty"]')).not.toBeNull(),
    )
    expect(countsLine()).toHaveAttribute('data-unit-count', '0')
    expect(countsLine()).toHaveAttribute('data-keypoint-count', '0')
    expect(api.generateLearningUnits).toHaveBeenCalledExactlyOnceWith('doc-1')
  })

  it('keeps generation failure distinct from empty success', async () => {
    renderLearningMap(learningUnit())
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.generateLearningUnits).mockRejectedValue(new Error('无法创建单元'))
    expect(await screen.findByRole('alert')).toHaveTextContent('无法创建单元')
    expect(screen.queryByText('暂无学习单元')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: '单元学习方式' })).not.toBeInTheDocument()
  })

  it('retains unit identity when a reprocess request fails and does not report history saved anew', async () => {
    const user = userEvent.setup()
    vi.mocked(api.reprocessDocument).mockRejectedValue(new Error('重建失败'))
    localStorage.setItem('zhifan.current-learning-unit', JSON.stringify({ documentId: 'doc-1', unitId: 'lu-1' }))
    renderLearningMap(learningUnit())
    await screen.findAllByRole('navigation', { name: '单元学习方式' })
    const trigger = screen.getByRole('button', { name: '重新解析资料' })
    await user.click(trigger)
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: '继续重新解析' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('重建失败')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(screen.queryByText(/当前内容已重新解析并重建/)).not.toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('zhifan.current-learning-unit')!).unitId).toBe('lu-1')
    expect(screen.getAllByRole('link', { name: '阅读完整正文' })[0]).toHaveAttribute('href', '/read/doc-1/lu-1')
  })

  it('requires confirmation before rebuilding a revision and returns focus on cancel, Esc, or backdrop click', async () => {
    const user = userEvent.setup()
    renderLearningMap(learningUnit())
    await screen.findAllByRole('navigation', { name: '单元学习方式' })
    const trigger = screen.getByRole('button', { name: '重新解析资料' })

    await user.click(trigger)
    const dialog1 = await screen.findByRole('dialog')
    await user.click(within(dialog1).getByRole('button', { name: '取消' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(api.reprocessDocument).not.toHaveBeenCalled()

    await user.click(trigger)
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(api.reprocessDocument).not.toHaveBeenCalled()

    await user.click(trigger)
    const dialog3 = await screen.findByRole('dialog')
    const backdrop = dialog3.parentElement!
    await user.click(backdrop)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    expect(api.reprocessDocument).not.toHaveBeenCalled()
  })

  it('keeps ungenerated unit statistics unknown instead of showing a computed zero, and keeps a confirmed zero real', async () => {
    vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
    resetUnitsPolicyCache()
    vi.mocked(api.getDocumentById).mockResolvedValue(documentFixture)
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.getTeachingOutline).mockResolvedValue(EMPTY_OUTLINE)
    vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-1', items: [], total: 0 })
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 0,
      units: [],
    })
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/analysis/doc-1']}>
        <Routes>
          <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByText('已导入，可以阅读')
    expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'not-generated')
    expect(countsLine()).not.toHaveAttribute('data-unit-count')
    expect(globalThis.document.querySelector('[data-unit-counts-status]')).not.toHaveTextContent(
      /0 个学习单元/,
    )

    await user.click(screen.getByRole('button', { name: '组织教学' }))
    await waitFor(() => expect(countsLine()).toHaveAttribute('data-unit-counts-status', 'ready'))
    expect(countsLine()).toHaveAttribute('data-unit-count', '0')
    expect(countsLine()).toHaveAttribute('data-keypoint-count', '0')
    expect(globalThis.document.querySelector('[data-unit-list-status="empty"]')).not.toBeNull()
  })

  it('reports an empty body distinctly instead of offering reading entries', async () => {
    vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
    resetUnitsPolicyCache()
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...documentFixture, chunkCount: 0 })
    vi.mocked(api.getTeachingOutline).mockResolvedValue(EMPTY_OUTLINE)
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-1', items: [], total: 0 })
    render(
      <MemoryRouter initialEntries={['/analysis/doc-1']}>
        <Routes>
          <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { name: '这份资料没有可读正文' }),
    ).toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-unit-list-status="empty-body"]')).not.toBeNull()
    expect(screen.queryByText('已导入，可以阅读')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '直接阅读原文' })).not.toBeInTheDocument()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
  })

  it('marks a parse failure with its own feedback and never loads or creates units', async () => {
    vi.mocked(api.getUnitsPolicy).mockResolvedValue({ onDemand: true })
    resetUnitsPolicyCache()
    vi.mocked(api.getDocumentById).mockResolvedValue({ ...documentFixture, status: 'failed' })
    vi.mocked(api.getTeachingOutline).mockResolvedValue(EMPTY_OUTLINE)
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 })
    vi.mocked(api.getWeaknessItems).mockResolvedValue({ documentId: 'doc-1', items: [], total: 0 })
    render(
      <MemoryRouter initialEntries={['/analysis/doc-1']}>
        <Routes>
          <Route path="/analysis/:documentId" element={<AnalysisPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { name: '资料解析失败，暂时无法阅读或学习' }),
    ).toBeInTheDocument()
    expect(
      globalThis.document.querySelector('[data-document-feedback="parse-failed"]'),
    ).not.toBeNull()
    expect(screen.queryByRole('link', { name: '直接阅读原文' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '组织教学' })).not.toBeInTheDocument()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(api.getTeachingOutline).not.toHaveBeenCalled()
  })

  it('offers document fetch retry without loading or creating units on failure', async () => {
    vi.mocked(api.getDocumentById).mockRejectedValueOnce(new Error('资料网络失败'))
    renderLearningMap(learningUnit())
    expect(await screen.findByText('资料网络失败')).toBeInTheDocument()
    expect(api.getLearningUnits).not.toHaveBeenCalled()
    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: '重试资料加载' }))
    await waitFor(() => expect(screen.getAllByRole('link', { name: '阅读完整正文' })).toHaveLength(2))
  })
})
