import { describe, expect, it } from 'vitest'

import {
  MAX_PERSISTED_PRACTICE_DRAFTS,
  PRACTICE_DRAFT_KEY_PREFIX,
  clearPracticeDraft,
  clearPracticeDraftsForThread,
  practiceDraftStorageKey,
  readPracticeDraft,
  readPracticeDraftState,
  writePracticeDraft,
  type PracticeDraftStorageLike,
} from './practice-draft-persistence'

function memoryStorage(): PracticeDraftStorageLike & { dump(): Record<string, string> } {
  const data = new Map<string, string>()
  return {
    get length() {
      return data.size
    },
    key(index: number) {
      return [...data.keys()][index] ?? null
    },
    getItem(key: string) {
      return data.get(key) ?? null
    },
    setItem(key: string, value: string) {
      data.set(key, value)
    },
    removeItem(key: string) {
      data.delete(key)
    },
    dump() {
      return Object.fromEntries(data.entries())
    },
  }
}

const SCOPE = {
  workspaceId: 'ws-a',
  threadId: 'thread-a',
  packKey: 'id:pack-a',
}

describe('practice-draft-persistence', () => {
  it('按工作区、线程、题包身份读写并隔离，未知题包身份读写为空操作', () => {
    const storage = memoryStorage()
    expect(writePracticeDraft(SCOPE, { picks: { 'item-1': ['A'] }, texts: { 'item-2': '草稿' } }, { storage })).toBe(true)

    expect(readPracticeDraft(SCOPE, { storage })).toEqual({
      picks: { 'item-1': ['A'] },
      texts: { 'item-2': '草稿' },
    })
    expect(readPracticeDraft({ ...SCOPE, workspaceId: 'ws-b' }, { storage })).toBeNull()
    expect(readPracticeDraft({ ...SCOPE, threadId: 'thread-b' }, { storage })).toBeNull()
    expect(readPracticeDraft({ ...SCOPE, packKey: 'id:pack-b' }, { storage })).toBeNull()

    expect(writePracticeDraft({ ...SCOPE, packKey: '' }, { picks: { 'item-1': ['A'] }, texts: {} }, { storage })).toBe(false)
    expect(storage.dump()).toHaveProperty(practiceDraftStorageKey(SCOPE))
    expect(Object.keys(storage.dump())).toHaveLength(1)
  })

  it('过滤题包外题目与已失效选项键，损坏或身份不符的条目会被丢弃', () => {
    const storage = memoryStorage()
    writePracticeDraft(
      SCOPE,
      {
        picks: { 'item-1': ['A', 'B'], 'item-old': ['A'] },
        texts: { 'item-2': '保留', 'item-old': '无关' },
      },
      { storage },
    )
    expect(
      readPracticeDraft(SCOPE, { storage, itemIds: new Set(['item-1', 'item-2']) }),
    ).toEqual({
      picks: { 'item-1': ['A', 'B'] },
      texts: { 'item-2': '保留' },
    })

    const key = practiceDraftStorageKey(SCOPE)
    storage.setItem(key, JSON.stringify({ ...JSON.parse(storage.getItem(key)!), threadId: 'other' }))
    expect(readPracticeDraft(SCOPE, { storage })).toBeNull()
    expect(storage.getItem(key)).toBeNull()

    storage.setItem(key, '{not-json')
    expect(readPracticeDraft(SCOPE, { storage })).toBeNull()
    expect(storage.getItem(key)).toBeNull()
  })

  it('已使用提示事实与草稿同 scope 持久化，空草稿仍保留提示且不串 scope', () => {
    const storage = memoryStorage()
    expect(
      writePracticeDraft(SCOPE, { picks: {}, texts: {} }, { storage, hintExposed: true }),
    ).toBe(true)
    expect(readPracticeDraft(SCOPE, { storage })).toBeNull()
    expect(readPracticeDraftState(SCOPE, { storage })).toEqual({
      picks: {},
      texts: {},
      hintExposed: true,
    })
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:other' }, { storage })).toBeNull()
    expect(readPracticeDraftState({ ...SCOPE, threadId: 'thread-other' }, { storage })).toBeNull()

    writePracticeDraft(
      SCOPE,
      { picks: { 'item-1': ['A'] }, texts: {} },
      { storage, hintExposed: true },
    )
    expect(readPracticeDraftState(SCOPE, { storage })).toEqual({
      picks: { 'item-1': ['A'] },
      texts: {},
      hintExposed: true,
    })
    clearPracticeDraft(SCOPE, { storage })
    expect(readPracticeDraftState(SCOPE, { storage })).toBeNull()
  })

  it('超过上限时驱逐最旧练习草稿，保留当前写入', () => {
    const storage = memoryStorage()
    for (let index = 0; index <= MAX_PERSISTED_PRACTICE_DRAFTS; index += 1) {
      writePracticeDraft(
        { ...SCOPE, packKey: `id:pack-${index}` },
        { picks: { 'item-1': ['A'] }, texts: {} },
        { storage, now: () => index },
      )
    }
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:pack-0' }, { storage })).toBeNull()
    expect(
      readPracticeDraftState(
        { ...SCOPE, packKey: `id:pack-${MAX_PERSISTED_PRACTICE_DRAFTS}` },
        { storage },
      ),
    ).not.toBeNull()
    expect(Object.keys(storage.dump())).toHaveLength(MAX_PERSISTED_PRACTICE_DRAFTS)
  })

  it('存储不可用或写入抛错时不虚报持久化，也不抛错', () => {
    expect(readPracticeDraft(SCOPE, { storage: null })).toBeNull()
    expect(writePracticeDraft(SCOPE, { picks: { 'item-1': ['A'] }, texts: {} }, { storage: null })).toBe(false)
    expect(() => clearPracticeDraft(SCOPE, { storage: null })).not.toThrow()

    const throwing: PracticeDraftStorageLike = {
      length: 0,
      key: () => null,
      getItem() {
        throw new Error('blocked')
      },
      setItem() {
        throw new Error('blocked')
      },
      removeItem() {
        throw new Error('blocked')
      },
    }
    expect(readPracticeDraft(SCOPE, { storage: throwing })).toBeNull()
    expect(writePracticeDraft(SCOPE, { picks: { 'item-1': ['A'] }, texts: {} }, { storage: throwing })).toBe(false)
    expect(() => clearPracticeDraft(SCOPE, { storage: throwing })).not.toThrow()
  })

  it('配额抛错时逐条驱逐最旧草稿，保留其他线程直到写入成功', () => {
    const data = new Map<string, string>()
    let maxEntries = 2
    const storage: PracticeDraftStorageLike = {
      get length() {
        return data.size
      },
      key(index: number) {
        return [...data.keys()][index] ?? null
      },
      getItem(key: string) {
        return data.get(key) ?? null
      },
      setItem(key: string, value: string) {
        if (!data.has(key) && data.size >= maxEntries) throw new Error('QuotaExceededError')
        data.set(key, value)
      },
      removeItem(key: string) {
        data.delete(key)
      },
    }
    writePracticeDraft({ ...SCOPE, packKey: 'id:old' }, { picks: { 'item-1': ['A'] }, texts: {} }, { storage, now: () => 1 })
    writePracticeDraft({ ...SCOPE, packKey: 'id:mid' }, { picks: { 'item-1': ['A'] }, texts: {} }, { storage, now: () => 2 })
    expect(
      writePracticeDraft({ ...SCOPE, packKey: 'id:new' }, { picks: { 'item-1': ['B'] }, texts: {} }, { storage, now: () => 3 }),
    ).toBe(true)
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:old' }, { storage })).toBeNull()
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:mid' }, { storage })).not.toBeNull()
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:new' }, { storage })).not.toBeNull()
    expect(data.size).toBe(2)

    maxEntries = 1
    writePracticeDraft({ ...SCOPE, packKey: 'id:newest' }, { picks: { 'item-1': ['C'] }, texts: {} }, { storage, now: () => 4 })
    expect(readPracticeDraftState({ ...SCOPE, packKey: 'id:newest' }, { storage })).not.toBeNull()
    expect(data.size).toBe(1)

    maxEntries = 0
    expect(
      writePracticeDraft({ ...SCOPE, packKey: 'id:impossible' }, { picks: { 'item-1': ['D'] }, texts: {} }, { storage }),
    ).toBe(false)
  })

  it('清理只移除指定线程的草稿，不碰其他线程', () => {
    const storage = memoryStorage()
    writePracticeDraft(SCOPE, { picks: { 'item-1': ['A'] }, texts: {} }, { storage })
    writePracticeDraft(
      { ...SCOPE, threadId: 'thread-b' },
      { picks: { 'item-1': ['B'] }, texts: {} },
      { storage },
    )
    clearPracticeDraftsForThread(SCOPE.workspaceId, SCOPE.threadId, { storage })
    expect(readPracticeDraft(SCOPE, { storage })).toBeNull()
    expect(readPracticeDraft({ ...SCOPE, threadId: 'thread-b' }, { storage })).toEqual({
      picks: { 'item-1': ['B'] },
      texts: {},
    })
    expect(Object.keys(storage.dump()).every((key) => key.startsWith(PRACTICE_DRAFT_KEY_PREFIX))).toBe(true)
  })
})
