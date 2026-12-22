import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ReadingPage } from './ReadingPage'
import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse, ReadingResponse } from '@/lib/api-types'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn(), getLearningUnits: vi.fn() }))

vi.mock('@/lib/study-thread/open-unit-thread', () => ({ findOrCreateUnitThread: vi.fn() }))

const text = `def f():\n    value = '<script>not executed</script>'\n\treturn value\n\n${'long paragraph '.repeat(300)}\nName | Value\nfile.png | 42`
const fixture: ReadingResponse = {
  documentId: 'doc', learningUnitId: 'old-unit', contentRevisionId: 'old-revision',
  documentTitle: 'Reading document', unitTitle: 'Repeated chapter [markdown:10]',
  status: 'RESOLVED', limitations: ['文本型阅读，不还原版面。'],
  blocks: [{ id: 'markdown:10', text, section: 'Repeated chapter [markdown:10]', chunkIds: ['old-chunk'], locationType: 'logical',
    sources: [{ quote: text, locator: { format: 'markdown', lines1BasedHalfOpen: [10, 20] } }] }],
}

function Workbench() {
  const location = useLocation()
  return <p>Workbench unit: {(location.state as { unitId: string }).unitId}</p>
}

function renderReader(chunk = 'old-chunk') {
  return render(<MemoryRouter initialEntries={[`/read/doc/old-unit?chunkId=${chunk}`]}><Routes>
    <Route path="/read/:documentId/:unitId" element={<ReadingPage />} />
    <Route path="/study/:documentId" element={<Workbench />} />
    <Route path="/recall/:documentId/:unitId" element={<p>Recall page</p>} />
    <Route path="/history/:documentId" element={<p>History page</p>} />
    <Route path="/analysis/:documentId" element={<p>Analysis page</p>} />
    <Route path="/threads/:threadId" element={<ThreadProbe />} />
  </Routes></MemoryRouter>)
}

function ThreadProbe() {
  const location = useLocation()
  return <p data-testid="thread">{location.pathname}</p>
}

beforeEach(() => {
  vi.clearAllMocks()
  Element.prototype.scrollIntoView = vi.fn()
})

describe('revision-scoped reader', () => {
  it('shows complete literal body, accurate logical source, chunk target and return link', async () => {
    vi.mocked(getLearningUnitReading).mockResolvedValue(fixture)
    const view = renderReader()
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })
    const pre = view.container.querySelector('pre')!
    expect(pre.textContent).toBe(text)
    expect(pre.className).toContain('whitespace-pre-wrap')
    expect(view.container.querySelector('script')).toBeNull()
    // 出处标签由定位数据算出（行号区间），拿来源面板这个语义区域承载，不逐个文本节点去查。
    expect(screen.getByRole('complementary')).toHaveTextContent('Markdown 行 10–19')
    expect(screen.queryByText('第 0 页')).not.toBeInTheDocument()
    const readingHeader = screen
      .getByRole('navigation', { name: '阅读上下文导航' })
      .closest('header')
    expect(readingHeader).not.toBeNull()
    expect(readingHeader).toHaveTextContent(/old-revision/)
    expect(document.getElementById('chunk-old-chunk')).toHaveClass('scroll-mt-24')
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'start' }))
    expect(getLearningUnitReading).toHaveBeenCalledWith('doc', 'old-unit')
    fireEvent.click(screen.getByRole('link', { name: /旧版训练/ }))
    expect(await screen.findByText('Workbench unit: old-unit')).toBeInTheDocument()
  })

  it('does not show missing sources as verified citations', async () => {
    vi.mocked(getLearningUnitReading).mockResolvedValue({ ...fixture, status: 'UNLOCATABLE', blocks: [], limitations: ['旧修订缺少来源。'] })
    renderReader()
    expect(await screen.findByRole('status')).toHaveTextContent('没有已验证引用')
    expect(screen.queryByText('原文片段')).not.toBeInTheDocument()
  })

  it.each(['page', 'slide'] as const)('labels %s scope honestly rather than logical/verified source', async (locationType) => {
    vi.mocked(getLearningUnitReading).mockResolvedValue({ ...fixture, status: 'PAGE_SCOPE', blocks: [{ ...fixture.blocks[0], locationType, number: 3, sources: [] }] })
    renderReader()
    await screen.findByRole('heading', { name: locationType === 'page' ? 'PDF 页 3' : '幻灯片 3' })
    // 保留原文：这是「不得把页级范围说成精确引用」的诚实性要求本身。
    expect(screen.getByRole('complementary')).toHaveTextContent(/不是精确字符引用/)
  })

  it('reports unrelated chunk targets and request failures', async () => {
    vi.mocked(getLearningUnitReading).mockResolvedValue(fixture)
    renderReader('different-revision-chunk')
    expect(await screen.findByRole('alert')).toHaveTextContent('不属于此单元修订')
  })

  it('shows backend failure with no replacement content and supports retry', async () => {
    vi.mocked(getLearningUnitReading).mockRejectedValueOnce(new Error('读取正文失败')).mockResolvedValueOnce(fixture)
    const view = renderReader()
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('读取正文失败'))
    expect(view.container.querySelector('pre')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重新尝试' }))
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })
    expect(view.container.querySelector('pre')).not.toBeNull()
  })

  it('navigates to no-key direct recall and optional AI tasks', async () => {
    vi.mocked(getLearningUnitReading).mockResolvedValue(fixture)
    renderReader()
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })

    const recallLink = screen.getByRole('link', { name: '先自己复述一遍' })
    expect(recallLink).toHaveAttribute('href', '/recall/doc/old-unit')

    const aiLink = screen.getByRole('link', { name: 'AI 学习任务' })
    expect(aiLink).toHaveAttribute('href', '/recall/doc/old-unit?mode=ai')

    const historyLink = screen.getByRole('link', { name: '资料学习历史' })
    expect(historyLink).toHaveAttribute('href', '/history/doc')

    const mapLink = screen.getByRole('link', { name: '返回学习地图' })
    expect(mapLink).toHaveAttribute('href', '/analysis/doc')
  })

  it('renders loading skeleton state before reading data resolves', async () => {
    let resolvePromise: (value: ReadingResponse) => void = () => {}
    vi.mocked(getLearningUnitReading).mockReturnValue(
      new Promise((resolve) => {
        resolvePromise = resolve
      })
    )

    renderReader()
    const skeleton = screen.getByTestId('reading-skeleton')
    expect(skeleton).toBeInTheDocument()
    expect(skeleton).toHaveTextContent(/正在读取正文/)

    resolvePromise(fixture)
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })
  })
})

describe('learning here inside an organized chapter', () => {
  const ORGANIZED_UNIT: LearningUnitResponse = {
    id: 'old-unit',
    documentId: 'doc',
    title: 'Repeated chapter [markdown:10]',
    summary: '摘要',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [{ page: 1, excerpt: '原文', chunkId: 'old-chunk' }],
    status: 'active',
    sectionKey: 'Repeated chapter [markdown:10]',
  }

  beforeEach(() => {
    vi.mocked(getLearningUnitReading).mockResolvedValue(fixture)
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc', units: [ORGANIZED_UNIT], total: 1 })
    vi.mocked(findOrCreateUnitThread).mockResolvedValue('thread-organized')
  })

  it('opens the existing thread of this unit and lands on it', async () => {
    renderReader()
    await userEvent.click(await screen.findByTestId('learn-here'))

    expect(await screen.findByTestId('thread')).toHaveTextContent('/threads/thread-organized')
    // 已组织资料不再组织一次，直接复用既有先找后建。
    expect(getLearningUnits).toHaveBeenCalledWith('doc')
    expect(vi.mocked(findOrCreateUnitThread).mock.calls[0][0].id).toBe('old-unit')
  })

  it('does not write anything until the action is clicked', async () => {
    renderReader()
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })

    expect(getLearningUnits).not.toHaveBeenCalled()
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})
