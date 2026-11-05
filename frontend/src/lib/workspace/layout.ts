/**
 * Split tree 与 pane/tab 的纯函数层。
 *
 * 所有操作都是纯函数：输入 `WorkspaceLayout`，返回新的 `WorkspaceLayout`。
 * 非法输入是 **no-op**（返回同一个引用），调用方可以用 `===` 判断是否变化；
 * 这样 store 只在真正变化时才递增 revision 并通知订阅者。
 *
 * 身份规则：
 * - `paneId` / `tabId` / `splitId` 全工作区唯一；
 * - `tabId` 不能同时出现在两个 pane（同一内容可以是两个 tab，`tabId` 仍唯一）；
 * - 空 pane 是合法状态（用户拖走最后一个 tab 后仍然保留分区，合并是显式动作）。
 */

import type { TabContent } from './content-ref'

export type SplitAxis = 'horizontal' | 'vertical'

export type LayoutNode =
  | { kind: 'pane'; paneId: string }
  | {
      kind: 'split'
      splitId: string
      axis: SplitAxis
      ratio: number
      first: LayoutNode
      second: LayoutNode
    }

export type Tab = { tabId: string; content: TabContent }

export type Pane = { paneId: string; tabs: Tab[]; activeTabId: string | null }

export type PaneMap = Record<string, Pane>

export type WorkspaceLayout = { root: LayoutNode; panes: PaneMap }

/** 可见 pane 上限的默认值。实现参数，不是永久产品约束（W0 2026-11-05 决策）。 */
export const DEFAULT_MAX_PANES = 4

export const DEFAULT_SPLIT_RATIO = 0.5
export const MIN_SPLIT_RATIO = 0.1
export const MAX_SPLIT_RATIO = 0.9

export function clampRatio(ratio: number): number {
  if (!Number.isFinite(ratio)) return DEFAULT_SPLIT_RATIO
  if (ratio < MIN_SPLIT_RATIO) return MIN_SPLIT_RATIO
  if (ratio > MAX_SPLIT_RATIO) return MAX_SPLIT_RATIO
  return ratio
}

export function createLayout(paneId: string): WorkspaceLayout {
  return {
    root: { kind: 'pane', paneId },
    panes: { [paneId]: { paneId, tabs: [], activeTabId: null } },
  }
}

export function countPanes(layout: WorkspaceLayout): number {
  return listPaneIds(layout).length
}

/** 树序（先 first 后 second）的 pane id 列表。 */
export function listPaneIds(layout: WorkspaceLayout): string[] {
  const out: string[] = []
  collectPaneIds(layout.root, out)
  return out
}

function collectPaneIds(node: LayoutNode, out: string[]) {
  if (node.kind === 'pane') {
    out.push(node.paneId)
    return
  }
  collectPaneIds(node.first, out)
  collectPaneIds(node.second, out)
}

export function findPane(layout: WorkspaceLayout, paneId: string): Pane | null {
  if (!layout.panes[paneId]) return null
  return listPaneIds(layout).includes(paneId) ? layout.panes[paneId] : null
}

export function findTab(layout: WorkspaceLayout, tabId: string): { paneId: string; tab: Tab } | null {
  for (const paneId of listPaneIds(layout)) {
    const pane = layout.panes[paneId]
    if (!pane) continue
    const tab = pane.tabs.find((candidate) => candidate.tabId === tabId)
    if (tab) return { paneId, tab }
  }
  return null
}

export function findSplit(
  layout: WorkspaceLayout,
  splitId: string,
): Extract<LayoutNode, { kind: 'split' }> | null {
  let found: Extract<LayoutNode, { kind: 'split' }> | null = null
  walk(layout.root, (node) => {
    if (node.kind === 'split' && node.splitId === splitId) found = node
  })
  return found
}

function walk(node: LayoutNode, visit: (node: LayoutNode) => void) {
  visit(node)
  if (node.kind === 'split') {
    walk(node.first, visit)
    walk(node.second, visit)
  }
}

export function canSplit(layout: WorkspaceLayout, maxPanes: number = DEFAULT_MAX_PANES): boolean {
  return countPanes(layout) < maxPanes
}

export type SplitPaneOptions = {
  axis: SplitAxis
  /** 新 pane 的 id，由调用方（store）生成，保证纯函数可测。 */
  newPaneId: string
  /** 新分屏节点的 id，由调用方生成。 */
  newSplitId: string
  ratio?: number
  maxPanes?: number
}

/**
 * 把一个 pane 叶子替换成 split(first=原 pane, second=新空 pane)。
 * 达到 `maxPanes`、id 冲突或 pane 不存在时是 no-op。
 */
export function splitPane(
  layout: WorkspaceLayout,
  paneId: string,
  options: SplitPaneOptions,
): WorkspaceLayout {
  const { axis, newPaneId, newSplitId, ratio = DEFAULT_SPLIT_RATIO, maxPanes = DEFAULT_MAX_PANES } = options
  if (!findPane(layout, paneId)) return layout
  if (layout.panes[newPaneId]) return layout
  if (findSplit(layout, newSplitId)) return layout
  if (countPanes(layout) >= maxPanes) return layout

  const replaced = updateLeaf(layout.root, paneId, {
    kind: 'split',
    splitId: newSplitId,
    axis,
    ratio: clampRatio(ratio),
    first: { kind: 'pane', paneId },
    second: { kind: 'pane', paneId: newPaneId },
  })
  if (!replaced) return layout

  return {
    root: replaced,
    panes: {
      ...layout.panes,
      [newPaneId]: { paneId: newPaneId, tabs: [], activeTabId: null },
    },
  }
}

/**
 * 移除一个 pane。父 split 塌缩为兄弟子树。只有一个 pane 时是 no-op：
 * 工作区必须始终保留至少一个可见分区。
 */
export function removePane(layout: WorkspaceLayout, paneId: string): WorkspaceLayout {
  if (!findPane(layout, paneId)) return layout
  if (countPanes(layout) <= 1) return layout

  const result = removeLeaf(layout.root, paneId)
  if (!result.removed || !result.node) return layout

  const panes: PaneMap = { ...layout.panes }
  delete panes[paneId]
  return { root: result.node, panes }
}

/** 调整分屏比例；越界会 clamp 到 [0.1, 0.9]。未知 splitId 是 no-op。 */
export function setRatio(layout: WorkspaceLayout, splitId: string, ratio: number): WorkspaceLayout {
  const next = clampRatio(ratio)
  let changed = false
  const root = mapSplit(layout.root, splitId, (node) => {
    if (node.ratio === next) return node
    changed = true
    return { ...node, ratio: next }
  })
  if (!changed) return layout
  return { root, panes: layout.panes }
}

/** 插入（或聚焦已存在的）tab。`tabId` 已存在于**其它** pane 时是 no-op。 */
export function insertTab(
  layout: WorkspaceLayout,
  paneId: string,
  tab: Tab,
  index?: number,
): WorkspaceLayout {
  const pane = findPane(layout, paneId)
  if (!pane) return layout

  const existing = findTab(layout, tab.tabId)
  if (existing) {
    if (existing.paneId === paneId) return focusTab(layout, paneId, tab.tabId)
    return layout
  }

  const tabs = insertAt(pane.tabs, tab, normalizeIndex(index, pane.tabs.length))
  return {
    root: layout.root,
    panes: { ...layout.panes, [paneId]: { ...pane, tabs, activeTabId: tab.tabId } },
  }
}

/** 关闭 tab；活动 tab 回落到左邻，没有左邻则取右邻，空 pane 保持为空。 */
export function closeTab(layout: WorkspaceLayout, paneId: string, tabId: string): WorkspaceLayout {
  const pane = findPane(layout, paneId)
  if (!pane) return layout
  const index = pane.tabs.findIndex((tab) => tab.tabId === tabId)
  if (index < 0) return layout

  const tabs = pane.tabs.filter((tab) => tab.tabId !== tabId)
  const activeTabId =
    pane.activeTabId !== tabId
      ? pane.activeTabId
      : (tabs[Math.max(0, index - 1)]?.tabId ?? null)

  return {
    root: layout.root,
    panes: { ...layout.panes, [paneId]: { ...pane, tabs, activeTabId } },
  }
}

export function focusTab(layout: WorkspaceLayout, paneId: string, tabId: string): WorkspaceLayout {
  const pane = findPane(layout, paneId)
  if (!pane) return layout
  if (!pane.tabs.some((tab) => tab.tabId === tabId)) return layout
  if (pane.activeTabId === tabId) return layout
  return {
    root: layout.root,
    panes: { ...layout.panes, [paneId]: { ...pane, activeTabId: tabId } },
  }
}

export type MoveTabRequest = {
  tabId: string
  fromPaneId: string
  toPaneId: string
  /** 目标 pane 内的插入位置；省略时追加到末尾。 */
  index?: number
}

/** 移动 tab 引用（不复制内容）。跨 pane 时两边的活动 tab 同时更新。 */
export function moveTab(layout: WorkspaceLayout, request: MoveTabRequest): WorkspaceLayout {
  const { tabId, fromPaneId, toPaneId, index } = request
  const source = findPane(layout, fromPaneId)
  const target = findPane(layout, toPaneId)
  if (!source || !target) return layout

  const fromIndex = source.tabs.findIndex((tab) => tab.tabId === tabId)
  if (fromIndex < 0) return layout
  const tab = source.tabs[fromIndex]

  if (fromPaneId === toPaneId) {
    const rest = source.tabs.filter((candidate) => candidate.tabId !== tabId)
    const tabs = insertAt(rest, tab, normalizeIndex(index, rest.length))
    if (sameTabOrder(tabs, source.tabs)) return layout
    return {
      root: layout.root,
      panes: { ...layout.panes, [fromPaneId]: { ...source, tabs, activeTabId: tabId } },
    }
  }

  const sourceTabs = source.tabs.filter((candidate) => candidate.tabId !== tabId)
  const sourceActiveTabId =
    source.activeTabId === tabId
      ? (sourceTabs[Math.max(0, fromIndex - 1)]?.tabId ?? null)
      : source.activeTabId
  const targetTabs = insertAt(target.tabs, tab, normalizeIndex(index, target.tabs.length))

  return {
    root: layout.root,
    panes: {
      ...layout.panes,
      [fromPaneId]: { ...source, tabs: sourceTabs, activeTabId: sourceActiveTabId },
      [toPaneId]: { ...target, tabs: targetTabs, activeTabId: tabId },
    },
  }
}

/**
 * 把布局修回合法状态：
 * 1. 树里重复出现的 pane 叶子只保留第一次出现（后续叶子由兄弟子树取代）；
 * 2. 每个叶子都有 pane 记录，树外 pane 记录被丢弃；
 * 3. 同一个 `tabId` 只保留第一次出现；`activeTabId` 必须指向存在的 tab；
 * 4. split 比例 clamp 到 [0.1, 0.9]。
 *
 * 已经合法时返回同一个引用。
 */
export function normalize(layout: WorkspaceLayout): WorkspaceLayout {
  const seenPaneIds = new Set<string>()
  const deduped = dedupeLeaves(layout.root, seenPaneIds)
  const root = deduped.node ?? layout.root

  let changed = deduped.changed
  const seenTabIds = new Set<string>()
  const panes: PaneMap = {}

  for (const paneId of collectPaneIdsOf(root)) {
    const source = layout.panes[paneId]
    if (!source) changed = true
    const tabs: Tab[] = []
    for (const tab of source?.tabs ?? []) {
      if (seenTabIds.has(tab.tabId)) {
        changed = true
        continue
      }
      seenTabIds.add(tab.tabId)
      tabs.push(tab)
    }
    if (source && tabs.length !== source.tabs.length) changed = true
    const activeTabId =
      source && tabs.some((tab) => tab.tabId === source.activeTabId)
        ? source.activeTabId
        : (tabs[0]?.tabId ?? null)
    if (!source || activeTabId !== source.activeTabId) changed = true
    panes[paneId] = { paneId, tabs, activeTabId }
  }

  if (!changed) {
    const ratioChanged = hasUnclampedRatio(root)
    if (!ratioChanged) return layout
    return { root: clampRatios(root), panes }
  }

  return { root: clampRatios(root), panes }
}

function collectPaneIdsOf(node: LayoutNode): string[] {
  const out: string[] = []
  collectPaneIds(node, out)
  return out
}

function hasUnclampedRatio(node: LayoutNode): boolean {
  if (node.kind === 'pane') return false
  if (clampRatio(node.ratio) !== node.ratio) return true
  return hasUnclampedRatio(node.first) || hasUnclampedRatio(node.second)
}

function clampRatios(node: LayoutNode): LayoutNode {
  if (node.kind === 'pane') return node
  const ratio = clampRatio(node.ratio)
  const first = clampRatios(node.first)
  const second = clampRatios(node.second)
  if (ratio === node.ratio && first === node.first && second === node.second) return node
  return { ...node, ratio, first, second }
}

function dedupeLeaves(
  node: LayoutNode,
  seen: Set<string>,
): { node: LayoutNode | null; changed: boolean } {
  if (node.kind === 'pane') {
    if (seen.has(node.paneId)) return { node: null, changed: true }
    seen.add(node.paneId)
    return { node, changed: false }
  }

  const first = dedupeLeaves(node.first, seen)
  const second = dedupeLeaves(node.second, seen)

  if (!first.node && !second.node) return { node: null, changed: true }
  if (!first.node) return { node: second.node, changed: true }
  if (!second.node) return { node: first.node, changed: true }
  if (first.node === node.first && second.node === node.second) return { node, changed: false }
  return { node: { ...node, first: first.node, second: second.node }, changed: true }
}

function updateLeaf(node: LayoutNode, paneId: string, replacement: LayoutNode): LayoutNode | null {
  if (node.kind === 'pane') return node.paneId === paneId ? replacement : null
  const first = updateLeaf(node.first, paneId, replacement)
  if (first) return { ...node, first }
  const second = updateLeaf(node.second, paneId, replacement)
  if (second) return { ...node, second }
  return null
}

function removeLeaf(
  node: LayoutNode,
  paneId: string,
): { node: LayoutNode | null; removed: boolean } {
  if (node.kind === 'pane') {
    return node.paneId === paneId ? { node: null, removed: true } : { node, removed: false }
  }

  const first = removeLeaf(node.first, paneId)
  if (first.removed) {
    return { node: first.node ? { ...node, first: first.node } : node.second, removed: true }
  }
  const second = removeLeaf(node.second, paneId)
  if (second.removed) {
    return { node: second.node ? { ...node, second: second.node } : node.first, removed: true }
  }
  return { node, removed: false }
}

function mapSplit(
  node: LayoutNode,
  splitId: string,
  update: (node: Extract<LayoutNode, { kind: 'split' }>) => LayoutNode,
): LayoutNode {
  if (node.kind === 'pane') return node
  if (node.splitId === splitId) return update(node)
  const first = mapSplit(node.first, splitId, update)
  if (first !== node.first) return { ...node, first }
  const second = mapSplit(node.second, splitId, update)
  if (second !== node.second) return { ...node, second }
  return node
}

function insertAt<T>(items: T[], item: T, index: number): T[] {
  const next = [...items]
  next.splice(index, 0, item)
  return next
}

function normalizeIndex(index: number | undefined, length: number): number {
  if (index === undefined || !Number.isInteger(index) || index < 0) return length
  return index > length ? length : index
}

function sameTabOrder(a: Tab[], b: Tab[]): boolean {
  if (a.length !== b.length) return false
  return a.every((tab, index) => tab.tabId === b[index]?.tabId)
}
