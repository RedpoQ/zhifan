import { describe, expect, it, vi } from 'vitest'

import { contentRefIdentity } from './content-ref'
import { createMemorySnapshotPort, loadWorkspaceSnapshot, saveWorkspaceSnapshot } from './workspace-snapshot'
import { createWorkspaceStore, viewStateKey } from './workspace-store'

const NOTE = { kind: 'note' as const, id: 'note_1', revision: 2 }
const DOC = { kind: 'document' as const, id: 'doc_1' }

describe('订阅', () => {
  it('退订后订阅计数归零', () => {
    const store = createWorkspaceStore()
    const first = store.subscribe(() => undefined)
    const second = store.subscribe(() => undefined)

    expect(store.subscriberCount()).toBe(2)
    first()
    second()
    expect(store.subscriberCount()).toBe(0)
  })

  it('结构性变化只通知一次，no-op 不通知', () => {
    const store = createWorkspaceStore()
    const listener = vi.fn()
    store.subscribe(listener)

    store.openTab(NOTE)
    expect(listener).toHaveBeenCalledTimes(1)

    store.focusTab('pane_1', 'tab_1')
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('setViewState 不通知订阅者，但状态进入快照', () => {
    const store = createWorkspaceStore()
    const listener = vi.fn()
    store.subscribe(listener)

    store.setViewState(viewStateKey('pane_1', 'tab_1'), { scrollTop: 42 })

    expect(listener).not.toHaveBeenCalled()
    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toEqual({ scrollTop: 42 })
  })
})

describe('布局操作', () => {
  it('openTab 递增 revision 并把焦点交给目标 pane', () => {
    const store = createWorkspaceStore()
    const before = store.getSnapshot()
    store.openTab(NOTE)

    const after = store.getSnapshot()
    expect(after.revision).toBe(before.revision + 1)
    expect(after.layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
    expect(after.focusedPaneId).toBe('pane_1')
  })

  it('split 返回新 pane id；达到 maxPanes 上限时返回 null', () => {
    const store = createWorkspaceStore({ maxPanes: 1 })
    expect(store.split('pane_1', 'vertical')).toBeNull()

    const roomy = createWorkspaceStore()
    expect(roomy.split('pane_1', 'vertical')).toBe('pane_2')
    expect(roomy.getSnapshot().layout.panes.pane_2).toBeDefined()
  })

  it('同一 note 在两个 pane：两个 tab、同一身份、不同 view state key', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab(NOTE, { paneId: secondPane })

    const state = store.getSnapshot()
    const firstTab = state.layout.panes.pane_1.tabs[0]
    const secondTab = state.layout.panes.pane_2.tabs[0]

    expect(firstTab.tabId).not.toBe(secondTab.tabId)
    expect(contentRefIdentity(firstTab.content)).toBe(contentRefIdentity(secondTab.content))
    expect(viewStateKey('pane_1', firstTab.tabId)).not.toBe(viewStateKey(secondPane, secondTab.tabId))
  })

  it('两个视图的滚动状态互不影响', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab(NOTE, { paneId: secondPane })

    const firstKey = viewStateKey('pane_1', 'tab_1')
    const secondKey = viewStateKey(secondPane, 'tab_2')
    store.setViewState(firstKey, { scrollTop: 10 })
    store.setViewState(secondKey, { scrollTop: 900 })

    expect(store.getViewState(firstKey)).toEqual({ scrollTop: 10 })
    expect(store.getViewState(secondKey)).toEqual({ scrollTop: 900 })
  })

  it('moveTab 由 store 解析源 pane', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab(DOC)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')

    store.moveTab('tab_2', secondPane)

    const state = store.getSnapshot()
    expect(state.layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
    expect(state.layout.panes.pane_2.tabs.map((tab) => tab.tabId)).toEqual(['tab_2'])
    expect(state.focusedPaneId).toBe(secondPane)
  })

  /**
   * D-33: view state 的键带 pane。跨 pane 移动只换了 tab 的归属，状态必须跟着走，
   * 否则拖一次标签就丢掉滚动位置、未保存草稿和 OpenUI 交互状态。
   */
  it('moveTab 跨 pane 时把 view state 一起搬到新键', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab(DOC)
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')

    const saved = { scrollTop: 240, draft: '未保存的草稿' }
    store.setViewState(viewStateKey('pane_1', 'tab_2'), saved)

    store.moveTab('tab_2', secondPane)

    expect(store.getViewState(viewStateKey(secondPane, 'tab_2'))).toEqual(saved)
    expect(store.getViewState(viewStateKey('pane_1', 'tab_2'))).toBeUndefined()
  })

  it('moveTab 同 pane 内重排保留原键', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.openTab(DOC)
    const saved = { scrollTop: 12 }
    store.setViewState(viewStateKey('pane_1', 'tab_2'), saved)

    store.moveTab('tab_2', 'pane_1', 0)

    expect(store.getSnapshot().layout.panes.pane_1.tabs.map((tab) => tab.tabId)).toEqual(['tab_2', 'tab_1'])
    expect(store.getViewState(viewStateKey('pane_1', 'tab_2'))).toEqual(saved)
  })

  it('closeTab 清掉对应 view state', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.setViewState(viewStateKey('pane_1', 'tab_1'), { scrollTop: 1 })

    store.closeTab('tab_1')

    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toBeUndefined()
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toEqual([])
  })

  it('closePane 移除 pane 与它的 view state', () => {
    const store = createWorkspaceStore()
    const secondPane = store.split('pane_1', 'vertical')
    if (!secondPane) throw new Error('split failed')
    store.openTab(NOTE, { paneId: secondPane })
    store.setViewState(viewStateKey(secondPane, 'tab_1'), { scrollTop: 5 })

    store.closePane(secondPane)

    const state = store.getSnapshot()
    expect(state.layout.panes[secondPane]).toBeUndefined()
    expect(store.getViewState(viewStateKey(secondPane, 'tab_1'))).toBeUndefined()
  })

  it('setRatio 写回 clamp 后的比例', () => {
    const store = createWorkspaceStore()
    store.split('pane_1', 'horizontal')
    const rootBefore = store.getSnapshot().layout.root
    if (rootBefore.kind !== 'split') throw new Error('expected split root')

    store.setRatio(rootBefore.splitId, 0.999)

    const rootAfter = store.getSnapshot().layout.root
    expect(rootAfter.kind === 'split' && rootAfter.ratio).toBe(0.9)
  })

  it('未知 pane 的 focus 是 no-op', () => {
    const store = createWorkspaceStore()
    const listener = vi.fn()
    store.subscribe(listener)

    store.focusPane('pane_missing')

    expect(listener).not.toHaveBeenCalled()
    expect(store.getSnapshot().focusedPaneId).toBe('pane_1')
  })
})

describe('恢复', () => {
  it('快照往返后 store 可以继续使用同一套身份', async () => {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab(NOTE)
    store.split('pane_1', 'horizontal')
    store.openTab(DOC, { paneId: 'pane_2' })

    const port = createMemorySnapshotPort()
    const saved = await saveWorkspaceSnapshot(port, store.getSnapshot(), { expectedRevision: 0 })
    expect(saved.status).toBe('saved')
    const loaded = await loadWorkspaceSnapshot(port)
    if (loaded.status !== 'loaded') throw new Error(loaded.status)

    const restored = createWorkspaceStore()
    restored.restoreState(loaded.state)

    expect(restored.getSnapshot().layout).toEqual(store.getSnapshot().layout)
    expect(restored.getSnapshot().workspaceId).toBe('ws_1')
  })

  it('reset 回到单个空分区', () => {
    const store = createWorkspaceStore()
    store.openTab(NOTE)
    store.split('pane_1', 'horizontal')

    store.reset()

    const state = store.getSnapshot()
    expect(state.layout.panes.pane_1.tabs).toEqual([])
    expect(Object.keys(state.layout.panes)).toEqual(['pane_1'])
    expect(state.focusedPaneId).toBe('pane_1')
  })
})
