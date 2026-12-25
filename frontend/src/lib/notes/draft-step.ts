/**
 * 从草稿正文里取出用户选中的一步（V4 A12 轻量草稿与作品）。
 *
 * 草稿正文按空行分隔步骤；局部求助只能携带用户明确选中的那一步，不能
 * 把整份私有草稿外发。这里只做本地选区解析，不调用网络或模型：
 * - 选区必须完整落在一个步骤内；跨步骤的选区明确拒绝，不静默缩窄；
 * - 空选区、越界或超长选区返回可解释结果；
 * - 返回的 `quote` 是原文里 removed 首尾空白后的精确片段（与字符偏移对应）。
 */

export const DRAFT_STEP_MAX_CHARS = 600

export type DraftStepRange = { start: number; end: number }

export type DraftStepSelection = {
  quote: string
  charStart: number
  charEnd: number
  stepIndex: number
}

export type DraftStepSelectionOutcome =
  | { status: 'selected'; selection: DraftStepSelection }
  | { status: 'none' }
  | { status: 'empty' }
  | { status: 'cross-step' }
  | { status: 'out-of-range' }
  | { status: 'too-long'; length: number; limit: number }

/** 按空行切出步骤范围；行尾换行保留在偏移里，但空白步骤不算一步。 */
export function draftStepRanges(text: string): DraftStepRange[] {
  const ranges: DraftStepRange[] = []
  let lineStart = 0
  let blockStart: number | null = null
  let blockEnd = 0
  let offset = 0
  const flush = () => {
    if (blockStart === null) return
    const block = text.slice(blockStart, blockEnd)
    const leading = block.length - block.trimStart().length
    const trailing = block.length - block.trimEnd().length
    ranges.push({ start: blockStart + leading, end: blockEnd - trailing })
    blockStart = null
  }
  while (offset <= text.length) {
    const newline = text.indexOf('\n', offset)
    if (newline === -1) break
    const line = text.slice(offset, newline)
    if (!line.trim()) {
      flush()
    } else {
      if (blockStart === null) blockStart = lineStart
      blockEnd = newline
    }
    lineStart = newline + 1
    offset = newline + 1
  }
  if (offset <= text.length) {
    const line = text.slice(offset)
    if (line.trim()) {
      if (blockStart === null) blockStart = lineStart
      blockEnd = text.length
    } else {
      flush()
    }
  }
  flush()
  return ranges
}

function unicodeLength(text: string): number {
  return Array.from(text).length
}

export function readDraftStepSelection(
  text: string,
  selection: DraftStepRange | null,
): DraftStepSelectionOutcome {
  if (!selection) return { status: 'none' }
  if (
    !Number.isFinite(selection.start) ||
    !Number.isFinite(selection.end) ||
    selection.start < 0 ||
    selection.end < 0 ||
    selection.start > text.length ||
    selection.end > text.length ||
    selection.end < selection.start
  ) {
    return { status: 'out-of-range' }
  }
  const start = Math.trunc(selection.start)
  const end = Math.trunc(selection.end)
  if (end <= start) return { status: 'empty' }
  const raw = text.slice(start, end)
  if (!raw.trim()) return { status: 'empty' }
  const leading = raw.length - raw.trimStart().length
  const trailing = raw.length - raw.trimEnd().length
  const charStart = start + leading
  const charEnd = end - trailing
  const quote = text.slice(charStart, charEnd)
  const ranges = draftStepRanges(text)
  const stepIndex = ranges.findIndex(
    (range) => charStart >= range.start && charEnd <= range.end,
  )
  if (stepIndex === -1) return { status: 'cross-step' }
  const length = unicodeLength(quote)
  if (length > DRAFT_STEP_MAX_CHARS) {
    return { status: 'too-long', length, limit: DRAFT_STEP_MAX_CHARS }
  }
  return {
    status: 'selected',
    selection: { quote, charStart, charEnd, stepIndex },
  }
}

export function draftStepSelectionError(outcome: DraftStepSelectionOutcome): string | null {
  switch (outcome.status) {
    case 'selected':
      return null
    case 'none':
    case 'empty':
      return '先在草稿正文里选中推导的一步（同一段内）。'
    case 'cross-step':
      return '选区跨了多个步骤，请只选中其中一步。'
    case 'out-of-range':
      return '选区超出了草稿范围，请重新选择这一步。'
    case 'too-long':
      return `选中的一步超过 ${outcome.limit} 字上限，请缩小选区后重试。`
  }
}
