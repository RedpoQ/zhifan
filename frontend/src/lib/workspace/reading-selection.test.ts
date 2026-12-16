import { beforeEach, describe, expect, it } from 'vitest'

import type { ReadingResponse } from '@/lib/api-types'
import {
  READING_SELECTION_MAX_CHARS,
  describeSelectionOrigin,
  readReadingSelection,
} from './reading-selection'

const BLOCK_TEXT = '相关性不等于因果性，这是本段要记住的判断。'

function reading(overrides: Partial<ReadingResponse> = {}): ReadingResponse {
  return {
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
        chunkIds: ['chunk-1', 'chunk-2'],
        locationType: 'page',
        number: 3,
        sources: [],
      },
    ],
    ...overrides,
  }
}

function setupReadingDom(text = BLOCK_TEXT): { root: HTMLElement; pre: HTMLElement } {
  const root = document.createElement('div')
  root.innerHTML = `
    <div data-testid="reading-scroll">
      <section data-reading-block="block-2">
        <pre data-testid="reading-source-text">${text}</pre>
      </section>
    </div>
  `
  document.body.appendChild(root)
  const pre = root.querySelector('[data-testid="reading-source-text"]')
  if (!(pre instanceof HTMLElement)) throw new Error('missing pre')
  return { root, pre }
}

function selectOffsets(node: Node, start: number, end: number) {
  const range = document.createRange()
  range.setStart(node, start)
  range.setEnd(node, end)
  const selection = window.getSelection()
  if (!selection) throw new Error('missing selection')
  selection.removeAllRanges()
  selection.addRange(range)
}

beforeEach(() => {
  window.getSelection()?.removeAllRanges()
  document.body.innerHTML = ''
})

describe('reading selection capture', () => {
  it('returns the exact quote with block offsets, provenance and page', () => {
    const { root, pre } = setupReadingDom()
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    const start = BLOCK_TEXT.indexOf('相关性不等于因果性')
    selectOffsets(textNode, start, start + '相关性不等于因果性'.length)

    const outcome = readReadingSelection(root, reading())

    expect(outcome).toEqual({
      status: 'selected',
      selection: {
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_a',
        blockId: 'block-2',
        charStart: start,
        charEnd: start + '相关性不等于因果性'.length,
        quote: '相关性不等于因果性',
        documentTitle: '推理讲义',
        unitTitle: '第三节 相关性',
        section: '第一节 相关性',
        pageNumber: 3,
        chunkIds: ['chunk-1', 'chunk-2'],
      },
    })
    if (outcome.status !== 'selected') throw new Error('expected selection')
    expect(describeSelectionOrigin(outcome.selection)).toEqual([
      '资料「推理讲义」',
      '单元「第三节 相关性」',
      '修订 rev_a',
      '第 3 页',
      '段落 block-2',
      `字符 ${start}–${start + '相关性不等于因果性'.length}`,
    ])
  })

  it('trims surrounding whitespace while adjusting offsets', () => {
    const { root, pre } = setupReadingDom()
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    const rawStart = BLOCK_TEXT.indexOf('相关性不等于因果性')
    const raw = BLOCK_TEXT.slice(rawStart, rawStart + 8)
    selectOffsets(textNode, rawStart, rawStart + raw.length)

    const outcome = readReadingSelection(root, reading())

    expect(outcome.status).toBe('selected')
    if (outcome.status !== 'selected') return
    expect(outcome.selection.quote).toBe(raw.trim())
    expect(BLOCK_TEXT.slice(outcome.selection.charStart, outcome.selection.charEnd)).toBe(raw.trim())
  })

  it('ignores a selection outside the reading body and reports empty selections as none', () => {
    const { root, pre } = setupReadingDom()
    const panel = document.createElement('section')
    panel.textContent = '问这份资料'
    document.body.appendChild(panel)
    selectOffsets(panel.firstChild ?? panel, 0, 2)
    expect(readReadingSelection(root, reading())).toEqual({ status: 'none' })

    window.getSelection()?.removeAllRanges()
    expect(readReadingSelection(root, reading())).toEqual({ status: 'none' })

    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    selectOffsets(textNode, 2, 2)
    expect(readReadingSelection(root, reading())).toEqual({ status: 'none' })
  })

  it('refuses a selection spanning two blocks instead of guessing one', () => {
    const root = document.createElement('div')
    root.innerHTML = `
      <section data-reading-block="block-1"><pre data-testid="reading-source-text">第一段</pre></section>
      <section data-reading-block="block-2"><pre data-testid="reading-source-text">第二段</pre></section>
    `
    document.body.appendChild(root)
    const pres = root.querySelectorAll('[data-testid="reading-source-text"]')
    const first = pres[0]?.firstChild
    const second = pres[1]?.firstChild
    if (!first || !second) throw new Error('missing text')
    const range = document.createRange()
    range.setStart(first, 0)
    range.setEnd(second, 2)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)

    expect(readReadingSelection(root, reading())).toEqual({ status: 'cross-block' })
  })

  it('reports an over-limit selection with the stated bound', () => {
    const longText = '字'.repeat(READING_SELECTION_MAX_CHARS + 1)
    const { root, pre } = setupReadingDom(longText)
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    selectOffsets(textNode, 0, longText.length)
    const longReading = reading()
    longReading.blocks[0] = { ...longReading.blocks[0]!, text: longText }

    expect(readReadingSelection(root, longReading)).toEqual({
      status: 'too-long',
      length: READING_SELECTION_MAX_CHARS + 1,
      limit: READING_SELECTION_MAX_CHARS,
    })
  })

  it('refuses a unit without a revision and a DOM text that disagrees with the reading', () => {
    const { root, pre } = setupReadingDom()
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    selectOffsets(textNode, 0, 4)
    expect(
      readReadingSelection(root, reading({ contentRevisionId: null })),
    ).toEqual({ status: 'unavailable' })

    const mismatched = setupReadingDom('不同的页面文字')
    const mismatchNode = mismatched.pre.firstChild
    if (!mismatchNode) throw new Error('missing text')
    selectOffsets(mismatchNode, 0, 4)
    expect(readReadingSelection(mismatched.root, reading())).toEqual({ status: 'none' })
  })
})
