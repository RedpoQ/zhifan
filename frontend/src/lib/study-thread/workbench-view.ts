/**
 * 中央学习工作台的**视图状态唯一所有者**（#216 A2）。
 *
 * 一个学习线程同一时刻只有一个视图：`1. 建模理解` / `2. 巩固测验` / `3. 坑点笔记`。
 * 顺序、编号、可见文案与快捷键都在这里定义，页面不再各写一份。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2「页面」「组件」「lib」）：
 * - 本模块拥有「当前视图」这一个 UI 状态；它**不拥有任何学习事实**（内容相位归
 *   `pane-content-state.ts`，草稿归 `draft-persistence.ts`）；
 * - 持久化只落在 `localStorage`，键按线程区分：刷新后回到上次视图（S1 验收）；
 * - 快捷键判定（⌘1/2/3、Ctrl+1/2/3）也只有这里一份。
 */
import { useSyncExternalStore } from 'react'

import type { CentralStageTab } from './thread-workbench-bridge'

export type WorkbenchViewId = 'model' | 'quiz' | 'pitfall'

export type WorkbenchViewSpec = {
  id: WorkbenchViewId
  /** 1 起的视图序号：可见文案的前缀「1.」与键盘数字都来自它。 */
  position: 1 | 2 | 3
  /** 视图名（不含序号）。 */
  label: string
}

/** 视图顺序的唯一定义。改顺序/改名只改这里。 */
export const WORKBENCH_VIEWS: readonly WorkbenchViewSpec[] = [
  { id: 'model', position: 1, label: '建模理解' },
  { id: 'quiz', position: 2, label: '巩固测验' },
  { id: 'pitfall', position: 3, label: '坑点笔记' },
]

export const DEFAULT_WORKBENCH_VIEW: WorkbenchViewId = 'model'

const STORAGE_PREFIX = 'zhifan.thread.workbench-view:'

function isWorkbenchViewId(value: unknown): value is WorkbenchViewId {
  return value === 'model' || value === 'quiz' || value === 'pitfall'
}

/** 视图的可见标题（含序号），例如 `1. 建模理解`。 */
export function viewTitle(spec: WorkbenchViewSpec): string {
  return `${spec.position}. ${spec.label}`
}

/** 快捷键提示里的数字键，例如 `1`。 */
export function viewShortcutKey(spec: WorkbenchViewSpec): string {
  return String(spec.position)
}

export function viewSpecOf(id: WorkbenchViewId): WorkbenchViewSpec {
  const spec = WORKBENCH_VIEWS.find((item) => item.id === id)
  // 类型上不可能发生；真发生时保底返回默认视图的规格而不是抛错白屏。
  return spec ?? WORKBENCH_VIEWS[0]!
}

/**
 * 桥接请求 → 视图。AgentDock 与工作区用 `CentralStageTab` 请求「打开某个中央内容」，
 * 页面把它翻译成视图；两边各自保留自己的词汇，映射只在这里一份。
 */
export function viewForCentralTab(tab: CentralStageTab | null): WorkbenchViewId | null {
  switch (tab) {
    case 'source':
    case 'explainer':
      return 'model'
    case 'challenge':
      return 'quiz'
    case 'draft':
      return 'pitfall'
    case null:
      return null
  }
}

/** 视图 → 桥接标签：用户自己切视图时同步给桥，不留下一个对不上的旧标签。 */
export function centralTabForView(view: WorkbenchViewId): CentralStageTab {
  switch (view) {
    case 'model':
      return 'explainer'
    case 'quiz':
      return 'challenge'
    case 'pitfall':
      return 'draft'
  }
}

function storageKeyOf(threadId: string): string {
  return `${STORAGE_PREFIX}${threadId}`
}

function readStoredView(threadId: string): WorkbenchViewId | null {
  if (!threadId || typeof localStorage === 'undefined') return null
  try {
    const raw = localStorage.getItem(storageKeyOf(threadId))
    return isWorkbenchViewId(raw) ? raw : null
  } catch {
    return null
  }
}

function writeStoredView(threadId: string, view: WorkbenchViewId) {
  if (!threadId || typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(storageKeyOf(threadId), view)
  } catch {
    // 存储失败不影响本会话：内存里的视图仍然正确。
  }
}

let viewsByThread: Record<string, WorkbenchViewId> = {}
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function currentView(threadId: string): WorkbenchViewId {
  const known = viewsByThread[threadId]
  if (known) return known
  const stored = readStoredView(threadId)
  if (stored) {
    viewsByThread = { ...viewsByThread, [threadId]: stored }
    return stored
  }
  return DEFAULT_WORKBENCH_VIEW
}

export const workbenchViewStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },

  getView(threadId: string): WorkbenchViewId {
    return currentView(threadId)
  },

  setView(threadId: string, view: WorkbenchViewId) {
    if (!threadId) return
    if (currentView(threadId) === view) return
    viewsByThread = { ...viewsByThread, [threadId]: view }
    writeStoredView(threadId, view)
    emit()
  },

  resetForTests() {
    viewsByThread = {}
    listeners.clear()
  },
}

export function useWorkbenchView(threadId: string): WorkbenchViewId {
  const subscribe = (listener: () => void) => workbenchViewStore.subscribe(listener)
  const getSnapshot = () => currentView(threadId)
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}

/** 快捷键事件里只关心这些字段（`KeyboardEvent` 的子集，便于单测直接构造）。 */
export type ShortcutEventLike = {
  key: string
  code?: string
  metaKey: boolean
  ctrlKey: boolean
  altKey: boolean
  shiftKey: boolean
  isComposing?: boolean
}

/**
 * ⌘/Ctrl + 1/2/3 → 视图。不是这三种组合、或带 alt/shift/输入法组合时返回 `null`。
 * 数字与视图的对应关系来自 {@link WORKBENCH_VIEWS}，不在这里另写一份。
 */
export function viewFromShortcutEvent(event: ShortcutEventLike): WorkbenchViewId | null {
  if (event.isComposing) return null
  if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return null
  const digit = event.key && /^[1-9]$/.test(event.key) ? event.key : event.code?.replace(/^Digit/, '')
  if (!digit) return null
  const spec = WORKBENCH_VIEWS.find((item) => String(item.position) === digit)
  return spec ? spec.id : null
}
