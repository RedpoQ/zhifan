/**
 * 阅读视图的「摘录到笔记」（#1186）。
 *
 * 只在显式点击上写库：选区出现时什么都没有发生；点击后请求只带定位字段，成功后
 * 打开那条笔记并让选区作废；服务端拒绝时保留选区、显示它给的可读原因，不假装已摘录。
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getLearningUnitReading, getLearningUnits } from '@/lib/api'
import type { ReadingResponse } from '@/lib/api-types'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { ReadingView } from './ReadingView'
import { createReadingAdapter, type ReadingAdapter } from './reading-adapter'

const createNoteExcerpt = vi.fn()
const openContent = vi.fn()

vi.mock('@/lib/api', () => ({ getLearningUnitReading: vi.fn(), getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/documents', () => ({ askDocument: vi.fn() }))
vi.mock('@/lib/clients/notes', () => ({
  createIdempotencyKey: () => 'key-1',
  createNoteExcerpt: (...args: unknown[]) => createNoteExcerpt(...args),
}))
vi.mock('@/lib/workspace/open-content', () => ({
  openContent: (...args: unknown[]) => openContent(...args),
}))
vi.mock('@/lib/agent/use-agent-session', () => ({
  useAgentSession: () => ({
    context: { selection: { goalId: null, documentId: null, learningUnitId: null } },
  }),
}))
vi.mock('@/lib/agent/session-store', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/agent/session-store')>()
  return {
    ...actual,
    agentSession: { askSelection: vi.fn(), invalidateSelectionPreview: vi.fn() },
  }
})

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
}

beforeEach(() => {
  vi.clearAllMocks()
  window.getSelection()?.removeAllRanges()
  vi.mocked(getLearningUnitReading).mockResolvedValue(READING)
  vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc_1', units: [], total: 0 })
  createNoteExcerpt.mockResolvedValue({
    status: 'applied',
    resourceIds: ['note-1'],
    revisions: { 'note-1': 1 },
    note: { id: 'note-1', title: QUOTE, revision: 1 },
  })
})

describe('阅读视图把选段摘录成笔记', () => {
  it('选区出现时不写库，只有点击才发一次只带定位字段的请求', async () => {
    await renderReading()
    selectQuote(document)

    await screen.findByTestId('reading-selection-preview')
    expect(createNoteExcerpt).not.toHaveBeenCalled()

    fireEvent.click(screen.getByTestId('reading-selection-excerpt'))

    await waitFor(() => expect(createNoteExcerpt).toHaveBeenCalledTimes(1))
    expect(createNoteExcerpt.mock.calls[0][0]).toEqual({
      idempotencyKey: 'key-1',
      selection: {
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_a',
        blockId: 'block-2',
        charStart: 0,
        charEnd: QUOTE.length,
        quote: QUOTE,
      },
    })
    await screen.findByTestId('reading-excerpt-notice')
    expect(screen.getByTestId('reading-excerpt-notice')).toHaveTextContent(
      `已摘录为笔记「${QUOTE}」`,
    )
    expect(screen.queryByTestId('reading-selection-preview')).toBeNull()
    expect(openContent).toHaveBeenCalledWith({ kind: 'note', id: 'note-1' })
  })

  it('服务端拒绝时保留选区并说明原因，不假装已经摘录', async () => {
    createNoteExcerpt.mockRejectedValue(
      new Error('选段缺少可核对的资料修订号。'),
    )
    await renderReading()
    selectQuote(document)
    await screen.findByTestId('reading-selection-preview')

    fireEvent.click(screen.getByTestId('reading-selection-excerpt'))

    const error = await screen.findByTestId('reading-excerpt-error')
    expect(error).toHaveTextContent('选段缺少可核对的资料修订号。')
    expect(screen.getByTestId('reading-selection-preview')).toBeInTheDocument()
    expect(screen.queryByTestId('reading-excerpt-notice')).toBeNull()
    expect(openContent).not.toHaveBeenCalled()
  })
})
