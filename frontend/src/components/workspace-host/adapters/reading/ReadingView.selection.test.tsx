import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { agentSession } from '@/lib/agent/session-store'
import { ReadingView } from './ReadingView'
import { createReadingAdapter, type ReadingAdapter } from './reading-adapter'

const agentState = vi.hoisted(() => ({
  selection: { goalId: null, documentId: null, learningUnitId: null } as {
    goalId: string | null
    documentId: string | null
    learningUnitId: string | null
    studyThreadId?: string | null
    scope?: 'global'
  },
}))

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn(), getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/documents', () => ({ askDocument: vi.fn() }))
vi.mock('@/lib/agent/use-agent-session', () => ({
  useAgentSession: () => ({ context: { selection: agentState.selection } }),
}))
vi.mock('@/lib/agent/session-store', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/agent/session-store')>()
  return {
    ...actual,
    agentSession: { askSelection: vi.fn(), invalidateSelectionPreview: vi.fn() },
  }
})

const askSelection = vi.mocked(agentSession.askSelection)
const invalidateSelectionPreview = vi.mocked(agentSession.invalidateSelectionPreview)

type AskResult = { ok: true } | { ok: false; message: string }

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((onResolve) => {
    resolve = onResolve
  })
  return { promise, resolve }
}

const QUOTE = '相关性不等于因果性'
const BLOCK_TEXT = `${QUOTE}，这是本段要记住的判断。`

const READING: ReadingResponse = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  documentTitle: '推理讲义',
  unitTitle: '第三节 相关性',
  status: 'RESOLVED',
  limitations: [],
  blocks: [
    {
      id: 'block-2',
      text: BLOCK_TEXT,
      section: '第一节 相关性',
      chunkIds: ['chunk-1'],
      locationType: 'page',
      number: 3,
      sources: [],
    },
  ],
}

const CONTENT: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function selectQuote(root: ParentNode, sourceText = BLOCK_TEXT, quote = QUOTE) {
  const pre = root.querySelector('[data-testid="reading-source-text"]')
  const textNode = pre?.firstChild
  if (!(pre instanceof HTMLElement) || !textNode) throw new Error('reading body not rendered')
  const start = sourceText.indexOf(quote)
  const range = document.createRange()
  range.setStart(textNode, start)
  range.setEnd(textNode, start + quote.length)
  const selection = window.getSelection()
  if (!selection) throw new Error('missing selection')
  selection.removeAllRanges()
  selection.addRange(range)
  fireEvent.mouseUp(document)
}

function readingElement(adapter: ReadingAdapter) {
  return (
    <ReadingView
      content={CONTENT}
      paneId={INIT.paneId}
      tabId={INIT.tabId}
      active
      adapter={adapter}
    />
  )
}

async function renderReading() {
  const adapter = createReadingAdapter(INIT)
  render(readingElement(adapter))
  await adapter.load(CONTENT)
  await screen.findByTestId('reading-view')
  return adapter
}

async function renderReadingWithRerender() {
  const adapter = createReadingAdapter(INIT)
  const view = render(readingElement(adapter))
  await adapter.load(CONTENT)
  await screen.findByTestId('reading-view')
  return { adapter, rerender: () => view.rerender(readingElement(adapter)) }
}

beforeEach(() => {
  vi.clearAllMocks()
  agentState.selection = { goalId: null, documentId: null, learningUnitId: null }
  window.getSelection()?.removeAllRanges()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getLearningUnits).mockResolvedValue({
    documentId: 'doc_1',
    units: [],
    total: 0,
  })
  askSelection.mockResolvedValue({ ok: true })
})

describe('阅读选段预览与确认发送（#831）', () => {
  it('选一段后只显示预览，不发送任何请求', async () => {
    await renderReading()
    selectQuote(document)

    const preview = await screen.findByTestId('reading-selection-preview')
    expect(preview).toHaveTextContent('选区预览（确认后才会发送）')
    expect(screen.getByTestId('reading-selection-quote')).toHaveTextContent(QUOTE)
    expect(screen.getByTestId('reading-selection-origin')).toHaveTextContent(
      '资料「推理讲义」 · 单元「第三节 相关性」 · 修订 rev_a · 第 3 页 · 段落 block-2 · 字符 0–9',
    )
    expect(askSelection).not.toHaveBeenCalled()
  })

  it('取消预览只清掉选区，不发送', async () => {
    await renderReading()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')

    fireEvent.click(screen.getByRole('button', { name: '取消' }))

    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(askSelection).not.toHaveBeenCalled()
  })

  it('确认后把预览的选段和问法交给教练上下文', async () => {
    await renderReading()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '这里什么意思？' },
    })

    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))

    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))
    expect(askSelection).toHaveBeenCalledWith(
      expect.objectContaining({
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_a',
        blockId: 'block-2',
        charStart: BLOCK_TEXT.indexOf(QUOTE),
        charEnd: BLOCK_TEXT.indexOf(QUOTE) + QUOTE.length,
        quote: QUOTE,
      }),
      '这里什么意思？',
    )
    await waitFor(() => expect(screen.queryByTestId('reading-selection-preview')).toBeNull())
  })

  it('发送被拒时保留预览并说明原因', async () => {
    askSelection.mockResolvedValue({ ok: false, message: '选段与原文不一致，本次请求没有发送。' })
    await renderReading()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')

    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))

    expect(await screen.findByTestId('reading-selection-error')).toHaveTextContent(
      '选段与原文不一致，本次请求没有发送。',
    )
    expect(screen.getByTestId('reading-selection-preview')).toBeInTheDocument()
  })

  it('确认非 BMP 前的选区时把 DOM 码元偏移换算为 Unicode 码点', async () => {
    const text = '😀相关性不等于因果性'
    const nonBmpReading: ReadingResponse = {
      ...READING,
      blocks: [
        {
          ...READING.blocks[0]!,
          text,
        },
      ],
    }
    vi.mocked(getLearningUnitReading).mockResolvedValue(nonBmpReading)
    await renderReading()
    const pre = document.querySelector('[data-testid="reading-source-text"]')
    const textNode = pre?.firstChild
    if (!(pre instanceof HTMLElement) || !textNode) throw new Error('reading body not rendered')
    const start = text.indexOf('相关性')
    const range = document.createRange()
    range.setStart(textNode, start)
    range.setEnd(textNode, start + '相关性'.length)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    fireEvent.mouseUp(document)

    expect(await screen.findByTestId('reading-selection-origin')).toHaveTextContent(
      '字符 1–4',
    )
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))

    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))
    expect(askSelection).toHaveBeenCalledWith(
      expect.objectContaining({
        quote: '相关性',
        charStart: 1,
        charEnd: 4,
      }),
      '这里什么意思？',
    )
  })
})

describe('选区预览过期与切换（#832）', () => {
  const REVISED_TEXT = `修订后的开头。${QUOTE}，这是本段要记住的判断。`

  it('资料修订变化后旧预览失效，问法草稿不丢，重新选新段落再发送', async () => {
    const { adapter } = await renderReadingWithRerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '这个结论怎么理解？' },
    })

    vi.mocked(getLearningUnitReading).mockResolvedValue({
      ...READING,
      contentRevisionId: 'rev_b',
      blocks: [{ ...READING.blocks[0]!, text: REVISED_TEXT }],
    })
    await act(async () => {
      await adapter.load(CONTENT)
    })

    expect(await screen.findByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(invalidateSelectionPreview).toHaveBeenCalled()
    expect(askSelection).not.toHaveBeenCalled()

    selectQuote(document, REVISED_TEXT)
    expect(await screen.findByTestId('reading-selection-preview')).toBeInTheDocument()
    expect(screen.getByTestId('reading-selection-question')).toHaveValue(
      '这个结论怎么理解？',
    )
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))

    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))
    expect(askSelection).toHaveBeenCalledWith(
      expect.objectContaining({
        contentRevisionId: 'rev_b',
        blockId: 'block-2',
        quote: QUOTE,
        charStart: REVISED_TEXT.indexOf(QUOTE),
        charEnd: REVISED_TEXT.indexOf(QUOTE) + QUOTE.length,
      }),
      '这个结论怎么理解？',
    )
  })

  it('切换线程或全局范围后旧预览失效，不调用 askSelection', async () => {
    const { rerender } = await renderReadingWithRerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')

    agentState.selection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      studyThreadId: 'th_2',
    }
    rerender()

    expect(await screen.findByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(invalidateSelectionPreview).toHaveBeenCalledTimes(1)
    expect(askSelection).not.toHaveBeenCalled()

    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    agentState.selection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      scope: 'global',
    }
    rerender()

    expect(await screen.findByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )
    expect(invalidateSelectionPreview).toHaveBeenCalledTimes(2)
    expect(askSelection).not.toHaveBeenCalled()
  })

  it('旧的确认结果迟到时不改写新选区，也不显示旧错误', async () => {
    const oldConfirm = deferred<AskResult>()
    askSelection.mockImplementationOnce(() => oldConfirm.promise)
    const { rerender } = await renderReadingWithRerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))

    agentState.selection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      studyThreadId: 'th_2',
    }
    rerender()
    expect(await screen.findByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )

    agentState.selection = { goalId: null, documentId: null, learningUnitId: null }
    rerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '新的问法' },
    })

    await act(async () => {
      oldConfirm.resolve({ ok: false, message: '旧错误' })
    })
    expect(screen.queryByTestId('reading-selection-error')).toBeNull()
    expect(screen.getByTestId('reading-selection-preview')).toBeInTheDocument()

    askSelection.mockResolvedValueOnce({ ok: true })
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(2))
    expect(askSelection).toHaveBeenLastCalledWith(
      expect.objectContaining({ contentRevisionId: 'rev_a', quote: QUOTE }),
      '新的问法',
    )
    await waitFor(() => expect(screen.queryByTestId('reading-selection-preview')).toBeNull())
  })

  it('切走再切回不复活一次性预览，也不卡在发送中；新选段恢复按钮与 Escape', async () => {
    const oldConfirm = deferred<AskResult>()
    askSelection.mockImplementationOnce(() => oldConfirm.promise)
    const { rerender } = await renderReadingWithRerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '切走再回来还问这个' },
    })
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))
    expect(screen.getByRole('button', { name: '发送中…' })).toBeDisabled()

    agentState.selection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      studyThreadId: 'th_2',
    }
    rerender()
    expect(await screen.findByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()

    agentState.selection = { goalId: null, documentId: null, learningUnitId: null }
    rerender()
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(screen.getByTestId('reading-selection-notice')).toHaveTextContent(
      '旧选区预览已失效',
    )

    await act(async () => {
      oldConfirm.resolve({ ok: false, message: '旧错误' })
    })
    expect(screen.queryByTestId('reading-selection-error')).toBeNull()
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()

    selectQuote(document)
    expect(await screen.findByTestId('reading-selection-preview')).toBeInTheDocument()
    expect(screen.getByTestId('reading-selection-question')).toHaveValue(
      '切走再回来还问这个',
    )
    const confirmButton = screen.getByRole('button', { name: '确认并问教练' })
    expect(confirmButton).toBeEnabled()
    expect(screen.getByRole('button', { name: '取消' })).toBeEnabled()

    fireEvent.keyUp(document, { key: 'Escape' })
    await waitFor(() =>
      expect(screen.queryByTestId('reading-selection-preview')).toBeNull(),
    )
  })

  it('全局范围确认选段时作用域规范化不误失效，仍正常发送', async () => {
    agentState.selection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      scope: 'global',
    }
    const pending = deferred<AskResult>()
    askSelection.mockImplementationOnce(() => pending.promise)
    const { rerender } = await renderReadingWithRerender()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '全局范围里问这一段' },
    })
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(1))

    // Ask stores normalize global+selection by dropping `scope` while in flight.
    agentState.selection = { goalId: null, documentId: null, learningUnitId: null }
    rerender()

    expect(screen.queryByTestId('reading-selection-notice')).toBeNull()
    expect(screen.getByRole('button', { name: '发送中…' })).toBeDisabled()
    expect(invalidateSelectionPreview).not.toHaveBeenCalled()

    await act(async () => {
      pending.resolve({ ok: true })
    })
    await waitFor(() =>
      expect(screen.queryByTestId('reading-selection-preview')).toBeNull(),
    )
  })

  it('取消、失败后重试可继续，未发送的问法草稿不丢', async () => {
    await renderReading()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    fireEvent.change(screen.getByTestId('reading-selection-question'), {
      target: { value: '我的自定义问法' },
    })

    fireEvent.click(screen.getByRole('button', { name: '取消' }))
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(askSelection).not.toHaveBeenCalled()
    expect(invalidateSelectionPreview).toHaveBeenCalled()

    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')
    expect(screen.getByTestId('reading-selection-question')).toHaveValue(
      '我的自定义问法',
    )
    askSelection.mockResolvedValueOnce({
      ok: false,
      message: '选段与原文不一致，本次请求没有发送。',
    })
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    expect(await screen.findByTestId('reading-selection-error')).toHaveTextContent(
      '选段与原文不一致，本次请求没有发送。',
    )
    expect(screen.getByTestId('reading-selection-question')).toHaveValue(
      '我的自定义问法',
    )

    askSelection.mockResolvedValueOnce({ ok: true })
    fireEvent.click(screen.getByRole('button', { name: '确认并问教练' }))
    await waitFor(() => expect(askSelection).toHaveBeenCalledTimes(2))
    expect(askSelection).toHaveBeenLastCalledWith(
      expect.objectContaining({ quote: QUOTE }),
      '我的自定义问法',
    )
    await waitFor(() => expect(screen.queryByTestId('reading-selection-preview')).toBeNull())
  })
})
