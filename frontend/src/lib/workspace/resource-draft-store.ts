/**
 * 共享编辑缓冲：按**资源身份**保存未提交草稿，而不是按 pane/tab。
 *
 * A06 要求同一 Note 在两个 pane 可见时共用同一份正文与草稿，各自滚动/选区独立
 * （滚动与选区属于 view state，见 `workspace-store.ts` 的 `viewStates`）。
 *
 * 边界：
 * - 只保存“未提交文本 + 保存状态”，**不写 localStorage**，也不落盘；
 *   正文持久化与 `expectedRevision` 冲突判定归 W4 的 NoteService；
 * - 身份用 `contentRefIdentity`（不含 revision）：同一资源的两个视图打开时
 *   revision 可能不同，但草稿仍属于同一份正文；版本差异在保存时报冲突；
 * - 不可恢复占位（`unresolved`）不持有草稿。
 */

import { contentRefIdentity, isUnresolvedContent, type TabContent } from './content-ref'

export type DraftBuffer = {
  identity: string
  text: string
  dirty: boolean
  updatedAt: number
}

export type ResourceDraftStore = {
  get(ref: TabContent): DraftBuffer | null
  getText(ref: TabContent): string
  /** 写入草稿；文本未变化时不通知。 */
  set(ref: TabContent, text: string): DraftBuffer | null
  /** 保存成功后清除 dirty，保留文本（视图仍在显示）。 */
  markSaved(ref: TabContent): void
  clear(ref: TabContent): void
  isDirty(ref: TabContent): boolean
  dirtyIdentities(): string[]
  subscribe(ref: TabContent, listener: () => void): () => void
  subscriberCount(ref?: TabContent): number
}

export type ResourceDraftStoreOptions = {
  now?: () => number
}

export function createResourceDraftStore(options: ResourceDraftStoreOptions = {}): ResourceDraftStore {
  const now = options.now ?? (() => Date.now())
  const buffers = new Map<string, DraftBuffer>()
  const listeners = new Map<string, Set<() => void>>()

  function identityOf(ref: TabContent): string | null {
    return isUnresolvedContent(ref) ? null : contentRefIdentity(ref)
  }

  function notify(identity: string) {
    for (const listener of [...(listeners.get(identity) ?? [])]) listener()
  }

  function get(ref: TabContent): DraftBuffer | null {
    const identity = identityOf(ref)
    return identity === null ? null : (buffers.get(identity) ?? null)
  }

  return {
    get,

    getText(ref) {
      return get(ref)?.text ?? ''
    },

    set(ref, text) {
      const identity = identityOf(ref)
      if (identity === null) return null
      const current = buffers.get(identity)
      if (current && current.text === text) return current
      const next: DraftBuffer = { identity, text, dirty: true, updatedAt: now() }
      buffers.set(identity, next)
      notify(identity)
      return next
    },

    markSaved(ref) {
      const identity = identityOf(ref)
      if (identity === null) return
      const current = buffers.get(identity)
      if (!current || !current.dirty) return
      buffers.set(identity, { ...current, dirty: false, updatedAt: now() })
      notify(identity)
    },

    clear(ref) {
      const identity = identityOf(ref)
      if (identity === null) return
      if (!buffers.delete(identity)) return
      notify(identity)
    },

    isDirty(ref) {
      return get(ref)?.dirty ?? false
    },

    dirtyIdentities() {
      return [...buffers.values()].filter((buffer) => buffer.dirty).map((buffer) => buffer.identity)
    },

    subscribe(ref, listener) {
      const identity = identityOf(ref)
      if (identity === null) return () => undefined
      const set = listeners.get(identity) ?? new Set<() => void>()
      set.add(listener)
      listeners.set(identity, set)
      return () => {
        const current = listeners.get(identity)
        if (!current) return
        current.delete(listener)
        if (current.size === 0) listeners.delete(identity)
      }
    },

    subscriberCount(ref) {
      if (ref === undefined) {
        let total = 0
        for (const set of listeners.values()) total += set.size
        return total
      }
      const identity = identityOf(ref)
      return identity === null ? 0 : (listeners.get(identity)?.size ?? 0)
    },
  }
}
