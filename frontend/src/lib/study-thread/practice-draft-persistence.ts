/**
 * 练习未提交草稿的本地持久化（#943）。
 *
 * 只保存选择键与简答文本，不写答案、不提交、不触发任何请求。作用域按
 * 工作区 / 线程 / 题包身份隔离；题包身份来自 `practicePackKey`，身份不明时
 * 读写都退回空操作，避免旧包串到新题组。
 */
import { workspaceStore } from '@/lib/workspace/workspace-store'

export const PRACTICE_DRAFT_KEY_PREFIX = 'zhifan.study-thread.practice-draft:v1:'
export const MAX_PERSISTED_PRACTICE_DRAFTS = 50

export type PracticeDraftStorageLike = Pick<
  Storage,
  'getItem' | 'setItem' | 'removeItem'
> & {
  length?: number
  key?: (index: number) => string | null
}

export type PracticeDraftData = {
  picks: Record<string, string[]>
  texts: Record<string, string>
}

export type PracticeDraftScope = {
  workspaceId: string
  threadId: string
  packKey: string
}

export type PersistedPracticeDraft = PracticeDraftData & {
  version: 1
  workspaceId: string
  threadId: string
  packKey: string
  updatedAt: number
}

export type PracticeDraftOptions = {
  storage?: PracticeDraftStorageLike | null
  now?: () => number
}

export function currentPracticeWorkspaceId(): string {
  try {
    const id = workspaceStore.getSnapshot().workspaceId
    return typeof id === 'string' && id.trim() ? id : 'workspace_local'
  } catch {
    return 'workspace_local'
  }
}

function defaultStorage(): PracticeDraftStorageLike | null {
  try {
    return typeof globalThis !== 'undefined' && 'localStorage' in globalThis
      ? (globalThis.localStorage ?? null)
      : null
  } catch {
    return null
  }
}

function resolveStorage(options: PracticeDraftOptions): PracticeDraftStorageLike | null {
  if (options.storage === null) return null
  if (options.storage !== undefined) return options.storage
  return defaultStorage()
}

export function practiceDraftStorageKey(scope: PracticeDraftScope): string {
  return `${PRACTICE_DRAFT_KEY_PREFIX}${encodeURIComponent(scope.workspaceId)}:${encodeURIComponent(
    scope.threadId,
  )}:${encodeURIComponent(scope.packKey)}`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function sanitizeDraftData(value: unknown, itemIds?: ReadonlySet<string>): PracticeDraftData | null {
  if (!isRecord(value)) return null
  const rawPicks = value.picks
  const rawTexts = value.texts
  if (rawPicks !== undefined && !isRecord(rawPicks)) return null
  if (rawTexts !== undefined && !isRecord(rawTexts)) return null

  const picks: Record<string, string[]> = {}
  const texts: Record<string, string> = {}

  for (const [itemId, rawKeys] of Object.entries(rawPicks ?? {})) {
    if (!itemId || (itemIds && !itemIds.has(itemId))) continue
    if (!Array.isArray(rawKeys) || !rawKeys.every((key) => typeof key === 'string')) return null
    const keys = [...new Set(rawKeys.filter((key) => key.length > 0))]
    if (keys.length > 0) picks[itemId] = keys
  }
  for (const [itemId, rawText] of Object.entries(rawTexts ?? {})) {
    if (!itemId || (itemIds && !itemIds.has(itemId))) continue
    if (typeof rawText !== 'string') return null
    if (rawText.length > 0) texts[itemId] = rawText
  }

  return { picks, texts }
}

function isPersistedPracticeDraft(
  value: unknown,
  scope: PracticeDraftScope,
): value is PersistedPracticeDraft {
  if (!isRecord(value)) return false
  return (
    value.version === 1 &&
    value.workspaceId === scope.workspaceId &&
    value.threadId === scope.threadId &&
    value.packKey === scope.packKey &&
    typeof value.updatedAt === 'number' &&
    Number.isFinite(value.updatedAt)
  )
}

function collectPracticeDraftKeys(
  storage: PracticeDraftStorageLike,
): Array<{ key: string; updatedAt: number }> {
  if (typeof storage.length !== 'number' || typeof storage.key !== 'function') return []
  const items: Array<{ key: string; updatedAt: number }> = []
  for (let index = 0; index < storage.length; index += 1) {
    let key: string | null
    try {
      key = storage.key(index)
    } catch {
      continue
    }
    if (!key || !key.startsWith(PRACTICE_DRAFT_KEY_PREFIX)) continue
    let updatedAt = 0
    try {
      const raw = storage.getItem(key)
      if (raw) {
        const parsed: unknown = JSON.parse(raw)
        if (isRecord(parsed) && typeof parsed.updatedAt === 'number') {
          updatedAt = parsed.updatedAt
        }
      }
    } catch {
      updatedAt = 0
    }
    items.push({ key, updatedAt })
  }
  items.sort((left, right) => left.updatedAt - right.updatedAt)
  return items
}

function evictExcessDrafts(
  storage: PracticeDraftStorageLike,
  excludeKey: string,
  maxKeep: number,
): void {
  const existing = collectPracticeDraftKeys(storage).filter((item) => item.key !== excludeKey)
  let over = existing.length - maxKeep
  for (const item of existing) {
    if (over <= 0) break
    try {
      storage.removeItem(item.key)
    } catch {
      // 清理失败不阻塞当前草稿写入。
    }
    over -= 1
  }
}

export function readPracticeDraft(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions & { itemIds?: ReadonlySet<string> } = {},
): PracticeDraftData | null {
  if (!scope.packKey.trim()) return null
  const storage = resolveStorage(options)
  if (!storage) return null
  const key = practiceDraftStorageKey(scope)
  let raw: string | null
  try {
    raw = storage.getItem(key)
  } catch {
    return null
  }
  if (raw === null) return null
  try {
    const parsed: unknown = JSON.parse(raw)
    if (!isPersistedPracticeDraft(parsed, scope)) {
      try {
        storage.removeItem(key)
      } catch {
        // 损坏条目清理失败时按无草稿处理。
      }
      return null
    }
    const sanitized = sanitizeDraftData(parsed, options.itemIds)
    if (!sanitized) {
      try {
        storage.removeItem(key)
      } catch {
        // 同上。
      }
      return null
    }
    return sanitized
  } catch {
    try {
      storage.removeItem(key)
    } catch {
      // 同上。
    }
    return null
  }
}

export function writePracticeDraft(
  scope: PracticeDraftScope,
  data: PracticeDraftData,
  options: PracticeDraftOptions = {},
): boolean {
  if (!scope.packKey.trim()) return false
  const sanitized = sanitizeDraftData(data)
  if (!sanitized) return false
  const storage = resolveStorage(options)
  if (!storage) return false

  const key = practiceDraftStorageKey(scope)
  if (
    Object.keys(sanitized.picks).length === 0 &&
    Object.keys(sanitized.texts).length === 0
  ) {
    try {
      storage.removeItem(key)
      return true
    } catch {
      return false
    }
  }

  const payload: PersistedPracticeDraft = {
    version: 1,
    workspaceId: scope.workspaceId,
    threadId: scope.threadId,
    packKey: scope.packKey,
    picks: sanitized.picks,
    texts: sanitized.texts,
    updatedAt: (options.now ?? (() => Date.now()))(),
  }
  const serialized = JSON.stringify(payload)
  evictExcessDrafts(storage, key, MAX_PERSISTED_PRACTICE_DRAFTS - 1)
  try {
    storage.setItem(key, serialized)
    return true
  } catch {
    evictExcessDrafts(storage, key, 0)
    try {
      storage.setItem(key, serialized)
      return true
    } catch {
      return false
    }
  }
}

export function clearPracticeDraft(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions = {},
): void {
  if (!scope.packKey.trim()) return
  const storage = resolveStorage(options)
  if (!storage) return
  try {
    storage.removeItem(practiceDraftStorageKey(scope))
  } catch {
    // 存储被禁用时忽略清理失败。
  }
}

export function clearPracticeDraftsForThread(
  workspaceId: string,
  threadId: string,
  options: PracticeDraftOptions = {},
): void {
  const storage = resolveStorage(options)
  if (!storage) return
  const prefix = `${PRACTICE_DRAFT_KEY_PREFIX}${encodeURIComponent(
    workspaceId,
  )}:${encodeURIComponent(threadId)}:`
  for (const item of collectPracticeDraftKeys(storage)) {
    if (!item.key.startsWith(prefix)) continue
    try {
      storage.removeItem(item.key)
    } catch {
      // 忽略清理异常。
    }
  }
}

export function clearAllPracticeDrafts(options: PracticeDraftOptions = {}): void {
  const storage = resolveStorage(options)
  if (!storage) return
  for (const item of collectPracticeDraftKeys(storage)) {
    try {
      storage.removeItem(item.key)
    } catch {
      // 忽略清理异常。
    }
  }
}
