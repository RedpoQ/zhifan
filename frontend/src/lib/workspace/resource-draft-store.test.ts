import { describe, expect, it, vi } from 'vitest'

import { decodeContentRef, type ContentRef } from './content-ref'
import { createResourceDraftStore } from './resource-draft-store'

const noteV1: ContentRef = { kind: 'note', id: 'note_1', revision: 1 }
const noteV2: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }
const otherNote: ContentRef = { kind: 'note', id: 'note_2' }

describe('共享编辑缓冲', () => {
  it('同一 note 在两个 pane（不同 revision）共用同一缓冲', () => {
    const drafts = createResourceDraftStore()
    drafts.set(noteV1, '第一段草稿')

    expect(drafts.getText(noteV2)).toBe('第一段草稿')
    expect(drafts.get(noteV2)?.identity).toBe(drafts.get(noteV1)?.identity)
  })

  it('不同 note 的缓冲互不影响', () => {
    const drafts = createResourceDraftStore()
    drafts.set(noteV1, 'A')
    drafts.set(otherNote, 'B')

    expect(drafts.getText(noteV1)).toBe('A')
    expect(drafts.getText(otherNote)).toBe('B')
    expect(drafts.dirtyIdentities()).toHaveLength(2)
  })

  it('不可恢复占位不持有草稿', () => {
    const drafts = createResourceDraftStore()
    const placeholder = decodeContentRef({ kind: 'plan', id: 'plan_1' })

    expect(drafts.set(placeholder, 'x')).toBeNull()
    expect(drafts.get(placeholder)).toBeNull()
    expect(drafts.getText(placeholder)).toBe('')
  })
})

describe('保存状态', () => {
  it('写入后 dirty，标记保存后不清空文本', () => {
    const drafts = createResourceDraftStore()
    drafts.set(noteV1, '草稿')

    expect(drafts.isDirty(noteV1)).toBe(true)
    drafts.markSaved(noteV1)
    expect(drafts.isDirty(noteV1)).toBe(false)
    expect(drafts.getText(noteV1)).toBe('草稿')
  })

  it('clear 删除整条缓冲', () => {
    const drafts = createResourceDraftStore()
    drafts.set(noteV1, '草稿')
    drafts.clear(noteV1)

    expect(drafts.get(noteV1)).toBeNull()
    expect(drafts.dirtyIdentities()).toEqual([])
  })
})

describe('订阅', () => {
  it('相同文本不重复通知', () => {
    const drafts = createResourceDraftStore()
    const listener = vi.fn()
    drafts.subscribe(noteV1, listener)

    drafts.set(noteV1, 'same')
    drafts.set(noteV1, 'same')

    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('只通知同一资源的订阅者，退订后计数归零', () => {
    const drafts = createResourceDraftStore()
    const noteListener = vi.fn()
    const otherListener = vi.fn()
    const unsubscribe = drafts.subscribe(noteV1, noteListener)
    drafts.subscribe(otherNote, otherListener)

    drafts.set(noteV2, '更新')

    expect(noteListener).toHaveBeenCalledTimes(1)
    expect(otherListener).not.toHaveBeenCalled()
    expect(drafts.subscriberCount()).toBe(2)

    unsubscribe()
    expect(drafts.subscriberCount(noteV1)).toBe(0)
    expect(drafts.subscriberCount()).toBe(1)
  })
})

describe('存储边界', () => {
  it('不写 localStorage', () => {
    const drafts = createResourceDraftStore()
    drafts.set(noteV1, '草稿')
    drafts.markSaved(noteV1)

    expect(window.localStorage.length).toBe(0)
  })
})
