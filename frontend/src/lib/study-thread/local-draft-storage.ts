/**
 * 同域本地草稿存储原语（#943）。
 *
 * 笔记草稿与练习草稿共享 localStorage 适配、键枚举、数量驱逐与损坏条目清理；
 * 两套草稿各自保留键前缀与数据校验语义。
 */

export const MAX_PERSISTED_LOCAL_DRAFTS = 50

export type LocalDraftStorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> & {
  length?: number
  key?: (index: number) => string | null
}

export type PersistedLocalDraftKey = {
  key: string
  updatedAt: number
}

export function defaultLocalDraftStorage(): LocalDraftStorageLike | null {
  try {
    return typeof globalThis !== 'undefined' && 'localStorage' in globalThis
      ? (globalThis.localStorage ?? null)
      : null
  } catch {
    return null
  }
}

export function removeLocalDraftKey(storage: LocalDraftStorageLike, key: string): void {
  try {
    storage.removeItem(key)
  } catch {
    // 禁用存储或隐私模式下清理失败不阻塞主流程。
  }
}

export function collectLocalDraftKeys(
  storage: LocalDraftStorageLike,
  keyPrefix: string,
  updatedAtOf: (key: string, raw: string) => number,
): PersistedLocalDraftKey[] {
  if (typeof storage.length !== 'number' || typeof storage.key !== 'function') return []
  const items: PersistedLocalDraftKey[] = []
  for (let index = 0; index < storage.length; index += 1) {
    let key: string | null
    try {
      key = storage.key(index)
    } catch {
      continue
    }
    if (!key || !key.startsWith(keyPrefix)) continue
    let updatedAt = 0
    try {
      const raw = storage.getItem(key)
      if (raw) updatedAt = updatedAtOf(key, raw)
    } catch {
      updatedAt = 0
    }
    items.push({ key, updatedAt })
  }
  items.sort((left, right) => left.updatedAt - right.updatedAt)
  return items
}

export function evictExcessLocalDrafts(
  storage: LocalDraftStorageLike,
  keyPrefix: string,
  excludeKey: string,
  maxKeep: number,
  updatedAtOf: (key: string, raw: string) => number,
): void {
  const existing = collectLocalDraftKeys(storage, keyPrefix, updatedAtOf).filter(
    (item) => item.key !== excludeKey,
  )
  let over = existing.length - maxKeep
  for (const item of existing) {
    if (over <= 0) break
    removeLocalDraftKey(storage, item.key)
    over -= 1
  }
}
