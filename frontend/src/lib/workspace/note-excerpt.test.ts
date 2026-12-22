import { describe, expect, it } from 'vitest'

import type { NoteSourceAnchor } from '@/lib/clients/notes'
import type { ReadingSelectionPreview } from '@/lib/workspace/reading-selection'
import { excerptRequest, sourceAnchorView } from '@/lib/workspace/note-excerpt'

const SELECTION: ReadingSelectionPreview = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  blockId: 'block-2',
  charStart: 0,
  charEnd: 9,
  quote: '相关性不等于因果性',
  documentTitle: '推理讲义',
  unitTitle: '第三节 相关性',
  section: '第一节 相关性',
  pageNumber: 3,
  chunkIds: ['chunk-1'],
}

function anchor(overrides: Partial<NoteSourceAnchor> = {}): NoteSourceAnchor {
  return {
    documentId: 'doc_1',
    learningUnitId: 'unit_1',
    contentRevisionId: 'rev_a',
    blockId: 'block-2',
    charStart: 0,
    charEnd: 9,
    quote: '相关性不等于因果性',
    chunkIds: ['chunk-1'],
    pageNumber: 3,
    section: '第一节 相关性',
    documentTitle: '推理讲义',
    unitTitle: '第三节 相关性',
    createdAt: '2026-12-22T00:00:00+00:00',
    status: 'ready',
    reason: null,
    ...overrides,
  }
}

describe('摘录请求只带定位字段', () => {
  it('丢掉展示字段，只发服务端会重新核对的定位与原文', () => {
    expect(excerptRequest(SELECTION)).toEqual({
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
      contentRevisionId: 'rev_a',
      blockId: 'block-2',
      charStart: 0,
      charEnd: 9,
      quote: '相关性不等于因果性',
    })
  })
})

describe('笔记来源条', () => {
  it('可定位时回到既有单元阅读路由的 chunk 参数', () => {
    const view = sourceAnchorView(anchor())

    expect(view.segments.map((segment) => segment.text)).toEqual([
      '推理讲义',
      '第三节 相关性 · 修订 rev_a',
      '第 3 页',
    ])
    expect(view.to).toBe('/read/doc_1/unit_1?chunkId=chunk-1')
    expect(view.status).toBeNull()
    expect(view.notLinkableReason).toBeNull()
  })

  it('没有页码时用小节，位置缺失时落到段落 id，不编造页号', () => {
    expect(sourceAnchorView(anchor({ pageNumber: null })).segments[2].text).toBe(
      '第一节 相关性',
    )
    expect(
      sourceAnchorView(anchor({ pageNumber: null, section: null })).segments[2].text,
    ).toBe('段落 block-2')
  })

  it('修订变化时给失效状态与原因，且不给跳转（不顶替成当前版本）', () => {
    const view = sourceAnchorView(
      anchor({ status: 'stale-revision', reason: 'document_revision_changed' }),
    )

    expect(view.status).toBe('来源已失效（修订已变化）')
    expect(view.to).toBeNull()
    expect(view.notLinkableReason).toBe('资料重新处理后，这份修订已不可读。来源已失效，不做跳转。')
    // 冻结的标签与位置仍然陈述，来源不隐藏。
    expect(view.segments.map((segment) => segment.text)).toEqual([
      '推理讲义',
      '第三节 相关性 · 修订 rev_a',
      '第 3 页',
    ])
  })

  it('其他失效状态各说各的原因', () => {
    const cases: [NoteSourceAnchor['status'], string, string][] = [
      ['missing', 'learning_unit_not_found', '来源已失效（资料位置已不存在）'],
      ['missing', 'document_not_found', '来源已失效（资料位置已不存在）'],
      ['unlocatable', 'material_unreadable', '来源已失效（原文无法定位）'],
      ['block-missing', 'block_not_in_learning_unit', '来源已失效（原文段落已变化）'],
      ['quote-mismatch', 'quote_mismatch', '来源已失效（原文已变化）'],
    ]
    for (const [status, reason, label] of cases) {
      const view = sourceAnchorView(anchor({ status, reason }))
      expect(view.status).toBe(label)
      expect(view.to).toBeNull()
      expect(view.notLinkableReason).toContain('来源已失效')
    }
  })

  it('未知原因仍说“无法再定位”，不静默当成可跳转', () => {
    const view = sourceAnchorView(anchor({ status: 'missing', reason: null }))

    expect(view.notLinkableReason).toBe('这个位置已经无法再定位。来源已失效，不做跳转。')
  })
})
