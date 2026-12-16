import { beforeEach, describe, expect, it } from 'vitest'

import type { ReadingResponse } from '@/lib/api-types'
import {
  READING_SELECTION_MAX_CHARS,
  describeSelectionOrigin,
  isSelectionCurrent,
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

describe('selection preview currency', () => {
  it('accepts only the exact reading revision, block and quoted text', () => {
    const readingData = reading()
    const selection = {
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      contentRevisionId: 'rev_a',
      blockId: 'block-2',
      charStart: 0,
      charEnd: 4,
      quote: '相关性不',
      documentTitle: '推理讲义',
      unitTitle: '第三节 相关性',
      section: '第一节 相关性',
      pageNumber: 3,
      chunkIds: ['chunk-1'],
    }

    expect(isSelectionCurrent(selection, readingData)).toBe(true)
    expect(isSelectionCurrent(selection, null)).toBe(false)
    expect(
      isSelectionCurrent(selection, reading({ contentRevisionId: 'rev_b' })),
    ).toBe(false)
    expect(
      isSelectionCurrent(selection, reading({ documentId: 'doc_2' })),
    ).toBe(false)
    expect(
      isSelectionCurrent({ ...selection, quote: '相关性等于' }, readingData),
    ).toBe(false)
    expect(
      isSelectionCurrent({ ...selection, blockId: 'block-missing' }, readingData),
    ).toBe(false)
  })

  it('counts Unicode code points for non-BMP text', () => {
    const nonBmp = '😀相关性不等于因果性'
    const readingData = reading({
      blocks: [
        {
          ...reading().blocks[0]!,
          text: nonBmp,
        },
      ],
    })
    const selection = {
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      contentRevisionId: 'rev_a',
      blockId: 'block-2',
      charStart: 1,
      charEnd: 4,
      quote: '相关性',
      documentTitle: '推理讲义',
      unitTitle: '第三节 相关性',
      section: '第一节 相关性',
      pageNumber: 3,
      chunkIds: ['chunk-1'],
    }

    expect(isSelectionCurrent(selection, readingData)).toBe(true)
    expect(
      isSelectionCurrent({ ...selection, charStart: 2, charEnd: 5 }, readingData),
    ).toBe(false)
  })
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

  it('reports code point offsets when non-BMP text precedes, sits inside and follows the quote', () => {
    const text = '😀相关性𠮷不等于因果性𠀀后置'
    const { root, pre } = setupReadingDom(text)
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    const quote = '相关性𠮷不等于因果性'
    const utf16Start = text.indexOf(quote)
    const utf16End = utf16Start + quote.length
    const readingData = reading()
    readingData.blocks[0] = { ...readingData.blocks[0]!, text }
    selectOffsets(textNode, utf16Start, utf16End)

    const outcome = readReadingSelection(root, readingData)

    expect(outcome.status).toBe('selected')
    if (outcome.status !== 'selected') return
    const codePointStart = [...text.slice(0, utf16Start)].length
    const codePointEnd = [...text.slice(0, utf16End)].length
    expect(codePointStart).toBe(1)
    expect(codePointEnd).toBe(1 + [...quote].length)
    expect(outcome.selection).toMatchObject({
      quote,
      charStart: codePointStart,
      charEnd: codePointEnd,
    })
  })

  it('trims whitespace around a non-BMP quote in code point offsets', () => {
    const text = '😀前置 相关性𠮷不等于因果性 后置'
    const { root, pre } = setupReadingDom(text)
    const textNode = pre.firstChild
    if (!textNode) throw new Error('missing text')
    const quote = '相关性𠮷不等于因果性'
    const rawStart = text.indexOf(' 相关性')
    const rawEnd = text.indexOf(' 后置') + 1
    const readingData = reading()
    readingData.blocks[0] = { ...readingData.blocks[0]!, text }
    selectOffsets(textNode, rawStart, rawEnd)

    const outcome = readReadingSelection(root, readingData)

    expect(outcome.status).toBe('selected')
    if (outcome.status !== 'selected') return
    const quoteStart = text.indexOf(quote)
    const quoteEnd = quoteStart + quote.length
    expect(outcome.selection).toMatchObject({
      quote,
      charStart: [...text.slice(0, quoteStart)].length,
      charEnd: [...text.slice(0, quoteEnd)].length,
    })
  })

  it('maps DOM offsets across multiple text nodes to code point offsets', () => {
    const root = document.createElement('div')
    root.innerHTML = `
      <section data-reading-block="block-2">
        <pre data-testid="reading-source-text"><span>😀前</span><span>相关性</span><span>𠮷不等于因果性后</span></pre>
      </section>
    `
    document.body.appendChild(root)
    const pre = root.querySelector('[data-testid="reading-source-text"]')
    if (!(pre instanceof HTMLElement)) throw new Error('missing pre')
    const spans = pre.querySelectorAll('span')
    const middle = spans[1]?.firstChild
    const tail = spans[2]?.firstChild
    if (!middle || !tail) throw new Error('missing nodes')
    const blockText = '😀前相关性𠮷不等于因果性后'
    const readingData = reading()
    readingData.blocks[0] = { ...readingData.blocks[0]!, text: blockText }
    const quote = '相关性𠮷不等于因果性'
    const range = document.createRange()
    range.setStart(middle, 0)
    range.setEnd(tail, '𠮷不等于因果性'.length)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)

    const outcome = readReadingSelection(root, readingData)

    expect(outcome.status).toBe('selected')
    if (outcome.status !== 'selected') return
    expect(outcome.selection).toMatchObject({
      quote,
      charStart: [...'😀前'].length,
      charEnd: [...'😀前'].length + [...quote].length,
    })
  })

  it('bounds non-BMP selections at 600 code points, allowing 600 and refusing 601', () => {
    const exact = '😀'.repeat(READING_SELECTION_MAX_CHARS)
    const allowed = setupReadingDom(exact)
    const allowedNode = allowed.pre.firstChild
    if (!allowedNode) throw new Error('missing text')
    const allowedReading = reading()
    allowedReading.blocks[0] = {
      ...allowedReading.blocks[0]!,
      text: exact,
    }
    selectOffsets(allowedNode, 0, exact.length)
    const accepted = readReadingSelection(allowed.root, allowedReading)
    expect(accepted.status).toBe('selected')
    if (accepted.status === 'selected') {
      expect(accepted.selection).toMatchObject({
        quote: exact,
        charStart: 0,
        charEnd: READING_SELECTION_MAX_CHARS,
      })
    }

    window.getSelection()?.removeAllRanges()
    document.body.innerHTML = ''
    const over = '𠮷'.repeat(READING_SELECTION_MAX_CHARS + 1)
    const refused = setupReadingDom(over)
    const refusedNode = refused.pre.firstChild
    if (!refusedNode) throw new Error('missing text')
    const refusedReading = reading()
    refusedReading.blocks[0] = {
      ...refusedReading.blocks[0]!,
      text: over,
    }
    selectOffsets(refusedNode, 0, over.length)

    expect(readReadingSelection(refused.root, refusedReading)).toEqual({
      status: 'too-long',
      length: READING_SELECTION_MAX_CHARS + 1,
      limit: READING_SELECTION_MAX_CHARS,
    })
  })
})
