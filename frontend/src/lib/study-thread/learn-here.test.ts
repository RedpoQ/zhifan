/**
 * Issue #1185：「在此处学习」是一次显式组织 + 既有先找后建。
 *
 * 这里断言的是阅读位置真的被保住：选中的单元是**当前这一章**的那个，线程落点钉在
 * 这一章的段落上，而不是资料的第一章；组织失败不打开线程；重复点击发出的是同一份
 * 指令，线程数仍由服务端裁决为一条。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/lib/api'
import type { LearningUnitResponse } from '@/lib/api-types'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'
import { LearnHereError, learnHereFromSection, learnHereInUnit, unitForSection } from './learn-here'

vi.mock('@/lib/api', () => ({
  generateLearningUnits: vi.fn(),
  getLearningUnits: vi.fn(),
}))

vi.mock('@/lib/study-thread/open-unit-thread', () => ({
  findOrCreateUnitThread: vi.fn(),
}))

function unit(overrides: Partial<LearningUnitResponse> & Pick<LearningUnitResponse, 'id' | 'sectionKey'>): LearningUnitResponse {
  return {
    documentId: 'doc-1',
    title: overrides.id,
    summary: '',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [],
    status: 'active',
    ...overrides,
  }
}

/** 第一章：chunk-1…2；第二章：chunk-3…4。组织按资料结构分章。 */
const UNIT_ONE = unit({
  id: 'lu-1',
  sectionKey: 'net / 一、分层模型',
  sourceRefs: [
    { page: 1, excerpt: '第一段', chunkId: 'chunk-1' },
    { page: 1, excerpt: '第二段', chunkId: 'chunk-2' },
  ],
})

const UNIT_TWO = unit({
  id: 'lu-2',
  sectionKey: 'net / 二、传输层',
  sourceRefs: [
    { page: 1, excerpt: '第三段', chunkId: 'chunk-3' },
    { page: 1, excerpt: '第四段', chunkId: 'chunk-4' },
  ],
})

const SECTION_TWO = { documentId: 'doc-1', sectionKey: 'net / 二、传输层' }

const signal = new AbortController().signal

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.generateLearningUnits).mockResolvedValue({
    documentId: 'doc-1',
    generated: 2,
    units: [UNIT_ONE, UNIT_TWO],
    created: 2,
  })
  vi.mocked(findOrCreateUnitThread).mockResolvedValue('thread-chapter-2')
})

describe('unitForSection', () => {
  it('matches on the anchor the organize response resolved', () => {
    expect(unitForSection([UNIT_ONE, UNIT_TWO], 'net / 二、传输层')?.id).toBe('lu-2')
  })

  it('returns nothing when this chapter got no unit, and for units without an anchor', () => {
    expect(unitForSection([UNIT_ONE], 'net / 二、传输层')).toBeNull()
    expect(unitForSection([unit({ id: 'lu-3', sectionKey: null })], 'net / 二、传输层')).toBeNull()
  })
})

describe('learnHereFromSection', () => {
  it('organizes once and opens the thread of this chapter, not the first one', async () => {
    await expect(learnHereFromSection(SECTION_TWO, signal)).resolves.toBe('thread-chapter-2')

    expect(api.generateLearningUnits).toHaveBeenCalledTimes(1)
    expect(api.generateLearningUnits).toHaveBeenCalledWith('doc-1')

    // ① 选中的是第二章的单元，不是列表里的第一个。
    expect(vi.mocked(findOrCreateUnitThread).mock.calls.map(([unit]) => unit.id)).toEqual(['lu-2'])
  })

  it('keeps the two chapters apart when both are opened in turn', async () => {
    await learnHereFromSection(SECTION_TWO, signal)
    await learnHereFromSection({ documentId: 'doc-1', sectionKey: 'net / 一、分层模型' }, signal)

    expect(vi.mocked(findOrCreateUnitThread).mock.calls.map(([unit]) => unit.id)).toEqual(['lu-2', 'lu-1'])
  })

  it('sends the same command twice so the server keeps one thread per unit', async () => {
    // 服务端的复用裁决：同一单元第一次 applied，之后 reused，线程数不增。
    const threads = new Map<string, string>()
    vi.mocked(findOrCreateUnitThread).mockImplementation(async (openedUnit) => {
      const existing = threads.get(openedUnit.id)
      if (existing) return existing
      const created = `thread-${openedUnit.id}`
      threads.set(openedUnit.id, created)
      return created
    })

    const first = await learnHereFromSection(SECTION_TWO, signal)
    const second = await learnHereFromSection(SECTION_TWO, signal)

    // ③ 重复点击落到同一条线程，服务端只认识一个单元键。
    expect(second).toBe(first)
    expect(threads.size).toBe(1)
    expect(vi.mocked(findOrCreateUnitThread).mock.calls.map(([unit]) => unit.id)).toEqual(['lu-2', 'lu-2'])
  })

  it('opens no thread when the chapter got no unit', async () => {
    vi.mocked(api.generateLearningUnits).mockResolvedValue({
      documentId: 'doc-1',
      generated: 1,
      units: [UNIT_ONE],
    })

    await expect(learnHereFromSection(SECTION_TWO, signal)).rejects.toBeInstanceOf(LearnHereError)
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })

  it('opens no thread when organizing failed', async () => {
    vi.mocked(api.generateLearningUnits).mockRejectedValue(new Error('文档还未完成解析，请稍后再试'))

    await expect(learnHereFromSection(SECTION_TWO, signal)).rejects.toThrow('文档还未完成解析')
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })

})

describe('learnHereInUnit', () => {
  it('reuses the unit the reader already is in without organizing again', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [UNIT_ONE, UNIT_TWO], total: 2 })

    await expect(learnHereInUnit({ documentId: 'doc-1', unitId: 'lu-2' }, signal)).resolves.toBe(
      'thread-chapter-2',
    )

    expect(api.generateLearningUnits).not.toHaveBeenCalled()
    expect(vi.mocked(findOrCreateUnitThread).mock.calls[0][0].id).toBe('lu-2')
  })

  it('refuses a unit that is no longer in the document', async () => {
    vi.mocked(api.getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [UNIT_ONE], total: 1 })

    await expect(learnHereInUnit({ documentId: 'doc-1', unitId: 'lu-gone' }, signal)).rejects.toBeInstanceOf(
      LearnHereError,
    )
    expect(findOrCreateUnitThread).not.toHaveBeenCalled()
  })
})
