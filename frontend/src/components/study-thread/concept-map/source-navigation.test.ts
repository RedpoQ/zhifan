import { describe, expect, it } from 'vitest'

import type { ConceptCandidateSource } from '@/lib/clients/study-threads'
import { resolveSourceNavigation, studyThreadTargets } from './source-navigation'

const MOUNTS = [
  {
    documentId: 'doc-1',
    learningUnitId: 'unit-1',
    chunkId: 'chunk-0',
    contentRevisionId: 'rev-1',
  },
]

function source(overrides: Partial<ConceptCandidateSource> = {}): ConceptCandidateSource {
  return {
    sourceType: 'learning_unit',
    revision: 'rev-1',
    locator: {
      documentId: 'doc-1',
      learningUnitId: 'unit-1',
      chunkIds: ['chunk-1', 'chunk-2'],
    },
    ...overrides,
  }
}

describe('Concept Map source navigation (#1192)', () => {
  it('links a current learning_unit source to the existing unit reading route with chunkId', () => {
    expect(resolveSourceNavigation(source(), MOUNTS)).toEqual({
      kind: 'reading',
      status: 'available',
      statusLabel: '可回到原文',
      actionLabel: '回到原文',
      reason: null,
      to: '/read/doc-1/unit-1?chunkId=chunk-1',
      chunkId: 'chunk-1',
    })
  })

  it('omits chunkId when the source has no usable chunk id', () => {
    const navigation = resolveSourceNavigation(
      source({ locator: { documentId: 'doc-1', learningUnitId: 'unit-1', chunkIds: [] } }),
      MOUNTS,
    )
    expect(navigation).toMatchObject({
      kind: 'reading',
      status: 'available',
      to: '/read/doc-1/unit-1',
      chunkId: null,
    })
  })

  it('marks a stale revision as not linkable instead of falling back to current content', () => {
    const navigation = resolveSourceNavigation(source({ revision: 'rev-0' }), MOUNTS)
    expect(navigation).toMatchObject({
      kind: 'reading',
      status: 'stale-revision',
      statusLabel: '来源已失效（修订已变化）',
      reason: '资料重新处理后，这份修订已不可读。来源已失效，不做跳转。',
      to: null,
      actionLabel: null,
    })
  })

  it('treats a missing mount or missing mount revision as stale, not linkable', () => {
    expect(
      resolveSourceNavigation(source(), []),
    ).toMatchObject({ status: 'stale-revision', to: null })
    expect(
      resolveSourceNavigation(
        source(),
        [{ documentId: 'doc-1', learningUnitId: 'unit-1' }],
      ),
    ).toMatchObject({ status: 'stale-revision', to: null })
  })

  it('marks a missing contentRevisionId as unknown without jumping', () => {
    expect(resolveSourceNavigation(source({ revision: null }), MOUNTS)).toMatchObject({
      kind: 'reading',
      status: 'unknown',
      statusLabel: '修订未知',
      to: null,
      actionLabel: null,
    })
    expect(resolveSourceNavigation(source({ revision: '' }), MOUNTS)).toMatchObject({
      status: 'unknown',
      to: null,
    })
  })

  it('degrades a learning_unit source without locator ids instead of fabricating a target', () => {
    expect(
      resolveSourceNavigation(source({ locator: { documentId: 'doc-1', chunkIds: ['chunk-1'] } }), MOUNTS),
    ).toMatchObject({
      kind: 'reading',
      status: 'unavailable',
      statusLabel: '来源暂不可用',
      to: null,
      actionLabel: null,
    })
    expect(
      resolveSourceNavigation(source({ locator: { learningUnitId: 'unit-1' } }), MOUNTS),
    ).toMatchObject({ status: 'unavailable', to: null })
  })

  it('resolves a note source to its note id and carries a numeric revision', () => {
    expect(
      resolveSourceNavigation(
        { sourceType: 'note', revision: 2, locator: { noteId: 'note-1', field: 'title' } },
        MOUNTS,
      ),
    ).toEqual({
      kind: 'note',
      status: 'available',
      statusLabel: '可打开笔记',
      actionLabel: '打开笔记',
      reason: null,
      noteId: 'note-1',
      noteRevision: 2,
    })
  })

  it('drops a non-numeric note revision and degrades a note without noteId', () => {
    expect(
      resolveSourceNavigation(
        { sourceType: 'note', revision: 'rev-1', locator: { noteId: 'note-1', field: 'title' } },
        MOUNTS,
      ),
    ).toMatchObject({ kind: 'note', status: 'available', noteId: 'note-1', noteRevision: null })
    expect(
      resolveSourceNavigation(
        { sourceType: 'note', revision: 2, locator: { field: 'title' } },
        MOUNTS,
      ),
    ).toMatchObject({ kind: 'note', status: 'unavailable', noteId: null, actionLabel: null })
  })

  it('marks model inference, unsupported and unknown source types as not navigable', () => {
    expect(
      resolveSourceNavigation(
        { sourceType: 'model_inference', revision: null, locator: {} },
        MOUNTS,
      ),
    ).toMatchObject({ kind: 'unsupported', status: 'unavailable', statusLabel: '仅作线索', reason: expect.stringContaining('系统推断') })
    expect(
      resolveSourceNavigation(
        { sourceType: 'checkpoint', revision: 1, locator: { threadId: 't-1', checkpointId: 'cp-1' } },
        MOUNTS,
      ),
    ).toMatchObject({ kind: 'unsupported', status: 'unavailable', statusLabel: '暂不支持直达' })
    expect(
      resolveSourceNavigation(
        { sourceType: 'custom_vendor', revision: 1, locator: { id: 'x' } },
        MOUNTS,
      ),
    ).toMatchObject({ kind: 'unsupported', status: 'unknown', statusLabel: '未知来源' })
  })

  it('collects unique locatable learning units for the StudyThread action', () => {
    expect(
      studyThreadTargets([
        source(),
        source({ revision: 'rev-0' }),
        { sourceType: 'note', revision: 1, locator: { noteId: 'note-1' } },
        {
          sourceType: 'learning_unit',
          revision: 'rev-2',
          locator: { documentId: 'doc-2', learningUnitId: 'unit-2' },
        },
      ]),
    ).toEqual([
      { documentId: 'doc-1', learningUnitId: 'unit-1' },
      { documentId: 'doc-2', learningUnitId: 'unit-2' },
    ])
    expect(studyThreadTargets([{ sourceType: 'model_inference', revision: null, locator: {} }])).toEqual([])
  })
})
