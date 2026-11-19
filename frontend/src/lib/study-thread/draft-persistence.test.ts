import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NotesApiError, type NoteRecord, type NoteWriteResult } from '@/lib/clients/notes'
import {
  STUDY_THREAD_DRAFT_KEY_PREFIX,
  createStudyThreadDraftStore,
  type DraftStorageLike,
  type PersistedDraftEntry,
} from './draft-persistence'

function noteFixture(overrides: Partial<NoteRecord> = {}): NoteRecord {
  return {
    id: 'note-1',
    title: '初始标题',
    bodyMarkdown: '初始正文',
    revision: 2,
    createdAt: '2026-11-18T00:00:00Z',
    updatedAt: '2026-11-18T00:00:00Z',
    deletedAt: null,
    folderId: null,
    ...overrides,
  }
}

function createMemoryStorage(): DraftStorageLike & { dump(): Record<string, string> } {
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

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('draft-persistence', () => {
  it('writes localStorage synchronously on edit and flushes on rapid switch before cleanup completes', async () => {
    const storage = createMemoryStorage()
    const putDeferred = deferred<NoteWriteResult>()
    const updateNote = vi.fn().mockReturnValue(putDeferred.promise)
    const store = createStudyThreadDraftStore({
      storage,
      updateNote,
      createIdempotencyKey: () => 'key-1',
      now: () => 1000,
    })

    const initial = noteFixture()
    store.hydrateFromServer('thread-1', initial)
    store.edit('thread-1', 'note-1', { body: '快速切页前刚打的末尾一句' })

    const raw = storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)
    expect(raw).not.toBeNull()
    const persisted = JSON.parse(raw!) as PersistedDraftEntry
    expect(persisted.body).toBe('快速切页前刚打的末尾一句')
    expect(persisted.baseRevision).toBe(2)
    expect(persisted.pendingIdempotencyKey).toBe('key-1')

    await vi.advanceTimersByTimeAsync(50)
    const flushPromise = store.flushIfDirty('note-1')
    expect(updateNote).toHaveBeenCalledTimes(1)
    expect(updateNote).toHaveBeenCalledWith('note-1', {
      expectedRevision: 2,
      idempotencyKey: 'key-1',
      title: '初始标题',
      bodyMarkdown: '快速切页前刚打的末尾一句',
    })

    putDeferred.resolve({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 3 },
      note: noteFixture({ bodyMarkdown: '快速切页前刚打的末尾一句', revision: 3 }),
    })
    await expect(flushPromise).resolves.toBe(3)

    const snap = store.getSnapshot('note-1')
    expect(snap.dirty).toBe(false)
    expect(snap.revision).toBe(3)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).toBeNull()
  })

  it('coalesces rapid edits in debounce window and drains in-flight edits sequentially with rebase', async () => {
    const storage = createMemoryStorage()
    let seq = 0
    const firstPut = deferred<NoteWriteResult>()
    const secondPut = deferred<NoteWriteResult>()
    const updateNote = vi
      .fn()
      .mockReturnValueOnce(firstPut.promise)
      .mockReturnValueOnce(secondPut.promise)

    const store = createStudyThreadDraftStore({
      storage,
      updateNote,
      createIdempotencyKey: () => `key-${++seq}`,
    })
    store.hydrateFromServer('thread-1', noteFixture({ revision: 2 }))

    store.edit('thread-1', 'note-1', { body: '第 1 句' })
    store.edit('thread-1', 'note-1', { body: '第 1 句 + 第 2 句' })
    store.edit('thread-1', 'note-1', { body: '第 1 句 + 第 2 句 + 第 3 句' })

    await vi.advanceTimersByTimeAsync(899)
    expect(updateNote).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    expect(updateNote).toHaveBeenCalledTimes(1)
    expect(updateNote.mock.calls[0]?.[1]).toMatchObject({
      expectedRevision: 2,
      bodyMarkdown: '第 1 句 + 第 2 句 + 第 3 句',
    })

    // While PUT #1 is in-flight, user keeps typing and then calls flush()
    store.edit('thread-1', 'note-1', { body: '在途新增第 4 句' })
    const drainPromise = store.flush('note-1')
    expect(updateNote).toHaveBeenCalledTimes(1)

    firstPut.resolve({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 3 },
      note: noteFixture({ bodyMarkdown: '第 1 句 + 第 2 句 + 第 3 句', revision: 3 }),
    })
    await Promise.resolve()
    await Promise.resolve()

    await waitMicrotasks()
    expect(updateNote).toHaveBeenCalledTimes(2)
    expect(updateNote.mock.calls[1]?.[1]).toMatchObject({
      expectedRevision: 3,
      bodyMarkdown: '在途新增第 4 句',
    })

    secondPut.resolve({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 4 },
      note: noteFixture({ bodyMarkdown: '在途新增第 4 句', revision: 4 }),
    })

    await expect(drainPromise).resolves.toBe(4)
    expect(store.getSnapshot('note-1').dirty).toBe(false)
    expect(store.getSnapshot('note-1').revision).toBe(4)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).toBeNull()
  })

  it('re-arms debounce cleanly if in-flight edits arrive without explicit second flush', async () => {
    const storage = createMemoryStorage()
    let seq = 0
    const firstPut = deferred<NoteWriteResult>()
    const updateNote = vi
      .fn()
      .mockReturnValueOnce(firstPut.promise)
      .mockResolvedValueOnce({
        status: 'applied',
        resourceIds: ['note-1'],
        revisions: { 'note-1': 4 },
        note: noteFixture({ bodyMarkdown: '尾段补充', revision: 4 }),
      })

    const store = createStudyThreadDraftStore({
      storage,
      updateNote,
      createIdempotencyKey: () => `key-${++seq}`,
    })
    store.hydrateFromServer('thread-1', noteFixture({ revision: 2 }))
    store.edit('thread-1', 'note-1', { body: '首段' })
    await vi.advanceTimersByTimeAsync(900)
    expect(updateNote).toHaveBeenCalledTimes(1)

    store.edit('thread-1', 'note-1', { body: '尾段补充' })
    firstPut.resolve({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 3 },
      note: noteFixture({ bodyMarkdown: '首段', revision: 3 }),
    })
    await waitMicrotasks()

    expect(store.getSnapshot('note-1').dirty).toBe(true)
    expect(store.getSnapshot('note-1').baseRevision).toBe(3)
    const persisted = JSON.parse(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)!) as PersistedDraftEntry
    expect(persisted.baseRevision).toBe(3)
    expect(persisted.body).toBe('尾段补充')

    await vi.advanceTimersByTimeAsync(900)
    expect(updateNote).toHaveBeenCalledTimes(2)
    expect(updateNote.mock.calls[1]?.[1]).toMatchObject({
      expectedRevision: 3,
      bodyMarkdown: '尾段补充',
    })
    expect(store.getSnapshot('note-1').dirty).toBe(false)
    expect(store.getSnapshot('note-1').revision).toBe(4)
  })

  it('skips redundant PUT if user reverts edit back to server snapshot before save', async () => {
    const storage = createMemoryStorage()
    const updateNote = vi.fn()
    const store = createStudyThreadDraftStore({ storage, updateNote })
    store.hydrateFromServer('thread-1', noteFixture({ title: 'T', bodyMarkdown: 'B', revision: 2 }))

    store.edit('thread-1', 'note-1', { body: 'B1' })
    expect(store.getSnapshot('note-1').dirty).toBe(true)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).not.toBeNull()

    store.edit('thread-1', 'note-1', { body: 'B' })
    expect(store.getSnapshot('note-1').dirty).toBe(false)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).toBeNull()

    await vi.advanceTimersByTimeAsync(1500)
    await expect(store.flush('note-1')).resolves.toBe(2)
    expect(updateNote).not.toHaveBeenCalled()
  })

  it('retains local draft and reuses the same idempotencyKey when retrying failed saves, and validates empty title', async () => {
    const storage = createMemoryStorage()
    let seq = 0
    const updateNote = vi
      .fn()
      .mockRejectedValueOnce(new NotesApiError(undefined, '服务暂时不可用（HTTP 503）', 503))
      .mockResolvedValueOnce({
        status: 'already_applied',
        resourceIds: ['note-1'],
        revisions: { 'note-1': 3 },
        note: noteFixture({ title: '新标题', bodyMarkdown: '有效草稿', revision: 3 }),
      })

    const store = createStudyThreadDraftStore({
      storage,
      updateNote,
      createIdempotencyKey: () => `idem-${++seq}`,
    })
    store.hydrateFromServer('thread-1', noteFixture({ revision: 2 }))

    // Empty title is blocked before PUT 422 while preserving body locally
    store.edit('thread-1', 'note-1', { title: '   ', body: '有效草稿' })
    await expect(store.flush('note-1')).resolves.toBeNull()
    expect(updateNote).not.toHaveBeenCalled()
    expect(store.getSnapshot('note-1').saveError).toContain('草稿标题不能为空')
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).not.toBeNull()

    // Restore valid title -> fails once on 503 -> retrySave reuses EXACT same idempotencyKey
    store.edit('thread-1', 'note-1', { title: '新标题' })
    await expect(store.flush('note-1')).resolves.toBeNull()
    expect(updateNote).toHaveBeenCalledTimes(1)
    const firstKey = updateNote.mock.calls[0]?.[1].idempotencyKey
    expect(store.getSnapshot('note-1').dirty).toBe(true)
    expect(store.getSnapshot('note-1').saveError).toContain('503')
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).not.toBeNull()

    await expect(store.retrySave('note-1')).resolves.toBe(3)
    expect(updateNote).toHaveBeenCalledTimes(2)
    expect(updateNote.mock.calls[1]?.[1].idempotencyKey).toBe(firstKey)
    expect(store.getSnapshot('note-1').dirty).toBe(false)
    expect(store.getSnapshot('note-1').revision).toBe(3)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).toBeNull()
  })

  it('recovers unsaved localStorage draft across restart/recreation, detects divergence, and handles quota/corrupt storage', async () => {
    const storage = createMemoryStorage()
    let seq = 0

    // Session 1: user writes draft, offline/unflushed before close
    const store1 = createStudyThreadDraftStore({
      storage,
      updateNote: vi.fn(),
      createIdempotencyKey: () => `persist-key-${++seq}`,
      now: () => 5000,
    })
    store1.hydrateFromServer('thread-1', noteFixture({ revision: 2 }))
    store1.edit('thread-1', 'note-1', { body: '关窗前未及发出的修改' })

    // Session 2a: brand new store instance at same server rev -> recovers and auto-syncs with original key
    const updateNote2 = vi.fn().mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 3 },
      note: noteFixture({ bodyMarkdown: '关窗前未及发出的修改', revision: 3 }),
    })
    const store2 = createStudyThreadDraftStore({
      storage,
      updateNote: updateNote2,
      createIdempotencyKey: () => `unused-${++seq}`,
    })
    const hydrated = store2.hydrateFromServer('thread-1', noteFixture({ revision: 2 }))
    expect(hydrated.body).toBe('关窗前未及发出的修改')
    expect(hydrated.recoveredFromLocal).toBe(true)
    await waitMicrotasks()
    expect(updateNote2).toHaveBeenCalledWith('note-1', {
      expectedRevision: 2,
      idempotencyKey: 'persist-key-1',
      title: '初始标题',
      bodyMarkdown: '关窗前未及发出的修改',
    })
    expect(store2.getSnapshot('note-1').dirty).toBe(false)
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-1`)).toBeNull()

    // Session 2b: diverged revision on restart -> MUST NOT auto-save, enters conflict mode
    storage.setItem(
      `${STUDY_THREAD_DRAFT_KEY_PREFIX}note-2`,
      JSON.stringify({
        version: 1,
        threadId: 'thread-2',
        noteId: 'note-2',
        title: '本地标题',
        body: '本地未提交草稿',
        baseRevision: 2,
        pendingIdempotencyKey: 'key-div',
        updatedAt: 9000,
      } satisfies PersistedDraftEntry),
    )
    const updateNote3 = vi.fn().mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-2'],
      revisions: { 'note-2': 6 },
      note: noteFixture({ id: 'note-2', title: '本地标题', bodyMarkdown: '本地未提交草稿', revision: 6 }),
    })
    const store3 = createStudyThreadDraftStore({ storage, updateNote: updateNote3 })
    const conflictHydrated = store3.hydrateFromServer(
      'thread-2',
      noteFixture({ id: 'note-2', title: '服务端新标题', bodyMarkdown: '服务端 rev.5 内容', revision: 5 }),
    )
    expect(conflictHydrated.body).toBe('本地未提交草稿')
    expect(conflictHydrated.conflictRevision).toBe(5)
    expect(conflictHydrated.recoveredFromLocal).toBe(true)
    expect(updateNote3).not.toHaveBeenCalled()
    await expect(store3.flush('note-2')).resolves.toBeNull()
    expect(updateNote3).not.toHaveBeenCalled()

    await expect(store3.saveLocalOverConflict('note-2')).resolves.toBe(6)
    expect(updateNote3).toHaveBeenCalledWith(
      'note-2',
      expect.objectContaining({
        expectedRevision: 5,
        title: '本地标题',
        bodyMarkdown: '本地未提交草稿',
      }),
    )
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-2`)).toBeNull()

    // Corrupt JSON is cleaned cleanly without throwing
    storage.setItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-3`, '{bad-json')
    const safeClean = store3.hydrateFromServer('thread-3', noteFixture({ id: 'note-3', revision: 1 }))
    expect(safeClean.body).toBe('初始正文')
    expect(storage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-3`)).toBeNull()

    // QuotaExceeded storage degrades to in-memory with localFallbackError instead of blocking edits
    const fullStorage: DraftStorageLike = {
      getItem: () => null,
      setItem: () => {
        throw new DOMException('QuotaExceededError')
      },
      removeItem: () => undefined,
    }
    const updateNote4 = vi.fn().mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-4'],
      revisions: { 'note-4': 2 },
      note: noteFixture({ id: 'note-4', bodyMarkdown: '无本地缓存仍可编辑保存', revision: 2 }),
    })
    const store4 = createStudyThreadDraftStore({ storage: fullStorage, updateNote: updateNote4 })
    store4.hydrateFromServer('thread-4', noteFixture({ id: 'note-4', revision: 1 }))
    store4.edit('thread-4', 'note-4', { body: '无本地缓存仍可编辑保存' })
    expect(store4.getSnapshot('note-4').localFallbackError).toContain('缓存空间不足')
    await expect(store4.flush('note-4')).resolves.toBe(2)
    expect(updateNote4).toHaveBeenCalledTimes(1)
  })

  it('handles 409 without currentRevision details via getNote fallback and isolates out-of-order / cross-note responses', async () => {
    const storage = createMemoryStorage()
    const putA = deferred<NoteWriteResult>()
    const updateNote = vi
      .fn()
      // 1. note-a slow PUT
      .mockReturnValueOnce(putA.promise)
      // 2. note-b fast PUT
      .mockResolvedValueOnce({
        status: 'applied',
        resourceIds: ['note-b'],
        revisions: { 'note-b': 2 },
        note: noteFixture({ id: 'note-b', bodyMarkdown: 'B 新内容', revision: 2 }),
      })
      // 3. note-a 409 conflict without details.currentRevision, then retry over fetched rev.7
      .mockRejectedValueOnce(new NotesApiError('REVISION_CONFLICT', '版本冲突', 409))
      .mockResolvedValueOnce({
        status: 'applied',
        resourceIds: ['note-a'],
        revisions: { 'note-a': 8 },
        note: noteFixture({ id: 'note-a', bodyMarkdown: 'A 覆盖内容', revision: 8 }),
      })
    const getNote = vi.fn().mockResolvedValue(
      noteFixture({ id: 'note-a', title: '服务端标题', bodyMarkdown: 'rev7 正文', revision: 7 }),
    )

    const store = createStudyThreadDraftStore({ storage, updateNote, getNote })
    store.hydrateFromServer('thread-a', noteFixture({ id: 'note-a', revision: 2 }))
    store.hydrateFromServer('thread-b', noteFixture({ id: 'note-b', revision: 1 }))

    // Start slow PUT for note-a, then edit & flush note-b immediately
    store.edit('thread-a', 'note-a', { body: 'A 待存' })
    const flushA = store.flush('note-a')

    store.edit('thread-b', 'note-b', { body: 'B 新内容' })
    await expect(store.flush('note-b')).resolves.toBe(2)
    expect(store.getSnapshot('note-b').body).toBe('B 新内容')

    // Late resolution of note-a does not corrupt note-b
    putA.resolve({
      status: 'applied',
      resourceIds: ['note-a'],
      revisions: { 'note-a': 3 },
      note: noteFixture({ id: 'note-a', bodyMarkdown: 'A 待存', revision: 3 }),
    })
    await expect(flushA).resolves.toBe(3)
    expect(store.getSnapshot('note-b').body).toBe('B 新内容')
    expect(store.getSnapshot('note-b').revision).toBe(2)

    // Out-of-order stale GET for note-a (rev 2 < confirmed rev 3) is ignored
    store.hydrateFromServer('thread-a', noteFixture({ id: 'note-a', bodyMarkdown: '旧服务端正文', revision: 2 }))
    expect(store.getSnapshot('note-a').revision).toBe(3)
    expect(store.getSnapshot('note-a').body).toBe('A 待存')

    // 409 without currentRevision -> hasConflict=true pauses auto-save, flush/retrySave blocked, then saveLocalOverConflict calls getNote and writes rev 8
    store.edit('thread-a', 'note-a', { body: 'A 覆盖内容' })
    await expect(store.flush('note-a')).resolves.toBeNull()
    expect(store.getSnapshot('note-a')).toMatchObject({
      hasConflict: true,
      conflictRevision: null,
    })
    expect(store.getSnapshot('note-a').saveError).toContain('版本已更新')
    await expect(store.flush('note-a')).resolves.toBeNull()
    await expect(store.retrySave('note-a')).resolves.toBeNull()
    expect(updateNote).toHaveBeenCalledTimes(3)
    await expect(store.saveLocalOverConflict('note-a')).resolves.toBe(8)
    expect(getNote).toHaveBeenCalledWith('note-a')
    expect(updateNote.mock.calls[3]?.[1]).toMatchObject({
      expectedRevision: 7,
      bodyMarkdown: 'A 覆盖内容',
    })
  })

  it('does not overwrite newer post-discard edits when a late in-flight PUT settles', async () => {
    const storage = createMemoryStorage()
    const slowPut = deferred<NoteWriteResult>()
    const updateNote = vi.fn().mockReturnValueOnce(slowPut.promise)
    const store = createStudyThreadDraftStore({ storage, updateNote })

    store.hydrateFromServer('thread-1', noteFixture({ title: '原文标题', bodyMarkdown: '原文正文', revision: 2 }))
    store.edit('thread-1', 'note-1', { body: '准备放弃的修改' })
    const p = store.flush('note-1')

    const discarded = store.discardLocal('note-1')
    expect(discarded.body).toBe('原文正文')
    expect(discarded.dirty).toBe(false)

    // User immediately types replacement text before slowPut settles
    store.edit('thread-1', 'note-1', { body: '放弃后重新写的正文' })

    slowPut.resolve({
      status: 'applied',
      resourceIds: ['note-1'],
      revisions: { 'note-1': 3 },
      note: noteFixture({ title: '原文标题', bodyMarkdown: '准备放弃的修改', revision: 3 }),
    })
    await expect(p).resolves.toBeNull()

    const snap = store.getSnapshot('note-1')
    expect(snap.dirty).toBe(true)
    expect(snap.revision).toBe(3)
    expect(snap.body).toBe('放弃后重新写的正文')
  })
})

async function waitMicrotasks() {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve()
  }
}
