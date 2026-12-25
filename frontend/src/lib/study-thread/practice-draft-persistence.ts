/**
 * 练习未提交草稿的本地持久化（#943）。
 *
 * 只保存选择键、简答文本与「本组已使用提示」事实，不写答案、不提交、不触发
 * 任何请求。作用域按工作区 / 线程 / 题包身份隔离；题包身份来自
 * `practicePackKey`，身份不明时读写都退回空操作，避免旧包串到新题组。
 */
import { workspaceStore } from '@/lib/workspace/workspace-store'
import {
  MAX_PERSISTED_LOCAL_DRAFTS,
  collectLocalDraftKeys,
  defaultLocalDraftStorage,
  evictExcessLocalDrafts,
  removeLocalDraftKey,
  type LocalDraftStorageLike,
} from '@/lib/study-thread/local-draft-storage'

export const PRACTICE_DRAFT_KEY_PREFIX = 'zhifan.study-thread.practice-draft:v1:'
export const MAX_PERSISTED_PRACTICE_DRAFTS = MAX_PERSISTED_LOCAL_DRAFTS

export type PracticeDraftStorageLike = LocalDraftStorageLike

export type PracticeDraftData = {
  picks: Record<string, string[]>
  texts: Record<string, string>
}

export type PracticeDraftState = PracticeDraftData & {
  hintExposed: boolean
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
  hintExposed?: boolean
}

export type PracticeDraftOptions = {
  storage?: PracticeDraftStorageLike | null
  now?: () => number
}

export type PracticeDraftWriteOptions = PracticeDraftOptions & {
  hintExposed?: boolean
}

export function currentPracticeWorkspaceId(): string {
  try {
    const id = workspaceStore.getSnapshot().workspaceId
    return typeof id === 'string' && id.trim() ? id : 'workspace_local'
  } catch {
    return 'workspace_local'
  }
}

function resolveStorage(options: PracticeDraftOptions): PracticeDraftStorageLike | null {
  if (options.storage === null) return null
  if (options.storage !== undefined) return options.storage
  return defaultLocalDraftStorage()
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
    (value.hintExposed === undefined || typeof value.hintExposed === 'boolean') &&
    typeof value.updatedAt === 'number' &&
    Number.isFinite(value.updatedAt)
  )
}

function persistedPracticeUpdatedAt(_key: string, raw: string): number {
  try {
    const parsed: unknown = JSON.parse(raw)
    if (isRecord(parsed) && typeof parsed.updatedAt === 'number') {
      return parsed.updatedAt
    }
  } catch {
    // 损坏或非练习草稿 JSON 按 0 处理，优先驱逐。
  }
  return 0
}

function collectPracticeDraftKeys(
  storage: PracticeDraftStorageLike,
): Array<{ key: string; updatedAt: number }> {
  return collectLocalDraftKeys(
    storage,
    PRACTICE_DRAFT_KEY_PREFIX,
    persistedPracticeUpdatedAt,
  )
}

function evictExcessPracticeDrafts(
  storage: PracticeDraftStorageLike,
  excludeKey: string,
  maxKeep: number,
): void {
  evictExcessLocalDrafts(
    storage,
    PRACTICE_DRAFT_KEY_PREFIX,
    excludeKey,
    maxKeep,
    persistedPracticeUpdatedAt,
  )
}

function readStoredPracticeDraftState(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions & { itemIds?: ReadonlySet<string> } = {},
): PracticeDraftState | null {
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
      removeLocalDraftKey(storage, key)
      return null
    }
    const sanitized = sanitizeDraftData(parsed, options.itemIds)
    if (!sanitized) {
      removeLocalDraftKey(storage, key)
      return null
    }
    return { ...sanitized, hintExposed: parsed.hintExposed === true }
  } catch {
    removeLocalDraftKey(storage, key)
    return null
  }
}

export function readPracticeDraftState(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions & { itemIds?: ReadonlySet<string> } = {},
): PracticeDraftState | null {
  const state = readStoredPracticeDraftState(scope, options)
  if (!state) return null
  return { picks: state.picks, texts: state.texts, hintExposed: state.hintExposed }
}

export function readPracticeDraft(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions & { itemIds?: ReadonlySet<string> } = {},
): PracticeDraftData | null {
  const state = readStoredPracticeDraftState(scope, options)
  if (!state) return null
  if (
    Object.keys(state.picks).length === 0 &&
    Object.keys(state.texts).length === 0
  ) {
    return null
  }
  return { picks: state.picks, texts: state.texts }
}

export function writePracticeDraft(
  scope: PracticeDraftScope,
  data: PracticeDraftData,
  options: PracticeDraftWriteOptions = {},
): boolean {
  if (!scope.packKey.trim()) return false
  const sanitized = sanitizeDraftData(data)
  if (!sanitized) return false
  const storage = resolveStorage(options)
  if (!storage) return false

  const key = practiceDraftStorageKey(scope)
  const hintExposed = options.hintExposed === true
  if (
    Object.keys(sanitized.picks).length === 0 &&
    Object.keys(sanitized.texts).length === 0 &&
    !hintExposed
  ) {
    removeLocalDraftKey(storage, key)
    return true
  }

  const payload: PersistedPracticeDraft = {
    version: 1,
    workspaceId: scope.workspaceId,
    threadId: scope.threadId,
    packKey: scope.packKey,
    picks: sanitized.picks,
    texts: sanitized.texts,
    updatedAt: (options.now ?? (() => Date.now()))(),
    ...(hintExposed ? { hintExposed: true } : {}),
  }
  const serialized = JSON.stringify(payload)
  let existed: boolean
  try {
    existed = storage.getItem(key) !== null
  } catch {
    existed = false
  }
  if (!existed) {
    evictExcessPracticeDrafts(storage, key, MAX_PERSISTED_PRACTICE_DRAFTS - 1)
  }
  try {
    storage.setItem(key, serialized)
    return true
  } catch {
    const others = collectLocalDraftKeys(
      storage,
      PRACTICE_DRAFT_KEY_PREFIX,
      persistedPracticeUpdatedAt,
    ).filter((item) => item.key !== key)
    for (let keep = others.length - 1; keep >= 0; keep -= 1) {
      evictExcessPracticeDrafts(storage, key, keep)
      try {
        storage.setItem(key, serialized)
        return true
      } catch {
        continue
      }
    }
    return false
  }
}

export function clearPracticeDraft(
  scope: PracticeDraftScope,
  options: PracticeDraftOptions = {},
): void {
  if (!scope.packKey.trim()) return
  const storage = resolveStorage(options)
  if (!storage) return
  removeLocalDraftKey(storage, practiceDraftStorageKey(scope))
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
    removeLocalDraftKey(storage, item.key)
  }
}

export function clearAllPracticeDrafts(options: PracticeDraftOptions = {}): void {
  const storage = resolveStorage(options)
  if (!storage) return
  for (const item of collectPracticeDraftKeys(storage)) {
    removeLocalDraftKey(storage, item.key)
  }
}
