import { describe, expect, it } from 'vitest'

import {
  CONTENT_KINDS,
  contentKindLabel,
  contentRefIdentity,
  contentRefRevision,
  contentRefsEqual,
  contentRefVersion,
  decodeContentRef,
  deserializeContentRef,
  isContentRef,
  isStableId,
  isUnresolvedContent,
  parseContentRef,
  serializeContentRef,
  type ContentRef,
} from './content-ref'

const SAMPLES: ContentRef[] = [
  { kind: 'note', id: 'note_1', revision: 3 },
  { kind: 'note', id: 'note_2' },
  { kind: 'document', id: 'doc_1', contentRevisionId: 'rev_a' },
  { kind: 'reading', documentId: 'doc_1', unitId: 'unit_9', contentRevisionId: 'rev_a' },
  { kind: 'lesson', id: 'lesson_1' },
  { kind: 'openui', id: 'openui_1' },
  { kind: 'practice', id: 'practice_1' },
  { kind: 'review', id: 'review_1' },
  { kind: 'external', id: 'ext_1' },
  { kind: 'explainer', id: 'art_explain_1', revision: 2 },
]

describe('content-ref 序列化', () => {
  it('全部成员都能无损往返', () => {
    for (const sample of SAMPLES) {
      expect(deserializeContentRef(serializeContentRef(sample))).toEqual(sample)
    }
  })

  it('样本覆盖契约里的全部成员', () => {
    expect(new Set(SAMPLES.map((sample) => sample.kind))).toEqual(new Set(CONTENT_KINDS))
  })

  it('没有版本字段的成员往返后不会凭空产生版本', () => {
    const decoded = deserializeContentRef(serializeContentRef({ kind: 'note', id: 'note_2' }))
    expect(decoded).toEqual({ kind: 'note', id: 'note_2' })
    expect(Object.keys(decoded)).toEqual(['kind', 'id'])
  })
})

describe('content-ref 降级', () => {
  it('未知 kind 降级为占位，不抛错', () => {
    const decoded = decodeContentRef({ kind: 'plan', id: 'plan_1' })
    expect(isUnresolvedContent(decoded)).toBe(true)
    if (!isUnresolvedContent(decoded)) throw new Error('expected placeholder')
    expect(decoded.reason).toBe('unknown-kind')
    expect(decoded.rawKind).toBe('plan')
  })

  it('坏 JSON 降级为 malformed', () => {
    const decoded = deserializeContentRef('{not json')
    expect(isUnresolvedContent(decoded)).toBe(true)
    if (!isUnresolvedContent(decoded)) throw new Error('expected placeholder')
    expect(decoded.reason).toBe('malformed')
  })

  it('已知 kind 但缺字段降级为 invalid-ref', () => {
    const decoded = decodeContentRef({ kind: 'reading', documentId: 'doc_1' })
    expect(isUnresolvedContent(decoded)).toBe(true)
    if (!isUnresolvedContent(decoded)) throw new Error('expected placeholder')
    expect(decoded.reason).toBe('invalid-ref')
  })

  it('路径式 ID 与 URL 不被当作资源 ID', () => {
    expect(parseContentRef({ kind: 'document', id: '../etc/passwd' })).toBeNull()
    expect(parseContentRef({ kind: 'note', id: 'https://example.com/note' })).toBeNull()
    expect(isStableId('doc_abc123')).toBe(true)
    expect(isStableId('')).toBe(false)
  })

  it('非对象输入不会抛错', () => {
    for (const value of [null, undefined, 42, 'note', ['note_1']]) {
      expect(isUnresolvedContent(decodeContentRef(value))).toBe(true)
    }
  })

  it('严格守卫只接受已知成员', () => {
    for (const sample of SAMPLES) expect(isContentRef(sample)).toBe(true)
    expect(isContentRef({ kind: 'plan', id: 'plan_1' })).toBe(false)
  })
})

describe('content-ref 身份与版本', () => {
  it('身份不含版本：同一 note 的两个 revision 是同一资源', () => {
    const a: ContentRef = { kind: 'note', id: 'note_1', revision: 1 }
    const b: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }
    expect(contentRefIdentity(a)).toBe(contentRefIdentity(b))
    expect(contentRefsEqual(a, b)).toBe(false)
    expect(contentRefRevision(a)).toBe(1)
    expect(contentRefVersion(a)).toBe('1')
  })

  it('reading 的身份由 documentId + unitId 组成', () => {
    const other: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_2' }
    const base: ContentRef = { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }
    expect(contentRefIdentity(base)).not.toBe(contentRefIdentity(other))
    expect(contentRefIdentity(base)).toBe(contentRefIdentity({ ...base, contentRevisionId: 'rev_z' }))
  })

  it('explainer 的身份含版本：同一 artifact 的两个版本是两份可并排看的讲解', () => {
    const first: ContentRef = { kind: 'explainer', id: 'art_1', revision: 1 }
    const second: ContentRef = { kind: 'explainer', id: 'art_1', revision: 2 }
    expect(contentRefIdentity(first)).not.toBe(contentRefIdentity(second))
    expect(contentRefsEqual(first, second)).toBe(false)
    expect(contentRefVersion(first)).toBe('1')
    // 同一版本的重复打开仍然是同一份内容。
    expect(contentRefIdentity(first)).toBe(
      contentRefIdentity({ kind: 'explainer', id: 'art_1', revision: 1 }),
    )
  })

  it('不同 kind 不会共用身份', () => {
    const note: ContentRef = { kind: 'note', id: 'x' }
    const lesson: ContentRef = { kind: 'lesson', id: 'x' }
    expect(contentRefIdentity(note)).not.toBe(contentRefIdentity(lesson))
  })

  it('占位内容也有稳定身份', () => {
    const placeholder = decodeContentRef({ kind: 'plan', id: 'plan_1' })
    expect(contentRefIdentity(placeholder)).toBe(contentRefIdentity(decodeContentRef({ kind: 'plan', id: 'plan_1' })))
    expect(contentRefRevision(placeholder)).toBeNull()
  })

  it('每种内容都有可读标签', () => {
    for (const kind of CONTENT_KINDS) expect(contentKindLabel(kind)).not.toBe('')
    expect(contentKindLabel('unresolved')).toBe('无法恢复的内容')
  })
})
