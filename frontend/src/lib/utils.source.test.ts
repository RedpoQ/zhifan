import { describe, expect, it } from 'vitest'
import { formatSourceRef, formatSourceRefs } from './utils'

const ref = { page: 2, chunkId: 'document-chunk-0003' }

describe('source location labels', () => {
  it('keeps real PDF pages and distinguishes PPTX slides', () => {
    expect(formatSourceRef(ref, 'lesson.pdf')).toBe('第 2 页 · 片段 3')
    expect(formatSourceRef(ref, 'lesson.pptx')).toBe('幻灯片 2 · 片段 3')
  })
  it.each(['docx', 'md', 'markdown'])('never presents %s logical containers as physical pages', (suffix) => {
    expect(formatSourceRef(ref, `lesson.${suffix}`)).toBe('逻辑来源（位置见阅读器） · 片段 3')
    expect(formatSourceRefs([ref, { page: 1, chunkId: 'document-chunk-0004' }], `lesson.${suffix}`)).not.toContain('页')
  })
})
