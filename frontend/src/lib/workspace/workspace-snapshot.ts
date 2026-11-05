/**
 * 工作区快照：序列化、反序列化、版本迁移与“坏快照只重置布局”。
 *
 * 契约（W0 2026-11-05 决策）：
 * - 持久化实现归 W1 的 SQLite 表，`workspaceId` 由后端生成；
 * - 前端只用 {@link SnapshotPort} 隔离实现，**不写 localStorage**（该所有权仍属
 *   `lib/document-session.ts`）；
 * - 布局/标签 schema 不认识或损坏时，单个工作区降级为空布局并给出原因，
 *   不删除任何领域数据（笔记正文、资料、复习记录都不在这里）。
 *
 * 本模块不抛错：任何输入都返回 {@link SnapshotDecodeResult}。
 */

import { decodeContentRef, type TabContent } from './content-ref'
import {
  clampRatio,
  normalize,
  type LayoutNode,
  type Pane,
  type PaneMap,
  type SplitAxis,
  type Tab,
  type WorkspaceLayout,
} from './layout'
import type { WorkspaceState } from './workspace-store'

export const WORKSPACE_SCHEMA_VERSION = 1

/** 后端尚未生成 `workspaceId` 时的本地占位；不写盘，只在内存/受限场景使用。 */
export const WORKSPACE_DEFAULT_ID = 'workspace_local'

export type WorkspaceSnapshot = {
  schemaVersion: number
  workspaceId: string
  revision: number
  focusedPaneId: string
  layout: LayoutNode
  panes: Pane[]
  viewStates: Record<string, unknown>
  /** 最近一次成功保存的时间（ISO）；仅用于展示“恢复时间”。 */
  savedAt?: string
}

export type SnapshotRejectReason =
  | 'malformed-json'
  | 'not-an-object'
  | 'unsupported-schema'
  | 'invalid-meta'
  | 'invalid-layout'

export type SnapshotDecodeResult =
  | { ok: true; state: WorkspaceState; migratedFrom: number | null }
  | { ok: false; reason: SnapshotRejectReason; recovered: WorkspaceState }

/**
 * 持久化端口。W1 的 SQLite 实现落在此接口后面；本轮只有内存实现（测试与骨架）。
 */
export interface SnapshotPort {
  load(): Promise<unknown | null>
  save(snapshot: WorkspaceSnapshot): Promise<void>
}

export function createMemorySnapshotPort(seed: unknown = null): SnapshotPort & { current(): unknown } {
  let store: unknown = seed
  return {
    async load() {
      return store
    },
    async save(snapshot: WorkspaceSnapshot) {
      store = snapshot
    },
    current() {
      return store
    },
  }
}

/** 读出并解码；没有快照时返回空布局（不是错误）。 */
export async function loadWorkspaceSnapshot(port: SnapshotPort): Promise<SnapshotDecodeResult> {
  const raw = await port.load()
  if (raw === null || raw === undefined) {
    return { ok: true, state: emptyWorkspaceState(), migratedFrom: null }
  }
  if (typeof raw === 'string') return deserializeWorkspace(raw)
  return decodeWorkspaceSnapshot(raw)
}

export async function saveWorkspaceSnapshot(
  port: SnapshotPort,
  state: WorkspaceState,
  now: () => string = () => new Date().toISOString(),
): Promise<void> {
  await port.save({ ...snapshotFromState(state), savedAt: now() })
}

export function emptyWorkspaceSnapshot(
  workspaceId: string = WORKSPACE_DEFAULT_ID,
  paneId = 'pane_1',
): WorkspaceSnapshot {
  return {
    schemaVersion: WORKSPACE_SCHEMA_VERSION,
    workspaceId,
    revision: 0,
    focusedPaneId: paneId,
    layout: { kind: 'pane', paneId },
    panes: [{ paneId, tabs: [], activeTabId: null }],
    viewStates: {},
  }
}

export function emptyWorkspaceState(
  workspaceId: string = WORKSPACE_DEFAULT_ID,
  paneId = 'pane_1',
): WorkspaceState {
  return toWorkspaceState(emptyWorkspaceSnapshot(workspaceId, paneId))
}

export function snapshotFromState(state: WorkspaceState): WorkspaceSnapshot {
  return {
    schemaVersion: WORKSPACE_SCHEMA_VERSION,
    workspaceId: state.workspaceId,
    revision: state.revision,
    focusedPaneId: state.focusedPaneId,
    layout: state.layout.root,
    panes: collectPaneOrder(state.layout.root).flatMap((paneId) => {
      const pane = state.layout.panes[paneId]
      return pane ? [pane] : []
    }),
    viewStates: { ...state.viewStates },
  }
}

export function toWorkspaceState(snapshot: WorkspaceSnapshot): WorkspaceState {
  const panes: PaneMap = {}
  for (const pane of snapshot.panes) panes[pane.paneId] = pane
  return {
    schemaVersion: WORKSPACE_SCHEMA_VERSION,
    workspaceId: snapshot.workspaceId,
    revision: snapshot.revision,
    layout: { root: snapshot.layout, panes },
    focusedPaneId: snapshot.focusedPaneId,
    viewStates: { ...snapshot.viewStates },
  }
}

export function serializeWorkspace(state: WorkspaceState): string {
  return JSON.stringify(snapshotFromState(state))
}

export function deserializeWorkspace(raw: string): SnapshotDecodeResult {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return { ok: false, reason: 'malformed-json', recovered: emptyWorkspaceState() }
  }
  return decodeWorkspaceSnapshot(parsed)
}

/**
 * 从不可信输入解码。结构性损坏 → 空布局 + 原因；未知内容 kind 只降级为占位 tab。
 */
export function decodeWorkspaceSnapshot(value: unknown): SnapshotDecodeResult {
  if (!isRecord(value)) {
    return { ok: false, reason: 'not-an-object', recovered: emptyWorkspaceState() }
  }

  const workspaceId = readWorkspaceId(value)
  const version = readSchemaVersion(value)

  if (version > WORKSPACE_SCHEMA_VERSION) {
    return {
      ok: false,
      reason: 'unsupported-schema',
      recovered: emptyWorkspaceState(workspaceId),
    }
  }

  const migrated = migrateSnapshot(value, version)
  if (!migrated) {
    return { ok: false, reason: 'invalid-layout', recovered: emptyWorkspaceState(workspaceId) }
  }
  const migratedFrom = migrated.migratedFrom

  if (typeof migrated.value.workspaceId !== 'string' || migrated.value.workspaceId.length === 0) {
    return { ok: false, reason: 'invalid-meta', recovered: emptyWorkspaceState() }
  }
  const finalWorkspaceId = migrated.value.workspaceId

  const seenSplitIds = new Set<string>()
  const layout = decodeLayoutNode(migrated.value.layout, seenSplitIds)
  if (!layout) {
    return { ok: false, reason: 'invalid-layout', recovered: emptyWorkspaceState(finalWorkspaceId) }
  }

  const paneOrder = collectPaneOrder(layout)
  const decodedPanes = decodePanes(migrated.value.panes, new Set(paneOrder))
  const layoutWithPanes: WorkspaceLayout = {
    root: layout,
    panes: decodedPanes.panes,
  }
  const normalized = normalize(layoutWithPanes)
  const finalPaneOrder = collectPaneOrder(normalized.root)
  if (finalPaneOrder.length === 0) {
    return { ok: false, reason: 'invalid-layout', recovered: emptyWorkspaceState(finalWorkspaceId) }
  }

  const focusedCandidate = typeof migrated.value.focusedPaneId === 'string' ? migrated.value.focusedPaneId : ''
  const focusedPaneId = finalPaneOrder.includes(focusedCandidate)
    ? focusedCandidate
    : finalPaneOrder[0]

  const revision =
    typeof migrated.value.revision === 'number' && Number.isInteger(migrated.value.revision) && migrated.value.revision >= 0
      ? migrated.value.revision
      : 0

  return {
    ok: true,
    migratedFrom,
    state: {
      schemaVersion: WORKSPACE_SCHEMA_VERSION,
      workspaceId: finalWorkspaceId,
      revision,
      layout: normalized,
      focusedPaneId,
      viewStates: isRecord(migrated.value.viewStates) ? { ...migrated.value.viewStates } : {},
    },
  }
}

// ---------------------------------------------------------------------------
// 版本迁移
// ---------------------------------------------------------------------------

type SnapshotMigration = (value: Record<string, unknown>) => Record<string, unknown>

/**
 * 版本 N → N+1。新增版本时在这里加一项，并在 `WORKSPACE_SCHEMA_VERSION` 上加一；
 * 不重写旧步骤（与后端迁移约定同构）。
 */
const SNAPSHOT_MIGRATIONS: Record<number, SnapshotMigration> = {
  0: (value) => ({
    ...value,
    schemaVersion: 1,
    focusedPaneId:
      typeof value.focusedPaneId === 'string'
        ? value.focusedPaneId
        : legacyFirstPaneId(value.layout) ?? 'pane_1',
    viewStates: isRecord(value.viewStates) ? value.viewStates : {},
    panes: Array.isArray(value.panes) ? value.panes : [],
  }),
}

function migrateSnapshot(
  value: Record<string, unknown>,
  from: number,
): { value: Record<string, unknown>; migratedFrom: number | null } | null {
  let current: Record<string, unknown> = { ...value }
  let version = from
  let migratedFrom: number | null = null

  while (version < WORKSPACE_SCHEMA_VERSION) {
    const step = SNAPSHOT_MIGRATIONS[version]
    if (!step) return null
    current = step(current)
    if (migratedFrom === null) migratedFrom = version
    version += 1
  }

  return { value: current, migratedFrom }
}

function legacyFirstPaneId(layout: unknown): string | null {
  if (!isRecord(layout)) return null
  if (layout.kind === 'pane' && typeof layout.paneId === 'string') return layout.paneId
  if (layout.kind === 'split') {
    return legacyFirstPaneId(layout.first) ?? legacyFirstPaneId(layout.second)
  }
  return null
}

// ---------------------------------------------------------------------------
// 逐层解码
// ---------------------------------------------------------------------------

function decodeLayoutNode(value: unknown, seenSplitIds: Set<string>): LayoutNode | null {
  if (!isRecord(value)) return null

  if (value.kind === 'pane') {
    return isNonEmptyString(value.paneId) ? { kind: 'pane', paneId: value.paneId } : null
  }

  if (value.kind !== 'split') return null
  if (!isNonEmptyString(value.splitId)) return null
  if (seenSplitIds.has(value.splitId)) return null
  seenSplitIds.add(value.splitId)

  const axis: SplitAxis = value.axis === 'vertical' ? 'vertical' : 'horizontal'
  const ratio = typeof value.ratio === 'number' ? clampRatio(value.ratio) : 0.5
  const first = decodeLayoutNode(value.first, seenSplitIds)
  const second = decodeLayoutNode(value.second, seenSplitIds)
  if (!first || !second) return null

  return { kind: 'split', splitId: value.splitId, axis, ratio, first, second }
}

function decodePanes(value: unknown, treePaneIds: Set<string>): { panes: PaneMap } {
  const panes: PaneMap = {}
  if (!Array.isArray(value)) return { panes }

  for (const candidate of value) {
    if (!isRecord(candidate)) continue
    if (!isNonEmptyString(candidate.paneId)) continue
    const paneId = candidate.paneId
    // 树外的 pane 记录直接丢弃；树内的重复记录以第一条为准。
    if (!treePaneIds.has(paneId) || panes[paneId]) continue

    const tabs: Tab[] = []
    for (const rawTab of Array.isArray(candidate.tabs) ? candidate.tabs : []) {
      const tab = decodeTab(rawTab)
      if (tab) tabs.push(tab)
    }
    const activeTabId =
      typeof candidate.activeTabId === 'string' && tabs.some((tab) => tab.tabId === candidate.activeTabId)
        ? candidate.activeTabId
        : (tabs[0]?.tabId ?? null)

    panes[paneId] = { paneId, tabs, activeTabId }
  }

  return { panes }
}

function decodeTab(value: unknown): Tab | null {
  if (!isRecord(value)) return null
  // tabId 是身份本身；缺失则无法恢复这个标签（不影响其它标签）。
  if (!isNonEmptyString(value.tabId)) return null
  const content: TabContent = decodeContentRef(value.content)
  return { tabId: value.tabId, content }
}

function collectPaneOrder(node: LayoutNode): string[] {
  if (node.kind === 'pane') return [node.paneId]
  return [...collectPaneOrder(node.first), ...collectPaneOrder(node.second)]
}

function readWorkspaceId(value: Record<string, unknown>): string {
  return typeof value.workspaceId === 'string' && value.workspaceId.length > 0
    ? value.workspaceId
    : WORKSPACE_DEFAULT_ID
}

/** 没有 schemaVersion 的旧快照按 0 处理，交给迁移表。 */
function readSchemaVersion(value: Record<string, unknown>): number {
  if (typeof value.schemaVersion !== 'number' || !Number.isInteger(value.schemaVersion) || value.schemaVersion < 0) {
    return 0
  }
  return value.schemaVersion
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0
}
