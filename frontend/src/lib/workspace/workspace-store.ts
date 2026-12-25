/**
 * 工作区状态：模块级 store + `subscribe`/`getSnapshot` + `useSyncExternalStore` 适配。
 *
 * 职责边界：
 * - **只拥有布局与视图身份**（split tree、pane、tab、焦点、每视图的序列化状态）；
 * - 不读后端、不写 localStorage、不做 `fetch`/`invoke`；
 * - 内容本身由 ViewAdapter 负责（`view-adapter.ts`），笔记正文持久化归 W4。
 *
 * 快照持久化实现见 `workspace-snapshot.ts` 的 {@link SnapshotPort}（W1 提供 SQLite 实现）。
 */

import { useSyncExternalStore } from 'react'

import { type TabContent } from './content-ref'
import {
  closeTab as closeTabInLayout,
  createLayout,
  DEFAULT_MAX_PANES,
  findTab,
  focusTab as focusTabInLayout,
  insertTab,
  listPaneIds,
  moveTab as moveTabInLayout,
  removePane as removePaneInLayout,
  setRatio as setRatioInLayout,
  splitPane as splitPaneInLayout,
  type SplitAxis,
  type WorkspaceLayout,
} from './layout'
import { emptyWorkspaceState, WORKSPACE_SCHEMA_VERSION } from './workspace-snapshot'

export type WorkspaceState = {
  schemaVersion: number
  workspaceId: string
  /** 每次结构性变化递增；`setViewState` 不递增（见下）。 */
  revision: number
  layout: WorkspaceLayout
  focusedPaneId: string
  /**
   * 每视图序列化状态，键为 {@link viewStateKey}。
   *
   * 不参与订阅通知：滚动位置、选区这类状态每天变化很多次，组件在挂载时读一次、
   * 卸载/切换时写回即可；把它放进渲染路径只会制造无意义的重渲染。
   */
  viewStates: Record<string, unknown>
}

export type OpenTabOptions = {
  paneId?: string
  tabId?: string
  index?: number
}

export type SplitOptions = {
  ratio?: number
  maxPanes?: number
}

export type WorkspaceStoreOptions = {
  workspaceId?: string
  paneId?: string
  maxPanes?: number
}

export type WorkspaceStore = {
  getSnapshot(): WorkspaceState
  getServerSnapshot(): WorkspaceState
  subscribe(listener: () => void): () => void
  subscriberCount(): number
  openTab(content: TabContent, options?: OpenTabOptions): string
  closeTab(tabId: string): void
  focusTab(paneId: string, tabId: string): void
  focusPane(paneId: string): void
  /** 返回新 pane 的 id；达到上限或参数无效时返回 null。 */
  split(paneId: string, axis: SplitAxis, options?: SplitOptions): string | null
  closePane(paneId: string): void
  setRatio(splitId: string, ratio: number): void
  /** 把 tab 移到目标 pane；源 pane 由 store 从当前布局解析。 */
  moveTab(tabId: string, toPaneId: string, index?: number): void
  getViewState(viewKey: string): unknown
  setViewState(viewKey: string, value: unknown): void
  clearViewState(viewKey: string): void
  /**
   * 用**已解码**的状态替换当前状态（来源是 `deserializeWorkspace` /
   * `loadWorkspaceSnapshot`）。store 不重复做校验：坏快照的处理在 snapshot 层。
   */
  restoreState(next: WorkspaceState): void
  reset(options?: WorkspaceStoreOptions): void
}

export function viewStateKey(paneId: string, tabId: string): string {
  return `${paneId}::${tabId}`
}

export function createWorkspaceStore(options: WorkspaceStoreOptions = {}): WorkspaceStore {
  const workspaceId = options.workspaceId ?? 'workspace_local'
  const initialPaneId = options.paneId ?? 'pane_1'
  const maxPanes = options.maxPanes ?? DEFAULT_MAX_PANES

  let state: WorkspaceState = {
    schemaVersion: WORKSPACE_SCHEMA_VERSION,
    workspaceId,
    revision: 0,
    layout: createLayout(initialPaneId),
    focusedPaneId: initialPaneId,
    viewStates: {},
  }
  let paneCounter = 1
  let tabCounter = 0
  let splitCounter = 0

  const listeners = new Set<() => void>()

  function notify() {
    for (const listener of [...listeners]) listener()
  }

  /**
   * 结构性变化：新 state 对象 + revision +1 + 通知订阅者。
   * `notifyListeners = false` 只用于 viewStates：它不进入渲染路径，也不递增 revision。
   */
  function commit(next: Omit<WorkspaceState, 'revision' | 'schemaVersion'>, notifyListeners = true) {
    state = {
      ...next,
      schemaVersion: state.schemaVersion,
      revision: notifyListeners ? state.revision + 1 : state.revision,
    }
    if (notifyListeners) notify()
  }

  function nextPaneId(): string {
    do {
      paneCounter += 1
    } while (state.layout.panes[`pane_${paneCounter}`])
    return `pane_${paneCounter}`
  }

  function nextTabId(): string {
    do {
      tabCounter += 1
    } while (findTab(state.layout, `tab_${tabCounter}`))
    return `tab_${tabCounter}`
  }

  function nextSplitId(): string {
    splitCounter += 1
    return `split_${splitCounter}`
  }

  function applyLayout(
    layout: WorkspaceLayout,
    focusedPaneId = state.focusedPaneId,
    viewStates = state.viewStates,
  ) {
    if (layout === state.layout && focusedPaneId === state.focusedPaneId) return
    const paneIds = listPaneIds(layout)
    const focused = paneIds.includes(focusedPaneId) ? focusedPaneId : (paneIds[0] ?? state.focusedPaneId)
    commit({ workspaceId: state.workspaceId, layout, focusedPaneId: focused, viewStates })
  }

  function restoreState(next: WorkspaceState) {
    state = { ...next, viewStates: { ...next.viewStates } }
    notify()
  }

  return {
    getSnapshot() {
      return state
    },
    getServerSnapshot() {
      return state
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    subscriberCount() {
      return listeners.size
    },

    openTab(content, openOptions = {}) {
      const paneId =
        openOptions.paneId && state.layout.panes[openOptions.paneId]
          ? openOptions.paneId
          : state.focusedPaneId
      const tabId = openOptions.tabId ?? nextTabId()
      const layout = insertTab(state.layout, paneId, { tabId, content }, openOptions.index)
      if (layout !== state.layout) {
        commit({
          workspaceId: state.workspaceId,
          layout,
          focusedPaneId: paneId,
          viewStates: state.viewStates,
        })
        return tabId
      }
      // 内容已在别处打开（tabId 冲突）：不复制标签，只把焦点交给已有标签。
      const existing = findTab(state.layout, tabId)
      if (existing) {
        applyLayout(focusTabInLayout(state.layout, existing.paneId, tabId), existing.paneId)
      }
      return tabId
    },

    closeTab(tabId) {
      const existing = findTab(state.layout, tabId)
      if (!existing) return
      const layout = closeTabInLayout(state.layout, existing.paneId, tabId)
      if (layout === state.layout) return
      const viewStates = { ...state.viewStates }
      delete viewStates[viewStateKey(existing.paneId, tabId)]
      commit({ workspaceId: state.workspaceId, layout, focusedPaneId: state.focusedPaneId, viewStates })
    },

    focusTab(paneId, tabId) {
      applyLayout(focusTabInLayout(state.layout, paneId, tabId), paneId)
    },

    focusPane(paneId) {
      if (!state.layout.panes[paneId]) return
      applyLayout(state.layout, paneId)
    },

    split(paneId, axis, splitOptions = {}) {
      const newPaneId = nextPaneId()
      const layout = splitPaneInLayout(state.layout, paneId, {
        axis,
        newPaneId,
        newSplitId: nextSplitId(),
        ratio: splitOptions.ratio,
        maxPanes: splitOptions.maxPanes ?? maxPanes,
      })
      if (layout === state.layout) return null
      applyLayout(layout, paneId)
      return newPaneId
    },

    closePane(paneId) {
      const layout = removePaneInLayout(state.layout, paneId)
      if (layout === state.layout) return
      const viewStates = Object.fromEntries(
        Object.entries(state.viewStates).filter(([key]) => !key.startsWith(`${paneId}::`)),
      )
      // 关掉的正是焦点分区时必须把焦点交给仍在树里的分区：留下的 `focusedPaneId`
      // 指向一个不存在的 pane 会让后面的打开落到空处（`openTab` 靠它选 pane）。
      const paneIds = listPaneIds(layout)
      const focusedPaneId = paneIds.includes(state.focusedPaneId)
        ? state.focusedPaneId
        : (paneIds[0] ?? state.focusedPaneId)
      commit({ workspaceId: state.workspaceId, layout, focusedPaneId, viewStates })
    },

    setRatio(splitId, ratio) {
      applyLayout(setRatioInLayout(state.layout, splitId, ratio))
    },

    moveTab(tabId, toPaneId, index) {
      const existing = findTab(state.layout, tabId)
      if (!existing) return
      const layout = moveTabInLayout(state.layout, {
        tabId,
        fromPaneId: existing.paneId,
        toPaneId,
        index,
      })
      if (layout === state.layout) return
      applyLayout(layout, toPaneId, moveViewState(state.viewStates, existing.paneId, toPaneId, tabId))
    },

    getViewState(viewKey) {
      return state.viewStates[viewKey]
    },

    setViewState(viewKey, value) {
      if (sameViewState(state.viewStates[viewKey], value)) return
      commit(
        {
          workspaceId: state.workspaceId,
          layout: state.layout,
          focusedPaneId: state.focusedPaneId,
          viewStates: { ...state.viewStates, [viewKey]: value },
        },
        false,
      )
    },

    clearViewState(viewKey) {
      if (!(viewKey in state.viewStates)) return
      const viewStates = { ...state.viewStates }
      delete viewStates[viewKey]
      commit(
        { workspaceId: state.workspaceId, layout: state.layout, focusedPaneId: state.focusedPaneId, viewStates },
        false,
      )
    },

    restoreState,

    reset(resetOptions = {}) {
      const paneId = resetOptions.paneId ?? 'pane_1'
      state = emptyWorkspaceState(resetOptions.workspaceId ?? workspaceId, paneId)
      notify()
    },
  }
}

/** 模块级单例：Shell 挂载 WorkspaceHost 时使用；测试用 `createWorkspaceStore` 隔离。 */
export const workspaceStore: WorkspaceStore = createWorkspaceStore()

export function useWorkspaceState(store: WorkspaceStore = workspaceStore): WorkspaceState {
  return useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot)
}

function sameViewState(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (a === undefined || b === undefined) return false
  try {
    return JSON.stringify(a) === JSON.stringify(b)
  } catch {
    return false
  }
}

/**
 * 把 tab 的视图状态从源 pane 搬到目标 pane（D-33）。
 *
 * `viewStates` 的键是 `paneId::tabId`，布局移动只改 tab 的归属，状态必须跟着
 * 一起走：否则同一份内容换到另一个 pane 就丢掉滚动位置、未保存草稿和 OpenUI
 * 交互状态，而旧键还留在已不含该 tab 的 pane 下。
 *
 * 同一 pane 内重排不需要搬（键不变）；源 pane 没有记录时不动其它键。
 */
function moveViewState(
  viewStates: Record<string, unknown>,
  fromPaneId: string,
  toPaneId: string,
  tabId: string,
): Record<string, unknown> {
  if (fromPaneId === toPaneId) return viewStates
  const fromKey = viewStateKey(fromPaneId, tabId)
  if (!(fromKey in viewStates)) return viewStates
  const toKey = viewStateKey(toPaneId, tabId)
  const next = { ...viewStates, [toKey]: viewStates[fromKey] }
  delete next[fromKey]
  return next
}
