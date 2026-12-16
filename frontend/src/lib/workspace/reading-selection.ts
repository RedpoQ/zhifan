/**
 * Reading selection capture for the workspace reading view (V4 A02-1).
 *
 * Reads what the user selected inside one rendered reading block, with exact
 * character offsets into that block's server text. It does not send anything:
 * the reading view shows the preview, and only an explicit confirmation asks
 * the Agent with this descriptor. Anything outside the reading body, across
 * blocks, empty or over the stated bound never becomes a selectable candidate.
 */

import type { ReadingResponse } from '@/lib/api-types'

/** Stated bound for one confirmed selection; the server enforces the same one. */
export const READING_SELECTION_MAX_CHARS = 600

export type ReadingSelectionRequest = {
  documentId: string
  learningUnitId: string
  contentRevisionId: string
  blockId: string
  charStart: number
  charEnd: number
  quote: string
}

export type ReadingSelectionPreview = ReadingSelectionRequest & {
  documentTitle: string
  unitTitle: string
  section: string | null
  pageNumber: number | null
  chunkIds: string[]
}

export type ReadingSelectionOutcome =
  | { status: 'none' }
  | { status: 'too-long'; length: number; limit: number }
  | { status: 'cross-block' }
  | { status: 'unavailable' }
  | { status: 'selected'; selection: ReadingSelectionPreview }

function parentElementOf(node: Node | null): Element | null {
  if (!node) return null
  if (node instanceof Element) return node
  return node.parentElement
}

/** Count Unicode code points, not DOM UTF-16 code units (emoji / 扩展汉字). */
function unicodeLength(text: string): number {
  return Array.from(text).length
}

/** Convert a DOM UTF-16 offset in `text` to the protocol's code point offset. */
function unicodeOffset(text: string, utf16Offset: number): number {
  return unicodeLength(text.slice(0, utf16Offset))
}

function textOffsetWithin(
  container: HTMLElement,
  node: Node,
  offset: number,
): number | null {
  if (!container.contains(node)) return null
  if (node instanceof Text) {
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT)
    let total = 0
    let current = walker.nextNode()
    while (current) {
      if (current === node) return total + offset
      total += current.textContent?.length ?? 0
      current = walker.nextNode()
    }
    return null
  }
  // Element endpoint: `offset` is a child index; measure the text before it.
  const measure = document.createRange()
  measure.setStart(container, 0)
  measure.setEnd(node, offset)
  return measure.toString().length
}

/**
 * Read the current DOM selection when it lies within one reading block.
 *
 * Only a selection fully inside one block's `<pre data-testid="reading-source-text">`
 * is a candidate. A selection that starts/ends outside the reading root or in a
 * panel (context row, QA panel, source panel) is ignored (`none`), and a
 * selection spanning two blocks is reported as `cross-block` instead of being
 * silently narrowed to one of them.
 */
export function readReadingSelection(
  root: HTMLElement | null,
  reading: ReadingResponse | null,
): ReadingSelectionOutcome {
  if (!root || !reading || typeof window === 'undefined') return { status: 'none' }
  const selection = window.getSelection()
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
    return { status: 'none' }
  }
  const range = selection.getRangeAt(0)
  if (!root.contains(range.commonAncestorContainer)) return { status: 'none' }

  const startElement = parentElementOf(range.startContainer)
  const endElement = parentElementOf(range.endContainer)
  if (!startElement || !endElement) return { status: 'none' }
  const startBlock = startElement.closest('[data-reading-block]')
  const endBlock = endElement.closest('[data-reading-block]')
  if (
    !startBlock ||
    !endBlock ||
    !root.contains(startBlock) ||
    !root.contains(endBlock)
  ) {
    // Selected text in a panel next to the reading body is not a reading selection.
    return { status: 'none' }
  }
  if (startBlock !== endBlock) return { status: 'cross-block' }

  const pre = startBlock.querySelector<HTMLElement>('[data-testid="reading-source-text"]')
  if (
    !pre ||
    !pre.contains(range.startContainer) ||
    !pre.contains(range.endContainer)
  ) {
    return { status: 'none' }
  }
  const blockId = startBlock.getAttribute('data-reading-block')
  if (!blockId) return { status: 'none' }
  const block = reading.blocks.find((candidate) => candidate.id === blockId)
  if (!block) return { status: 'none' }
  if (!reading.contentRevisionId) return { status: 'unavailable' }

  const raw = range.toString()
  if (!raw.trim()) return { status: 'none' }
  const startOffset = textOffsetWithin(pre, range.startContainer, range.startOffset)
  const endOffset = textOffsetWithin(pre, range.endContainer, range.endOffset)
  if (startOffset === null || endOffset === null || endOffset <= startOffset) {
    return { status: 'none' }
  }
  // DOM offsets stay in UTF-16 code units while locating inside the rendered
  // block; only the wire descriptor below uses Unicode code points.
  const leading = raw.length - raw.trimStart().length
  const trailing = raw.length - raw.trimEnd().length
  const quote = raw.trim()
  const domStart = startOffset + leading
  const domEnd = endOffset - trailing
  if (domEnd <= domStart) return { status: 'none' }
  if (block.text.slice(domStart, domEnd) !== quote) return { status: 'none' }
  const quoteLength = unicodeLength(quote)
  if (quoteLength > READING_SELECTION_MAX_CHARS) {
    return {
      status: 'too-long',
      length: quoteLength,
      limit: READING_SELECTION_MAX_CHARS,
    }
  }
  const charStart = unicodeOffset(block.text, domStart)
  const charEnd = unicodeOffset(block.text, domEnd)

  return {
    status: 'selected',
    selection: {
      documentId: reading.documentId,
      learningUnitId: reading.learningUnitId,
      contentRevisionId: reading.contentRevisionId,
      blockId,
      charStart,
      charEnd,
      quote,
      documentTitle: reading.documentTitle,
      unitTitle: reading.unitTitle,
      section: block.section,
      pageNumber:
        block.locationType === 'logical' || typeof block.number !== 'number'
          ? null
          : block.number,
      chunkIds: [...block.chunkIds],
    },
  }
}

/**
 * Whether a captured preview still describes the current reading revision and text.
 *
 * When the material, unit, revision or block moves on, the old preview is stale:
 * it must be discarded and the passage selected again before anything is sent.
 */
export function isSelectionCurrent(
  selection: ReadingSelectionPreview,
  reading: ReadingResponse | null,
): boolean {
  if (!reading) return false
  if (
    reading.documentId !== selection.documentId ||
    reading.learningUnitId !== selection.learningUnitId ||
    reading.contentRevisionId !== selection.contentRevisionId
  ) {
    return false
  }
  const block = reading.blocks.find((candidate) => candidate.id === selection.blockId)
  if (!block) return false
  const text = Array.from(block.text)
  if (
    selection.charStart < 0 ||
    selection.charEnd <= selection.charStart ||
    selection.charEnd > text.length
  ) {
    return false
  }
  return text.slice(selection.charStart, selection.charEnd).join('') === selection.quote
}

/** The framed source line shown in the preview; no invented location text. */
export function describeSelectionOrigin(selection: ReadingSelectionPreview): string[] {
  const parts: string[] = []
  if (selection.documentTitle) parts.push(`资料「${selection.documentTitle}」`)
  if (selection.unitTitle) parts.push(`单元「${selection.unitTitle}」`)
  parts.push(`修订 ${selection.contentRevisionId}`)
  const location =
    selection.pageNumber !== null
      ? `第 ${selection.pageNumber} 页`
      : (selection.section ?? `段落 ${selection.blockId}`)
  parts.push(location)
  if (selection.pageNumber !== null) parts.push(`段落 ${selection.blockId}`)
  parts.push(`字符 ${selection.charStart}–${selection.charEnd}`)
  return parts
}
