import { describe, expect, it } from 'vitest'

import {
  createMemorySnapshotPort,
  type SnapshotPort,
  decodeWorkspaceSnapshot,
  deserializeWorkspace,
  loadWorkspaceSnapshot,
  saveWorkspaceSnapshot,
  serializeWorkspace,
  snapshotFromState,
  WORKSPACE_SCHEMA_VERSION,
} from './workspace-snapshot'
import { createWorkspaceStore, type WorkspaceState } from './workspace-store'

function stateWithTwoPanes(): WorkspaceState {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab({ kind: 'note', id: 'note_1', revision: 2 })
  const secondPane = store.split('pane_1', 'horizontal')
  if (!secondPane) throw new Error('split failed')
  store.openTab({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }, { paneId: secondPane })
  store.setViewState('pane_1::tab_1', { scrollTop: 120 })
  return store.getSnapshot()
}

describe('快照往返', () => {
  it('布局、标签、视图状态无损往返', () => {
    const state = stateWithTwoPanes()
    const decoded = deserializeWorkspace(serializeWorkspace(state))
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.reason)

    expect(decoded.migratedFrom).toBeNull()
    expect(decoded.state.schemaVersion).toBe(WORKSPACE_SCHEMA_VERSION)
    expect(decoded.state.workspaceId).toBe('ws_1')
    expect(decoded.state.layout).toEqual(state.layout)
    expect(decoded.state.focusedPaneId).toBe(state.focusedPaneId)
    expect(decoded.state.viewStates).toEqual({ 'pane_1::tab_1': { scrollTop: 120 } })
  })

  it('讲解标签（含版本）往返后仍是两份不同内容，不退回占位', () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'explainer', id: 'art_a', revision: 1 })
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    // 同一 artifact 的新版本：与上一份并存，不是替换。
    store.openTab({ kind: 'explainer', id: 'art_a', revision: 2 }, { paneId: secondPane })

    const decoded = deserializeWorkspace(serializeWorkspace(store.getSnapshot()))
    expect(decoded.ok).toBe(true)
    if (!decoded.ok) throw new Error(decoded.reason)

    const restored = createWorkspaceStore()
    restored.restoreState(decoded.state)
    expect(restored.getSnapshot().layout.panes).toEqual(store.getSnapshot().layout.panes)
    expect(restored.getSnapshot().layout.panes.pane_1.tabs[0]!.content).toEqual({
      kind: 'explainer',
      id: 'art_a',
      revision: 1,
    })
    expect(restored.getSnapshot().layout.panes.pane_2.tabs[0]!.content).toEqual({
      kind: 'explainer',
      id: 'art_a',
      revision: 2,
    })
  })

  it('快照里的 panes 按树序输出', () => {
    const snapshot = snapshotFromState(stateWithTwoPanes())
    expect(snapshot.panes.map((pane) => pane.paneId)).toEqual(['pane_1', 'pane_2'])
  })
})

describe('坏快照只重置布局', () => {
  it('坏 JSON', () => {
    const result = deserializeWorkspace('{not json')
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('malformed-json')
    expect(result.recovered.layout.root).toEqual({ kind: 'pane', paneId: 'pane_1' })
    expect(result.recovered.layout.panes.pane_1.tabs).toEqual([])
  })

  it('不是对象', () => {
    const result = decodeWorkspaceSnapshot(['not', 'a', 'snapshot'])
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('not-an-object')
  })

  it('更高的 schemaVersion 不被猜测，降级为空布局并保留 workspaceId', () => {
    const state = stateWithTwoPanes()
    const result = decodeWorkspaceSnapshot({ ...snapshotFromState(state), schemaVersion: 99 })
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('unsupported-schema')
    expect(result.recovered.workspaceId).toBe('ws_1')
    expect(result.recovered.layout.panes.pane_1.tabs).toEqual([])
  })

  it('结构损坏的布局被拒绝，workspaceId 仍可读', () => {
    const state = stateWithTwoPanes()
    const result = decodeWorkspaceSnapshot({
      ...snapshotFromState(state),
      layout: { kind: 'mystery', paneId: 'pane_1' },
    })
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('invalid-layout')
    expect(result.recovered.workspaceId).toBe('ws_1')
    expect(result.recovered.revision).toBe(0)
  })

  it('缺少 workspaceId 视为元数据损坏', () => {
    const state = stateWithTwoPanes()
    const snapshot = snapshotFromState(state) as Record<string, unknown>
    delete snapshot.workspaceId
    const result = decodeWorkspaceSnapshot(snapshot)
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('invalid-meta')
  })
})

describe('未知内容降级', () => {
  it('未知 kind 只把该标签降级为占位，不拒绝整个快照', () => {
    const state = stateWithTwoPanes()
    const snapshot = snapshotFromState(state)
    const rawPanes = snapshot.panes.map((pane) =>
      pane.paneId === 'pane_1'
        ? {
            paneId: 'pane_1',
            tabs: [{ tabId: 'tab_1', content: { kind: 'plan', id: 'plan_1' } }],
            activeTabId: 'tab_1',
          }
        : pane,
    )
    const result = decodeWorkspaceSnapshot({ ...snapshot, panes: rawPanes })

    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.reason)
    const tab = result.state.layout.panes.pane_1.tabs[0]
    expect(tab.content.kind).toBe('unresolved')
    if (tab.content.kind !== 'unresolved') throw new Error('expected placeholder')
    expect(tab.content.reason).toBe('unknown-kind')
    expect(tab.content.rawKind).toBe('plan')
    // 其它 pane 不受影响
    expect(result.state.layout.panes.pane_2.tabs).toHaveLength(1)
  })
})

describe('版本迁移', () => {
  it('没有 schemaVersion 的旧快照按 0 迁移到当前版本', () => {
    const legacy = {
      workspaceId: 'ws_legacy',
      revision: 4,
      layout: { kind: 'pane', paneId: 'pane_1' },
      panes: [
        {
          paneId: 'pane_1',
          tabs: [{ tabId: 'tab_1', content: { kind: 'note', id: 'note_1' } }],
        },
      ],
    }

    const result = decodeWorkspaceSnapshot(legacy)
    expect(result.ok).toBe(true)
    if (!result.ok) throw new Error(result.reason)
    expect(result.migratedFrom).toBe(0)
    expect(result.state.schemaVersion).toBe(WORKSPACE_SCHEMA_VERSION)
    expect(result.state.focusedPaneId).toBe('pane_1')
    expect(result.state.revision).toBe(4)
    expect(result.state.layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
  })

  it('迁移后仍然缺 workspaceId 的视作损坏', () => {
    const result = decodeWorkspaceSnapshot({ layout: { kind: 'pane', paneId: 'pane_1' }, panes: [] })
    expect(result.ok).toBe(false)
    if (result.ok) throw new Error('expected rejection')
    expect(result.reason).toBe('invalid-meta')
  })
})

describe('SnapshotPort', () => {
  it('没有快照时返回 absent（不是错误）', async () => {
    const loaded = await loadWorkspaceSnapshot(createMemorySnapshotPort(null))
    expect(loaded).toEqual({ status: 'absent' })
  })

  it('保存后能读回同一布局，并推进 revision', async () => {
    const port = createMemorySnapshotPort()
    const state = stateWithTwoPanes()

    const saved = await saveWorkspaceSnapshot(port, state, {
      expectedRevision: 0,
      now: () => '2026-11-05T00:00:00.000Z',
    })
    expect(saved).toEqual({ status: 'saved', revision: 1, savedAt: '2026-11-05T00:00:00.000Z' })
    expect(port.currentRevision()).toBe(1)

    const loaded = await loadWorkspaceSnapshot(port)
    expect(loaded.status).toBe('loaded')
    if (loaded.status !== 'loaded') throw new Error(loaded.status)
    expect(loaded.revision).toBe(1)
    expect(loaded.state.layout).toEqual(state.layout)
    expect(loaded.state.viewStates).toEqual(state.viewStates)
    expect(window.localStorage.length).toBe(0)
  })

  it('expectedRevision 不一致时返回 conflict，且不覆盖原快照', async () => {
    const port = createMemorySnapshotPort()
    const state = stateWithTwoPanes()
    await saveWorkspaceSnapshot(port, state, { expectedRevision: 0 })

    const conflicting = await saveWorkspaceSnapshot(port, state, { expectedRevision: 0 })
    expect(conflicting).toEqual({ status: 'conflict', currentRevision: 1 })
    expect(port.currentRevision()).toBe(1)
  })

  it('端口里是 JSON 字符串时按快照解码', async () => {
    const port = createMemorySnapshotPort(serializeWorkspace(stateWithTwoPanes()))
    const loaded = await loadWorkspaceSnapshot(port)

    expect(loaded.status).toBe('loaded')
    if (loaded.status !== 'loaded') throw new Error(loaded.status)
    expect(loaded.state.workspaceId).toBe('ws_1')
  })

  it('payload 无法解码时返回 invalid，并保留 revision 供下次保存使用', async () => {
    const port = createMemorySnapshotPort(
      {
        schemaVersion: WORKSPACE_SCHEMA_VERSION,
        workspaceId: 'ws_1',
        revision: 7,
        layout: { kind: 'mystery' },
        panes: [],
        viewStates: {},
      },
      7,
    )

    const loaded = await loadWorkspaceSnapshot(port)
    expect(loaded.status).toBe('invalid')
    if (loaded.status !== 'invalid') throw new Error(loaded.status)
    expect(loaded.revision).toBe(7)
    expect(loaded.reason).toBe('invalid-layout')
    expect(loaded.recovered.layout.root).toEqual({ kind: 'pane', paneId: 'pane_1' })
  })

  it('端口的 unavailable / reset-required 原样透传', async () => {
    const unavailable: SnapshotPort = {
      async load() {
        return { status: 'unavailable', message: '连不上', retryable: true }
      },
      async save() {
        return { status: 'failed', message: '连不上', retryable: true }
      },
    }
    expect(await loadWorkspaceSnapshot(unavailable)).toEqual({
      status: 'unavailable',
      message: '连不上',
      retryable: true,
    })

    const reset: SnapshotPort = {
      async load() {
        return { status: 'reset-required', reason: '服务端判定快照损坏' }
      },
      async save() {
        return { status: 'conflict', currentRevision: null }
      },
    }
    expect(await loadWorkspaceSnapshot(reset)).toEqual({
      status: 'reset-required',
      reason: '服务端判定快照损坏',
    })
  })
})
