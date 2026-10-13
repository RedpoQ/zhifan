import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ReadingPage } from './ReadingPage'
import { getLearningUnitReading } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn() }))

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
  </Routes></MemoryRouter>)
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
    expect(screen.getByText('Markdown 行 10–19')).toBeInTheDocument()
    expect(screen.queryByText('第 0 页')).not.toBeInTheDocument()
    expect(screen.getByText(/old-revision/)).toBeInTheDocument()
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
    await screen.findByText(locationType === 'page' ? 'PDF 页 3' : '幻灯片 3')
    expect(screen.getByText(/不是精确字符引用/)).toBeInTheDocument()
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

    const recallLink = screen.getByRole('link', { name: '开始无 Key 主动回忆' })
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
    expect(screen.getByText('正在读取正文…')).toBeInTheDocument()
    expect(screen.getByTestId('reading-skeleton')).toBeInTheDocument()

    resolvePromise(fixture)
    await screen.findByRole('heading', { name: 'Reading document', level: 1 })
  })
})
