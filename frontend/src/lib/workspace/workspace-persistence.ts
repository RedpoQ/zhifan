/**
 * 工作区持久化控制器：启动加载 + 防抖保存 + 保存状态 + 冲突决策。
 *
 * 与 `workspace-store.ts` / `workspace-snapshot.ts` 的分工：
 * - store 持有布局与视图身份；
 * - `SnapshotPort` 是远端唯一出口（本包 `server-snapshot-port.ts` 接 W1 的 SQLite）；
 * - 本模块只做编排：什么时候读、什么时候写、失败/冲突时**不做什么**。
 *
 * 三条硬规则（DESKTOP_V1_CONTRACTS §2.1）：
 * 1. 坏快照/未知版本只重置**布局**（`store.reset()` 只清布局与视图状态，
 *    领域正文、草稿缓冲都不在这里）；
 * 2. 冲突时保留本地布局，不自动重试、不静默覆盖，把选择交给用户
 *    （`keepLocal()` / `useRemote()`）；
 * 3. 保存合并：防抖窗口内的多次变化只发一次 PUT，且发送最新状态。
 */

import {
  loadWorkspaceSnapshot,
  saveWorkspaceSnapshot,
  type SnapshotPort,
} from './workspace-snapshot'
import type { WorkspaceState, WorkspaceStore } from './workspace-store'

export const DEFAULT_SAVE_DEBOUNCE_MS = 800

/** `dispose()` 之后所有入口的统一回包文案（不再触碰 store / 端口）。 */
const DISPOSED_MESSAGE = '工作区持久化已释放。'

export type WorkspacePersistenceStatus =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'saving' }
  | { status: 'saved'; revision: number; savedAt: string }
  | { status: 'failed'; message: string; retryable: boolean }
  /** 服务端已有更新的 revision：本地布局保留，等用户选择。 */
  | { status: 'conflict'; message: string; remoteRevision: number | null }
  | { status: 'unavailable'; message: string }

export type WorkspaceStartReport =
  | { status: 'loaded'; revision: number; migratedFrom: number | null }
  | { status: 'absent' }
  | { status: 'reset-required'; reason: string }
  | { status: 'unavailable'; message: string }

export type WorkspacePersistenceOptions = {
  port: SnapshotPort
  store: WorkspaceStore
  debounceMs?: number
  now?: () => string
}

export type WorkspacePersistence = {
  getStatus(): WorkspacePersistenceStatus
  subscribe(listener: () => void): () => void
  /** 启动加载：恢复布局，或按契约只重置布局。 */
  start(): Promise<WorkspaceStartReport>
  /** 结构变化后调用；防抖窗口内的多次调用合并为一次保存。 */
  scheduleSave(state?: WorkspaceState): void
  /** 立即保存（取消防抖），用于关窗/切页前 flush。 */
  flush(): Promise<void>
  /** 保存失败后重试同一个待保存状态。 */
  retry(): Promise<void>
  /** 冲突决策：本地布局覆盖服务端。 */
  keepLocal(): Promise<void>
  /** 冲突决策：采用服务端布局；返回被采用的状态（无可采用时为 null）。 */
  useRemote(): Promise<WorkspaceState | null>
  dispose(): void
}

let activeWorkspacePersistence: WorkspacePersistence | null = null

/** 登记当前壳层持有的持久化控制器；仅匹配自身时才清除，防止 StrictMode 误注销新实例。 */
export function registerActiveWorkspacePersistence(controller: WorkspacePersistence): () => void {
  activeWorkspacePersistence = controller
  return () => {
    if (activeWorkspacePersistence === controller) {
      activeWorkspacePersistence = null
    }
  }
}

/** 触发防抖保存：供不递增 store.revision 的 viewStates 写入方（如内联 OpenUI 卡片）显式落盘。 */
export function scheduleWorkspaceSnapshotSave(): void {
  activeWorkspacePersistence?.scheduleSave()
}

/** 立即将当前工作区状态（含 viewStates）写入 SnapshotPort。 */
export function flushWorkspaceSnapshot(): Promise<void> {
  return activeWorkspacePersistence ? activeWorkspacePersistence.flush() : Promise.resolve()
}

export function createWorkspacePersistence(
  options: WorkspacePersistenceOptions,
): WorkspacePersistence {
  const { port, store } = options
  const debounceMs = options.debounceMs ?? DEFAULT_SAVE_DEBOUNCE_MS
  const now = options.now ?? (() => new Date().toISOString())

  const listeners = new Set<() => void>()

  let status: WorkspacePersistenceStatus = { status: 'idle' }
  let lastSavedRevision = 0
  let pendingState: WorkspaceState | null = null
  let armedTimer: ReturnType<typeof setTimeout> | null = null
  let running: Promise<void> | null = null
  let ready = false
  let disposed = false

  function setStatus(next: WorkspacePersistenceStatus) {
    // 释放后状态不再属于任何界面：晚到的回包（保存/冲突决策）响起 setStatus 时
    // 保持 no-op，避免卸载后还有人写成「已保存 / 失败」这种没人能消费的状态。
    if (disposed) return
    status = next
    for (const listener of [...listeners]) listener()
  }

  function clearTimer() {
    if (armedTimer !== null) {
      clearTimeout(armedTimer)
      armedTimer = null
    }
  }

  function armTimer() {
    clearTimer()
    armedTimer = setTimeout(() => {
      armedTimer = null
      void flush()
    }, debounceMs)
  }

  function scheduleSave(state = store.getSnapshot()) {
    if (disposed || !ready) return
    pendingState = state
    if (status.status === 'conflict' || status.status === 'loading') return
    if (status.status === 'unavailable') return
    armTimer()
  }

  async function performSave(state: WorkspaceState): Promise<void> {
    setStatus({ status: 'saving' })
    const result = await saveWorkspaceSnapshot(port, state, {
      expectedRevision: lastSavedRevision,
      now,
    })

    if (result.status === 'saved') {
      lastSavedRevision = result.revision
      setStatus({ status: 'saved', revision: result.revision, savedAt: result.savedAt })
      return
    }

    if (result.status === 'conflict') {
      // 保留本地布局：不应用远端、不重试，等 keepLocal()/useRemote()。
      pendingState = state
      setStatus({
        status: 'conflict',
        message: '服务端已有更新版本的布局，本地布局已保留。',
        remoteRevision: result.currentRevision,
      })
      return
    }

    pendingState = state
    setStatus({ status: 'failed', message: result.message, retryable: result.retryable })
  }

  function canSaveNow(): boolean {
    return (
      status.status !== 'loading' &&
      status.status !== 'conflict' &&
      status.status !== 'failed' &&
      status.status !== 'unavailable'
    )
  }

  async function flush(): Promise<void> {
    clearTimer()
    if (disposed) return

    // 显式 flush 必须总是排队最新快照（包括已有 scheduleSave 缓存的旧快照、以及静默 viewStates 写入）。
    pendingState = store.getSnapshot()

    while (running) {
      await running
      if (disposed) return
    }

    if (!pendingState || !canSaveNow()) {
      return
    }

    const loop = (async () => {
      try {
        while (pendingState && canSaveNow()) {
          const state = pendingState
          pendingState = null
          await performSave(state)
        }
      } finally {
        running = null
      }
    })()
    running = loop
    await loop
  }

  const unsubscribeStore = store.subscribe(() => {
    scheduleSave()
  })

  return {
    getStatus() {
      return status
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },

    async start(): Promise<WorkspaceStartReport> {
      if (disposed) return { status: 'unavailable', message: DISPOSED_MESSAGE }

      setStatus({ status: 'loading' })
      const loaded = await loadWorkspaceSnapshot(port)
      // 加载期间被释放（壳卸载、StrictMode 的第二次挂载）：这次回包不能再动 store。
      // 释放的语义是「之后不再有任何写入」，而 `restoreState` / `reset` 会直接改布局。
      if (disposed) return { status: 'unavailable', message: DISPOSED_MESSAGE }
      ready = true

      if (loaded.status === 'loaded') {
        lastSavedRevision = loaded.revision
        store.restoreState(loaded.state)
        // restore 会触发一次 store 通知；它不代表用户改动。
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return {
          status: 'loaded',
          revision: loaded.revision,
          migratedFrom: loaded.migratedFrom,
        }
      }

      if (loaded.status === 'invalid') {
        // 本地 codec 读不懂：只重置布局，revision 保留，下次保存覆盖坏快照。
        lastSavedRevision = loaded.revision
        store.reset()
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return {
          status: 'reset-required',
          reason: `工作区快照无法读取（${loaded.reason}），已重置布局。`,
        }
      }

      if (loaded.status === 'reset-required') {
        store.reset()
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return { status: 'reset-required', reason: loaded.reason }
      }

      if (loaded.status === 'unavailable') {
        setStatus({ status: 'unavailable', message: loaded.message })
        return { status: 'unavailable', message: loaded.message }
      }

      setStatus({ status: 'idle' })
      return { status: 'absent' }
    },

    scheduleSave,

    flush,

    async retry() {
      if (status.status !== 'failed') return
      if (!pendingState) pendingState = store.getSnapshot()
      setStatus({ status: 'idle' })
      await flush()
    },

    async keepLocal() {
      if (status.status !== 'conflict') return
      const state = pendingState ?? store.getSnapshot()
      const remoteRevision = status.remoteRevision

      if (remoteRevision === null) {
        // 冲突响应没带 currentRevision：读一次远端确认，再覆盖。
        const loaded = await loadWorkspaceSnapshot(port)
        // 与 start() 同一条规则：确认回包可能在壳卸载之后才到，这次回包不能再写
        // store / 状态，也不能把待保存布局发出去。
        if (disposed) return
        if (loaded.status === 'loaded' || loaded.status === 'invalid') {
          lastSavedRevision = loaded.revision
        } else {
          setStatus({
            status: 'failed',
            message: '无法确认服务端版本，未能覆盖保存。',
            retryable: true,
          })
          return
        }
      } else {
        lastSavedRevision = remoteRevision
      }

      pendingState = state
      setStatus({ status: 'idle' })
      await flush()
    },

    async useRemote() {
      const loaded = await loadWorkspaceSnapshot(port)
      // 回包晚于 dispose()：既不能用远端布局覆盖共享 store，也不能触发保存。
      if (disposed) return null

      if (loaded.status === 'loaded') {
        lastSavedRevision = loaded.revision
        store.restoreState(loaded.state)
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return loaded.state
      }

      if (loaded.status === 'invalid') {
        lastSavedRevision = loaded.revision
        store.reset()
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return null
      }

      if (loaded.status === 'absent') {
        clearTimer()
        pendingState = null
        setStatus({ status: 'idle' })
        return null
      }

      setStatus({
        status: 'unavailable',
        message: loaded.status === 'unavailable' ? loaded.message : '工作区快照不可用。',
      })
      return null
    },

    dispose() {
      disposed = true
      clearTimer()
      pendingState = null
      unsubscribeStore()
      listeners.clear()
    },
  }
}
