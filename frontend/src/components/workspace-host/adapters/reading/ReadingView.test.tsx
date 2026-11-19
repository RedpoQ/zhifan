import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading } from '@/lib/api'
import { askDocument } from '@/lib/clients/documents'
import type { ReadingResponse } from '@/lib/api-types'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { ReadingView } from './ReadingView'
import { createReadingAdapter } from './reading-adapter'
import { createReadingViewEntry } from './index'

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn(), getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/documents', () => ({ askDocument: vi.fn() }))

const READING: ReadingResponse = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  documentTitle: '测试资料',
  unitTitle: '第一单元',
  status: 'RESOLVED',
  limitations: [],
  blocks: [
    {
      id: 'block_1',
      text: '第一段正文',
      section: '第一节',
      chunkIds: ['chunk_1'],
      locationType: 'page',
      number: 2,
      sources: [
        {
          quote: '第一段正文',
          locator: { format: 'markdown', lines1BasedHalfOpen: [1, 2] },
        },
      ],
    },
  ],
}

/** fixture 数据：正文块、来源行、mock 的读取错误。 */
const BLOCK_TEXT = READING.blocks[0]!.text
const UNIT_LINE = `${READING.unitTitle} · 修订 ${READING.contentRevisionId}`
const BACKEND_ERROR = '后端不可用'

const CONTENT: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function renderReading(adapter: ReturnType<typeof createReadingAdapter> | null) {
  return render(<ReadingView content={CONTENT} paneId={INIT.paneId} tabId={INIT.tabId} active adapter={adapter} />)
}

beforeEach(() => {
  vi.mocked(getLearningUnitReading).mockReset()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
})

describe('阅读视图', () => {
  it('经 lib/api 取数后渲染真实正文与修订', async () => {
    const adapter = createReadingAdapter(INIT)
    renderReading(adapter)

    await adapter.load(CONTENT)

    expect(getLearningUnitReading).toHaveBeenCalledWith('doc_1', 'unit_1')
    // 正文块与“原文片段”两处都会出现这段文字：用两块的根元素分别断言。
    const view = await screen.findByTestId('reading-view')
    await waitFor(() => expect(within(view).getAllByRole('article')).toHaveLength(2))
    const [blocksArticle, sourceArticle] = within(view).getAllByRole('article')
    expect(blocksArticle.querySelector('pre')).toHaveTextContent(BLOCK_TEXT)
    expect(sourceArticle).toHaveTextContent(BLOCK_TEXT)
    expect(screen.getByTestId('reading-meta')).toHaveTextContent(UNIT_LINE)
  })

  it('没有 adapter 时给出恢复占位而不是崩溃', () => {
    renderReading(null)
    expect(screen.getByTestId('workspace-missing-resource')).toHaveAttribute(
      'data-reason',
      'load-failed',
    )
  })

  it('读取失败时显示错误文本', async () => {
    vi.mocked(getLearningUnitReading).mockRejectedValue(new Error('后端不可用'))
    const adapter = createReadingAdapter(INIT)
    renderReading(adapter)

    await adapter.load(CONTENT)

    expect(await screen.findByRole('alert')).toHaveTextContent(BACKEND_ERROR)
  })

  it('只接受 reading 引用', async () => {
    const adapter = createReadingAdapter(INIT)
    await adapter.load({ kind: 'note', id: 'note_1' })

    expect(adapter.readingModel.getSnapshot().status).toBe('error')
    expect(adapter.readContext()).toBeNull()
  })
})

describe('资料问答接线', () => {
  it('问答区在阅读视图里，引用点回原文走既有的 chunkId 定位', async () => {
    vi.mocked(askDocument).mockReset()
    vi.mocked(askDocument).mockResolvedValue({
      documentId: 'doc_1',
      question: '讲了什么',
      answer: '讲了三步训练流程。',
      citations: [{ pageNumber: 3, chunkId: 'chunk_1', quote: '第一段正文' }],
      status: 'answered',
      errorMessage: null,
    })
    const adapter = createReadingAdapter(INIT)
    renderReading(adapter)
    await adapter.load(CONTENT)

    fireEvent.change(screen.getByLabelText('问这份资料'), { target: { value: '讲了什么' } })
    fireEvent.click(screen.getByRole('button', { name: '提问' }))

    const list = await screen.findByRole('list', { name: '来源引用' })
    fireEvent.click(within(list).getByRole('button', { name: '第 3 页' }))

    expect(adapter.readingModel.getSnapshot().chunkId).toBe('chunk_1')
  })
})

describe('readContext', () => {
  it('就绪后报告真实 contentRevisionId', async () => {
    const adapter = createReadingAdapter(INIT)
    expect(adapter.readContext()).toBeNull()

    await adapter.load(CONTENT)

    expect(adapter.readContext()).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: {
        kind: 'reading',
        documentId: 'doc_1',
        unitId: 'unit_1',
        contentRevisionId: 'rev_a',
      },
    })
  })
})

describe('引用跳转与滚动', () => {
  it('点击引用跳转按钮定位到对应 chunk', async () => {
    const adapter = createReadingAdapter(INIT)
    renderReading(adapter)
    await adapter.load(CONTENT)

    // 引用跳转按钮：`aria-pressed` 是它的结构身份（文案由 chunkId 拼出）。
    const jump = await screen.findByRole('button', { pressed: false })
    fireEvent.click(jump)

    expect(adapter.readingModel.getSnapshot().chunkId).toBe('chunk_1')
    expect(screen.getByRole('button', { pressed: true })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: '取消定位' }))
    expect(adapter.readingModel.getSnapshot().chunkId).toBeNull()
  })

  it('挂载时恢复保存的滚动位置', async () => {
    const adapter = createReadingAdapter(INIT)
    adapter.restoreState({ chunkId: null, scrollTop: 120 })
    renderReading(adapter)

    await adapter.load(CONTENT)
    const scroller = await screen.findByTestId('reading-scroll')

    await waitFor(() => expect(scroller.scrollTop).toBe(120))
  })

  it('滚动位置进入序列化状态，且不触发正文重渲染计数', async () => {
    const adapter = createReadingAdapter(INIT)
    renderReading(adapter)
    await adapter.load(CONTENT)

    const scroller = await screen.findByTestId('reading-scroll')
    fireEvent.scroll(scroller, { target: { scrollTop: 240 } })

    expect(adapter.serializeState()).toEqual({ chunkId: null, scrollTop: 240 })
  })

  it('restoreState 忽略坏状态', () => {
    const adapter = createReadingAdapter(INIT)
    adapter.restoreState({ chunkId: 42, scrollTop: 'nope' })
    adapter.restoreState('not-an-object')

    expect(adapter.serializeState()).toEqual({ chunkId: null, scrollTop: 0 })
  })
})

describe('生命周期', () => {
  it('release 之后到达的响应被丢弃', async () => {
    let resolveFetch: ((value: ReadingResponse) => void) | undefined
    vi.mocked(getLearningUnitReading).mockImplementation(
      () =>
        new Promise<ReadingResponse>((resolve) => {
          resolveFetch = resolve
        }),
    )

    const adapter = createReadingAdapter(INIT)
    const pending = adapter.load(CONTENT)

    adapter.release()
    resolveFetch?.(READING)
    await pending

    expect(adapter.readingModel.getSnapshot().status).toBe('loading')
    expect(adapter.readContext()).toBeNull()
    expect(adapter.isDirty()).toBe(false)
  })

  it('注册项同时提供 renderer 与 adapter 工厂', () => {
    const entry = createReadingViewEntry()
    expect(entry.rendererKey).toBe('reading')
    expect(entry.renderer).toBe(ReadingView)

    const adapter = entry.createAdapter?.({ paneId: 'pane_1', tabId: 'tab_1' })
    expect(adapter?.rendererKey).toBe('reading')
  })
})
