import { useCallback, useSyncExternalStore } from 'react'

import {
  NotesApiError,
  getNote as notesGetNote,
  isRevisionConflict,
  updateNote as notesUpdateNote,
  type NoteRecord,
  type NoteWriteResult,
  type UpdateNoteInput,
} from '@/lib/clients/notes'
import { nextIdempotencyKey } from '@/lib/clients/study-threads'

export const STUDY_THREAD_DRAFT_KEY_PREFIX = 'zhifan.study-thread.draft:v1:'
export const DEFAULT_DRAFT_AUTOSAVE_MS = 900
export const MAX_PERSISTED_DRAFTS = 50

export type DraftStorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> & {
  length?: number
  key?: (index: number) => string | null
}

export type PersistedDraftEntry = {
  version: 1
  threadId: string
  noteId: string
  title: string
  body: string
  baseRevision: number
  pendingIdempotencyKey: string
  updatedAt: number
}

export type StudyThreadDraftSnapshot = {
  readonly noteId: string | null
  readonly title: string
  readonly body: string
  readonly revision: number | null
  readonly baseRevision: number | null
  readonly dirty: boolean
  readonly saving: boolean
  readonly saveError: string | null
  readonly hasConflict: boolean
  readonly conflictRevision: number | null
  readonly recoveredFromLocal: boolean
  readonly localFallbackError: string | null
}

export const EMPTY_DRAFT_SNAPSHOT: StudyThreadDraftSnapshot = Object.freeze({
  noteId: null,
  title: '',
  body: '',
  revision: null,
  baseRevision: null,
  dirty: false,
  saving: false,
  saveError: null,
  hasConflict: false,
  conflictRevision: null,
  recoveredFromLocal: false,
  localFallbackError: null,
})

export type DraftPersistenceDeps = {
  updateNote?: (noteId: string, input: UpdateNoteInput) => Promise<NoteWriteResult>
  getNote?: (noteId: string) => Promise<NoteRecord>
  createIdempotencyKey?: (prefix?: string) => string
  /**
   * 省略或传 `undefined` 时在每次读写动态解析 `window.localStorage`（兼容单测 spy/替换）；
   * 传 `null` 显式关闭本地存储兜底。
   */
  storage?: DraftStorageLike | null
  debounceMs?: number
  now?: () => number
}

type InternalDraftRecord = {
  threadId: string
  noteId: string
  title: string
  body: string
  serverTitle: string
  serverBody: string
  confirmedRevision: number
  baseRevision: number
  dirty: boolean
  saving: boolean
  saveError: string | null
  hasConflict: boolean
  conflictRevision: number | null
  recoveredFromLocal: boolean
  localFallbackError: string | null
  pendingIdempotencyKey: string | null
  editSeq: number
  generation: number
  flushRequested: boolean
  timer: ReturnType<typeof setTimeout> | null
  inFlightPromise: Promise<number | null> | null
}

export type StudyThreadDraftStore = {
  hydrateFromServer(threadId: string, note: NoteRecord): StudyThreadDraftSnapshot
  edit(threadId: string, noteId: string, patch: { title?: string; body?: string }): void
  flush(noteId: string): Promise<number | null>
  flushIfDirty(noteId: string): Promise<number | null>
  retrySave(noteId: string): Promise<number | null>
  saveLocalOverConflict(noteId: string): Promise<number | null>
  discardLocal(noteId: string): StudyThreadDraftSnapshot
  getSnapshot(noteId: string | null): StudyThreadDraftSnapshot
  subscribe(noteId: string, listener: () => void): () => void
  resetForTests(): void
}

function draftStorageKey(noteId: string): string {
  return `${STUDY_THREAD_DRAFT_KEY_PREFIX}${noteId}`
}

function defaultStorage(): DraftStorageLike | null {
  try {
    return typeof globalThis !== 'undefined' && 'localStorage' in globalThis
      ? (globalThis.localStorage ?? null)
      : null
  } catch {
    return null
  }
}

function isPersistedDraftEntry(value: unknown, expectedNoteId: string): value is PersistedDraftEntry {
  if (!value || typeof value !== 'object') return false
  const record = value as Record<string, unknown>
  return (
    record.version === 1 &&
    typeof record.threadId === 'string' &&
    record.threadId.length > 0 &&
    record.noteId === expectedNoteId &&
    typeof record.title === 'string' &&
    typeof record.body === 'string' &&
    typeof record.baseRevision === 'number' &&
    Number.isInteger(record.baseRevision) &&
    record.baseRevision >= 1 &&
    typeof record.pendingIdempotencyKey === 'string' &&
    record.pendingIdempotencyKey.length > 0 &&
    typeof record.updatedAt === 'number' &&
    Number.isFinite(record.updatedAt)
  )
}

function collectPersistedKeys(storage: DraftStorageLike): Array<{ key: string; updatedAt: number }> {
  if (typeof storage.length !== 'number' || typeof storage.key !== 'function') {
    return []
  }
  const items: Array<{ key: string; updatedAt: number }> = []
  for (let index = 0; index < storage.length; index += 1) {
    let key: string | null
    try {
      key = storage.key(index)
    } catch {
      continue
    }
    if (!key || !key.startsWith(STUDY_THREAD_DRAFT_KEY_PREFIX)) continue
    const noteId = key.slice(STUDY_THREAD_DRAFT_KEY_PREFIX.length)
    let updatedAt = 0
    try {
      const raw = storage.getItem(key)
      if (raw) {
        const parsed: unknown = JSON.parse(raw)
        if (isPersistedDraftEntry(parsed, noteId)) {
          updatedAt = parsed.updatedAt
        }
      }
    } catch {
      updatedAt = 0
    }
    items.push({ key, updatedAt })
  }
  items.sort((a, b) => a.updatedAt - b.updatedAt)
  return items
}

function snapshotsEqual(a: StudyThreadDraftSnapshot, b: StudyThreadDraftSnapshot): boolean {
  return (
    a.noteId === b.noteId &&
    a.title === b.title &&
    a.body === b.body &&
    a.revision === b.revision &&
    a.baseRevision === b.baseRevision &&
    a.dirty === b.dirty &&
    a.saving === b.saving &&
    a.saveError === b.saveError &&
    a.hasConflict === b.hasConflict &&
    a.conflictRevision === b.conflictRevision &&
    a.recoveredFromLocal === b.recoveredFromLocal &&
    a.localFallbackError === b.localFallbackError
  )
}

function toSnapshot(entry: InternalDraftRecord): StudyThreadDraftSnapshot {
  return Object.freeze({
    noteId: entry.noteId,
    title: entry.title,
    body: entry.body,
    revision: entry.confirmedRevision,
    baseRevision: entry.baseRevision,
    dirty: entry.dirty,
    saving: entry.saving,
    saveError: entry.saveError,
    hasConflict: entry.hasConflict,
    conflictRevision: entry.conflictRevision,
    recoveredFromLocal: entry.recoveredFromLocal,
    localFallbackError: entry.localFallbackError,
  })
}

export function createStudyThreadDraftStore(deps: DraftPersistenceDeps = {}): StudyThreadDraftStore {
  const updateNoteFn = deps.updateNote ?? notesUpdateNote
  const getNoteFn = deps.getNote ?? notesGetNote
  const createKeyFn = deps.createIdempotencyKey ?? nextIdempotencyKey
  const debounceMs = deps.debounceMs ?? DEFAULT_DRAFT_AUTOSAVE_MS
  const nowFn = deps.now ?? (() => Date.now())

  const entries = new Map<string, InternalDraftRecord>()
  const snapshots = new Map<string, StudyThreadDraftSnapshot>()
  const listeners = new Map<string, Set<() => void>>()

  function resolveStorage(): DraftStorageLike | null {
    if (deps.storage === null) return null
    if (deps.storage !== undefined) return deps.storage
    return defaultStorage()
  }

  function clearTimer(entry: InternalDraftRecord): void {
    if (entry.timer !== null) {
      clearTimeout(entry.timer)
      entry.timer = null
    }
  }

  function syncSnapshotAndNotify(noteId: string): StudyThreadDraftSnapshot {
    const entry = entries.get(noteId)
    const nextSnapshot = entry ? toSnapshot(entry) : EMPTY_DRAFT_SNAPSHOT
    const prevSnapshot = snapshots.get(noteId)
    if (!entry) {
      snapshots.delete(noteId)
    } else if (prevSnapshot && snapshotsEqual(prevSnapshot, nextSnapshot)) {
      return prevSnapshot
    } else {
      snapshots.set(noteId, nextSnapshot)
    }

    const noteListeners = listeners.get(noteId)
    if (noteListeners && noteListeners.size > 0) {
      for (const listener of [...noteListeners]) {
        listener()
      }
    }
    return nextSnapshot
  }

  function removeLocalDraft(noteId: string): void {
    const storage = resolveStorage()
    if (!storage) return
    try {
      storage.removeItem(draftStorageKey(noteId))
    } catch {
      // 禁用存储或隐私模式下清理失败不阻塞主流程。
    }
  }

  function readLocalDraft(noteId: string): PersistedDraftEntry | null {
    const storage = resolveStorage()
    if (!storage) return null
    const key = draftStorageKey(noteId)
    let raw: string | null
    try {
      raw = storage.getItem(key)
    } catch {
      return null
    }
    if (raw === null) return null
    try {
      const parsed: unknown = JSON.parse(raw)
      if (isPersistedDraftEntry(parsed, noteId)) {
        return parsed
      }
    } catch {
      // 损坏的本地 JSON 兜底记录直接淘汰，避免卡死加载。
    }
    removeLocalDraft(noteId)
    return null
  }

  function evictExcessDrafts(storage: DraftStorageLike, excludeKey: string, maxKeep: number): void {
    const existing = collectPersistedKeys(storage).filter((item) => item.key !== excludeKey)
    let over = existing.length - maxKeep
    for (const item of existing) {
      if (over <= 0) break
      try {
        storage.removeItem(item.key)
      } catch {
        // 忽略清理异常，继续尝试后续条。
      }
      over -= 1
    }
  }

  function persistLocalDraft(entry: InternalDraftRecord): void {
    const storage = resolveStorage()
    if (!storage) {
      entry.localFallbackError = null
      return
    }
    const key = draftStorageKey(entry.noteId)
    const keyToUse = entry.pendingIdempotencyKey ?? createKeyFn('thread-note-save')
    entry.pendingIdempotencyKey = keyToUse

    const payload: PersistedDraftEntry = {
      version: 1,
      threadId: entry.threadId,
      noteId: entry.noteId,
      title: entry.title,
      body: entry.body,
      baseRevision: entry.baseRevision,
      pendingIdempotencyKey: keyToUse,
      updatedAt: nowFn(),
    }
    const serialized = JSON.stringify(payload)

    evictExcessDrafts(storage, key, MAX_PERSISTED_DRAFTS - 1)
    try {
      storage.setItem(key, serialized)
      entry.localFallbackError = null
    } catch {
      // 配额触发时先尝试回收更旧的未提交草稿，再重试一次。
      evictExcessDrafts(storage, key, 0)
      try {
        storage.setItem(key, serialized)
        entry.localFallbackError = null
      } catch {
        entry.localFallbackError =
          '本地草稿缓存空间不足，当前修改暂存在内存中，请保持页面开启并点击「立即保存」。'
      }
    }
  }

  function scheduleDebounce(entry: InternalDraftRecord): void {
    clearTimer(entry)
    if (!entry.dirty || entry.hasConflict) return
    const noteId = entry.noteId
    entry.timer = setTimeout(() => {
      entry.timer = null
      void runSaveLoop(noteId, false)
    }, debounceMs)
  }

  function runSaveLoop(noteId: string, flushAll: boolean): Promise<number | null> {
    const entry = entries.get(noteId)
    if (!entry) return Promise.resolve(null)

    if (flushAll) {
      clearTimer(entry)
      entry.flushRequested = true
    }

    if (entry.inFlightPromise) {
      return entry.inFlightPromise
    }

    if (!entry.dirty) {
      entry.flushRequested = false
      return Promise.resolve(entry.confirmedRevision)
    }

    if (entry.hasConflict) {
      entry.flushRequested = false
      return Promise.resolve(null)
    }

    if (entry.title.trim() === '') {
      entry.flushRequested = false
      entry.saveError = '草稿标题不能为空，请填写标题后再保存。'
      syncSnapshotAndNotify(noteId)
      return Promise.resolve(null)
    }

    let loopPromise: Promise<number | null> | null = null
    loopPromise = (async () => {
      try {
        while (true) {
          const current = entries.get(noteId)
          if (!current || !current.dirty) {
            return current ? current.confirmedRevision : null
          }
          if (current.hasConflict) {
            current.flushRequested = false
            current.saving = false
            syncSnapshotAndNotify(noteId)
            return null
          }
          if (current.title.trim() === '') {
            current.flushRequested = false
            current.saving = false
            current.saveError = '草稿标题不能为空，请填写标题后再保存。'
            syncSnapshotAndNotify(noteId)
            return null
          }

          clearTimer(current)
          // 消费当前 flush 意图；若在途期间又有新编辑或再次调用 flush，循环末尾据此决定立即 drain 还是防抖。
          current.flushRequested = false

          const snapGeneration = current.generation
          const snapEditSeq = current.editSeq
          const snapTitle = current.title
          const snapBody = current.body
          const expectedRevision = current.baseRevision
          const idempotencyKey =
            current.pendingIdempotencyKey ?? createKeyFn('thread-note-save')
          current.pendingIdempotencyKey = idempotencyKey
          persistLocalDraft(current)

          current.saving = true
          current.saveError = null
          syncSnapshotAndNotify(noteId)

          try {
            const res = await updateNoteFn(noteId, {
              expectedRevision,
              idempotencyKey,
              title: snapTitle,
              bodyMarkdown: snapBody,
            })

            const latest = entries.get(noteId)
            if (!latest) return res.note.revision

            const nextRev = res.note.revision
            latest.confirmedRevision = Math.max(latest.confirmedRevision, nextRev)
            latest.serverTitle = res.note.title
            latest.serverBody = res.note.bodyMarkdown

            if (latest.generation !== snapGeneration) {
              // 在途期间用户已显式放弃本地草稿并重置为服务端基准，丢弃过期写入对编辑态的回写。
              if (!latest.dirty) {
                latest.baseRevision = latest.confirmedRevision
                latest.title = latest.serverTitle
                latest.body = latest.serverBody
              } else if (!latest.hasConflict && latest.baseRevision < nextRev) {
                // 放弃后用户又基于本地写了新内容：将基线顺延到刚落盘的最新服务端版本并续签幂等键，避免假 409。
                latest.baseRevision = latest.confirmedRevision
                latest.pendingIdempotencyKey = createKeyFn('thread-note-save')
                persistLocalDraft(latest)
              }
              latest.saving = false
              latest.flushRequested = false
              syncSnapshotAndNotify(noteId)
              return null
            }

            latest.baseRevision = nextRev

            if (latest.editSeq === snapEditSeq) {
              latest.dirty = false
              latest.recoveredFromLocal = false
              latest.pendingIdempotencyKey = null
              latest.saving = false
              latest.saveError = null
              latest.flushRequested = false
              removeLocalDraft(noteId)
              syncSnapshotAndNotify(noteId)
              return nextRev
            }

            // 在途期间有新输入：将后续文本 rebase 到最新 revision 并立即更新本地兜底。
            latest.pendingIdempotencyKey = createKeyFn('thread-note-save')
            persistLocalDraft(latest)

            if (latest.flushRequested) {
              continue
            }

            latest.saving = false
            scheduleDebounce(latest)
            syncSnapshotAndNotify(noteId)
            return nextRev
          } catch (reason: unknown) {
            const latest = entries.get(noteId)
            if (!latest) return null

            latest.saving = false
            latest.flushRequested = false

            if (latest.generation !== snapGeneration) {
              syncSnapshotAndNotify(noteId)
              return null
            }

            if (isRevisionConflict(reason)) {
              const currentRevision =
                typeof reason.details?.currentRevision === 'number'
                  ? reason.details.currentRevision
                  : null
              latest.hasConflict = true
              latest.conflictRevision = currentRevision
              if (currentRevision !== null) {
                latest.confirmedRevision = Math.max(latest.confirmedRevision, currentRevision)
              }
              latest.saveError =
                currentRevision !== null
                  ? `作品草稿已在别处保存至 rev.${currentRevision}（本地草稿基于 rev.${expectedRevision}），可选择「用当前草稿保存为新版本」或「重新载入最新草稿」。`
                  : '作品草稿版本已更新，可选择「用当前草稿保存为新版本」或「重新载入最新草稿」。'
              clearTimer(latest)
              persistLocalDraft(latest)
              syncSnapshotAndNotify(noteId)
              return null
            }

            if (reason instanceof NotesApiError && reason.code === 'IDEMPOTENCY_CONFLICT') {
              // 极端并发下同键冲突：轮换幂等键供下次显式重试。
              latest.pendingIdempotencyKey = createKeyFn('thread-note-save')
            }
            // 网络超时/5xx 保持原 pendingIdempotencyKey 不变，重试时可命中服务端 already_applied。
            persistLocalDraft(latest)
            latest.saveError =
              reason instanceof Error && reason.message ? reason.message : '保存草稿失败，请重试。'
            syncSnapshotAndNotify(noteId)
            return null
          }
        }
      } finally {
        const latest = entries.get(noteId)
        if (latest && latest.inFlightPromise === loopPromise) {
          latest.inFlightPromise = null
        }
      }
    })()

    entry.inFlightPromise = loopPromise
    return loopPromise
  }

  return {
    hydrateFromServer(threadId: string, note: NoteRecord): StudyThreadDraftSnapshot {
      const existing = entries.get(note.id)

      if (existing) {
        // 防乱序旧 GET 覆盖已确认的更高 revision。
        if (note.revision < existing.confirmedRevision) {
          return syncSnapshotAndNotify(note.id)
        }

        existing.threadId = threadId

        if (existing.inFlightPromise) {
          if (note.revision > existing.confirmedRevision) {
            existing.confirmedRevision = note.revision
            existing.serverTitle = note.title
            existing.serverBody = note.bodyMarkdown
          }
          return syncSnapshotAndNotify(note.id)
        }

        existing.confirmedRevision = note.revision
        existing.serverTitle = note.title
        existing.serverBody = note.bodyMarkdown

        if (!existing.dirty) {
          existing.title = note.title
          existing.body = note.bodyMarkdown
          existing.baseRevision = note.revision
          existing.saveError = null
          existing.hasConflict = false
          existing.conflictRevision = null
          existing.recoveredFromLocal = false
          existing.pendingIdempotencyKey = null
          removeLocalDraft(note.id)
          return syncSnapshotAndNotify(note.id)
        }

        // 内存中仍有未提交草稿：若服务端正文标题已完全一致，则安全收口为干净态。
        if (existing.title === note.title && existing.body === note.bodyMarkdown) {
          clearTimer(existing)
          existing.baseRevision = note.revision
          existing.dirty = false
          existing.recoveredFromLocal = false
          existing.hasConflict = false
          existing.conflictRevision = null
          existing.saveError = null
          existing.pendingIdempotencyKey = null
          removeLocalDraft(note.id)
          return syncSnapshotAndNotify(note.id)
        }

        // 若服务端在本地有脏草稿期间已推进到更高 revision，则进入显式冲突态并暂停自动保存。
        if (note.revision > existing.baseRevision) {
          clearTimer(existing)
          existing.hasConflict = true
          existing.conflictRevision = note.revision
          existing.saveError = `作品草稿已在别处保存至 rev.${note.revision}（本地草稿基于 rev.${existing.baseRevision}），可选择「用当前草稿保存为新版本」或「重新载入最新草稿」。`
          return syncSnapshotAndNotify(note.id)
        }

        return syncSnapshotAndNotify(note.id)
      }

      // 全新挂载/重启恢复：检查本地兜底条目。
      const persisted = readLocalDraft(note.id)
      if (persisted) {
        if (persisted.title === note.title && persisted.body === note.bodyMarkdown) {
          removeLocalDraft(note.id)
        } else if (persisted.baseRevision === note.revision) {
          const titleEmpty = persisted.title.trim() === ''
          const recoveredEntry: InternalDraftRecord = {
            threadId,
            noteId: note.id,
            title: persisted.title,
            body: persisted.body,
            serverTitle: note.title,
            serverBody: note.bodyMarkdown,
            confirmedRevision: note.revision,
            baseRevision: note.revision,
            dirty: true,
            saving: false,
            saveError: titleEmpty ? '草稿标题不能为空，请填写标题后再保存。' : null,
            hasConflict: false,
            conflictRevision: null,
            recoveredFromLocal: true,
            localFallbackError: null,
            pendingIdempotencyKey: persisted.pendingIdempotencyKey,
            editSeq: 1,
            generation: 0,
            flushRequested: false,
            timer: null,
            inFlightPromise: null,
          }
          entries.set(note.id, recoveredEntry)
          const snapshot = syncSnapshotAndNotify(note.id)
          if (!titleEmpty) {
            void runSaveLoop(note.id, true)
          }
          return entries.get(note.id) ? syncSnapshotAndNotify(note.id) : snapshot
        } else {
          const divergedEntry: InternalDraftRecord = {
            threadId,
            noteId: note.id,
            title: persisted.title,
            body: persisted.body,
            serverTitle: note.title,
            serverBody: note.bodyMarkdown,
            confirmedRevision: note.revision,
            baseRevision: persisted.baseRevision,
            dirty: true,
            saving: false,
            saveError: `已从本地恢复未保存草稿，但作品草稿已在别处更新至 rev.${note.revision}（本地基于 rev.${persisted.baseRevision}），可选择「用当前草稿保存为新版本」或「重新载入最新草稿」。`,
            hasConflict: true,
            conflictRevision: note.revision,
            recoveredFromLocal: true,
            localFallbackError: null,
            pendingIdempotencyKey: persisted.pendingIdempotencyKey,
            editSeq: 1,
            generation: 0,
            flushRequested: false,
            timer: null,
            inFlightPromise: null,
          }
          entries.set(note.id, divergedEntry)
          return syncSnapshotAndNotify(note.id)
        }
      }

      const cleanEntry: InternalDraftRecord = {
        threadId,
        noteId: note.id,
        title: note.title,
        body: note.bodyMarkdown,
        serverTitle: note.title,
        serverBody: note.bodyMarkdown,
        confirmedRevision: note.revision,
        baseRevision: note.revision,
        dirty: false,
        saving: false,
        saveError: null,
        hasConflict: false,
        conflictRevision: null,
        recoveredFromLocal: false,
        localFallbackError: null,
        pendingIdempotencyKey: null,
        editSeq: 0,
        generation: 0,
        flushRequested: false,
        timer: null,
        inFlightPromise: null,
      }
      entries.set(note.id, cleanEntry)
      return syncSnapshotAndNotify(note.id)
    },

    edit(threadId: string, noteId: string, patch: { title?: string; body?: string }): void {
      let entry = entries.get(noteId)
      if (!entry) {
        entry = {
          threadId,
          noteId,
          title: '',
          body: '',
          serverTitle: '',
          serverBody: '',
          confirmedRevision: 1,
          baseRevision: 1,
          dirty: false,
          saving: false,
          saveError: null,
          hasConflict: false,
          conflictRevision: null,
          recoveredFromLocal: false,
          localFallbackError: null,
          pendingIdempotencyKey: null,
          editSeq: 0,
          generation: 0,
          flushRequested: false,
          timer: null,
          inFlightPromise: null,
        }
        entries.set(noteId, entry)
      }

      const nextTitle = patch.title !== undefined ? patch.title : entry.title
      const nextBody = patch.body !== undefined ? patch.body : entry.body
      if (nextTitle === entry.title && nextBody === entry.body) {
        return
      }

      entry.threadId = threadId
      entry.title = nextTitle
      entry.body = nextBody
      entry.editSeq += 1

      // 未处于在途或冲突时，用户改回与服务端完全一致的内容，则清理脏状态与本地缓存，不写空转 revision。
      if (
        !entry.inFlightPromise &&
        !entry.hasConflict &&
        entry.baseRevision === entry.confirmedRevision &&
        nextTitle === entry.serverTitle &&
        nextBody === entry.serverBody
      ) {
        clearTimer(entry)
        entry.dirty = false
        entry.recoveredFromLocal = false
        entry.saveError = null
        entry.localFallbackError = null
        entry.pendingIdempotencyKey = null
        removeLocalDraft(noteId)
        syncSnapshotAndNotify(noteId)
        return
      }

      entry.dirty = true
      entry.pendingIdempotencyKey = createKeyFn('thread-note-save')
      if (!entry.hasConflict) {
        entry.saveError = null
      }
      persistLocalDraft(entry)
      if (!entry.hasConflict) {
        scheduleDebounce(entry)
      }
      syncSnapshotAndNotify(noteId)
    },

    flush(noteId: string): Promise<number | null> {
      const entry = entries.get(noteId)
      if (!entry) return Promise.resolve(null)
      if (!entry.dirty && !entry.inFlightPromise) {
        clearTimer(entry)
        return Promise.resolve(entry.confirmedRevision)
      }
      return runSaveLoop(noteId, true)
    },

    flushIfDirty(noteId: string): Promise<number | null> {
      const entry = entries.get(noteId)
      if (!entry) return Promise.resolve(null)
      if (entry.hasConflict) {
        clearTimer(entry)
        return Promise.resolve(null)
      }
      if (!entry.dirty && !entry.inFlightPromise) {
        return Promise.resolve(null)
      }
      return runSaveLoop(noteId, true)
    },

    retrySave(noteId: string): Promise<number | null> {
      const entry = entries.get(noteId)
      if (!entry || entry.hasConflict) {
        return Promise.resolve(null)
      }
      return runSaveLoop(noteId, true)
    },

    async saveLocalOverConflict(noteId: string): Promise<number | null> {
      const entry = entries.get(noteId)
      if (!entry) return null
      if (entry.inFlightPromise) {
        await entry.inFlightPromise
      }
      const current = entries.get(noteId)
      if (!current) return null

      let targetRevision = current.conflictRevision
      if (targetRevision === null) {
        try {
          const fresh = await getNoteFn(noteId)
          current.serverTitle = fresh.title
          current.serverBody = fresh.bodyMarkdown
          current.confirmedRevision = Math.max(current.confirmedRevision, fresh.revision)
          targetRevision = fresh.revision
        } catch (reason: unknown) {
          current.saveError =
            reason instanceof Error && reason.message
              ? reason.message
              : '读取服务端最新版本号失败，请稍后重试。'
          syncSnapshotAndNotify(noteId)
          return null
        }
      }

      current.baseRevision = Math.max(current.confirmedRevision, targetRevision)
      current.confirmedRevision = current.baseRevision
      current.hasConflict = false
      current.conflictRevision = null
      current.saveError = null
      current.dirty = true
      current.pendingIdempotencyKey = createKeyFn('thread-note-save')
      persistLocalDraft(current)
      syncSnapshotAndNotify(noteId)
      return runSaveLoop(noteId, true)
    },

    discardLocal(noteId: string): StudyThreadDraftSnapshot {
      removeLocalDraft(noteId)
      const entry = entries.get(noteId)
      if (!entry) {
        return EMPTY_DRAFT_SNAPSHOT
      }
      clearTimer(entry)
      entry.generation += 1
      entry.title = entry.serverTitle
      entry.body = entry.serverBody
      entry.baseRevision = entry.confirmedRevision
      entry.dirty = false
      entry.saving = false
      entry.saveError = null
      entry.hasConflict = false
      entry.conflictRevision = null
      entry.recoveredFromLocal = false
      entry.localFallbackError = null
      entry.pendingIdempotencyKey = null
      entry.flushRequested = false
      return syncSnapshotAndNotify(noteId)
    },

    getSnapshot(noteId: string | null): StudyThreadDraftSnapshot {
      if (!noteId) return EMPTY_DRAFT_SNAPSHOT
      return snapshots.get(noteId) ?? EMPTY_DRAFT_SNAPSHOT
    },

    subscribe(noteId: string, listener: () => void): () => void {
      const set = listeners.get(noteId) ?? new Set<() => void>()
      set.add(listener)
      listeners.set(noteId, set)
      return () => {
        const current = listeners.get(noteId)
        if (!current) return
        current.delete(listener)
        if (current.size === 0) listeners.delete(noteId)
      }
    },

    resetForTests(): void {
      for (const entry of entries.values()) {
        clearTimer(entry)
      }
      entries.clear()
      snapshots.clear()
      listeners.clear()

      const storage = resolveStorage()
      if (storage) {
        for (const item of collectPersistedKeys(storage)) {
          try {
            storage.removeItem(item.key)
          } catch {
            // 忽略测试清理中的存储异常。
          }
        }
      }
    },
  }
}

export const studyThreadDraftStore: StudyThreadDraftStore = createStudyThreadDraftStore()

export function useStudyThreadDraft(
  noteId: string | null,
  store: StudyThreadDraftStore = studyThreadDraftStore,
): StudyThreadDraftSnapshot {
  const subscribe = useCallback(
    (listener: () => void) => {
      if (!noteId) return () => undefined
      return store.subscribe(noteId, listener)
    },
    [noteId, store],
  )
  const getSnapshot = useCallback(() => store.getSnapshot(noteId), [noteId, store])
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
