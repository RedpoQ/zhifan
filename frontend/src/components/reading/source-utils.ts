import type { ReadingResponse } from '@/lib/api-types'

export type ReadingSource = ReadingResponse['blocks'][number]['sources'][number]

export function sourceLabel(source: ReadingSource): string {
  const locator = source.locator
  if (locator.format === 'markdown') {
    const lines = locator.lines1BasedHalfOpen
    return lines ? `Markdown 行 ${lines[0]}–${Math.max(lines[0], lines[1] - 1)}` : 'Markdown 逻辑位置'
  }
  return `DOCX 正文块 ${locator.bodyChildOrdinal}${
    locator.rowOrdinal
      ? ` · 行 ${locator.rowOrdinal} / 单元格 ${locator.cellOrdinal} / 段落 ${locator.paragraphOrdinal}`
      : ''
  }`
}
