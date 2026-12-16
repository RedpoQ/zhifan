import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { agentSession } from '@/lib/agent/session-store'
import { ReadingView } from './ReadingView'
import { createReadingAdapter } from './reading-adapter'

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn(), getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/documents', () => ({ askDocument: vi.fn() }))
vi.mock('@/lib/agent/session-store', () => ({
  agentSession: { askSelection: vi.fn() },
}))

const askSelection = vi.mocked(agentSession.askSelection)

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

function selectQuote(root: ParentNode) {
  const pre = root.querySelector('[data-testid="reading-source-text"]')
  const textNode = pre?.firstChild
  if (!(pre instanceof HTMLElement) || !textNode) throw new Error('reading body not rendered')
  const start = BLOCK_TEXT.indexOf(QUOTE)
  const range = document.createRange()
  range.setStart(textNode, start)
  range.setEnd(textNode, start + QUOTE.length)
  const selection = window.getSelection()
  if (!selection) throw new Error('missing selection')
  selection.removeAllRanges()
  selection.addRange(range)
  fireEvent.mouseUp(document)
}

async function renderReading() {
  const adapter = createReadingAdapter(INIT)
  render(
    <ReadingView
      content={CONTENT}
      paneId={INIT.paneId}
      tabId={INIT.tabId}
      active
      adapter={adapter}
    />,
  )
  await adapter.load(CONTENT)
  await screen.findByTestId('reading-view')
  return adapter
}

beforeEach(() => {
  vi.clearAllMocks()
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
