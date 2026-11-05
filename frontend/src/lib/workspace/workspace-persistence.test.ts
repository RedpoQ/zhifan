import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ContentRef } from './content-ref'
import {
  createMemorySnapshotPort,
  loadWorkspaceSnapshot,
  snapshotFromState,
  type SnapshotPort,
} from './workspace-snapshot'
import { createWorkspacePersistence, type WorkspacePersistenceStatus } from './workspace-persistence'
import { createWorkspaceStore, type WorkspaceStore } from './workspace-store'

const NOTE: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }
const DOC: ContentRef = { kind: 'document', id: 'doc_1' }

function stateWithTab(content: ContentRef = NOTE) {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab(content)
  return store
}

function tabContents(store: WorkspaceStore) {
  return Object.values(store.getSnapshot().layout.panes).flatMap((pane) =>
    pane.tabs.map((tab) => tab.content),
  )
}

/** 记录状态迁移，便于断言 saving → saved 这类顺序。 */
function trackStatuses(persistence: ReturnType<typeof createWorkspacePersistence>) {
  const seen: WorkspacePersistenceStatus['status'][] = []
  persistence.subscribe(() => {
    seen.push(persistence.getStatus().status)
  })
  return seen
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('启动加载', () => {
  it('有快照时恢复布局，并记住服务端 revision', async () => {
    const remote = stateWithTab(DOC)
    const port = createMemorySnapshotPort(snapshotFromState(remote.getSnapshot()), 3)
    const store = createWorkspaceStore()
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 50 })

    const report = await persistence.start()

    expect(report).toEqual({ status: 'loaded', revision: 3, migratedFrom: null })
    expect(store.getSnapshot().layout).toEqual(remote.getSnapshot().layout)
    expect(store.getSnapshot().workspaceId).toBe('ws_1')
    expect(persistence.getStatus()).toEqual({ status: 'idle' })
  })

  it('还没有快照时保持当前布局，不写入', async () => {
    const port = createMemorySnapshotPort()
    const store = stateWithTab()
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 50 })

    const report = await persistence.start()

    expect(report).toEqual({ status: 'absent' })
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toHaveLength(1)
    expect(port.currentRevision()).toBe(0)
  })

  it('服务端要求重置时只重置布局，不自动覆盖快照', async () => {
    const resetPort: SnapshotPort = {
      async load() {
        return { status: 'reset-required', reason: 'schema_version 不认识' }
      },
      async save() {
        throw new Error('不应在重置时写入')
      },
    }
    const store = stateWithTab()
    const persistence = createWorkspacePersistence({ port: resetPort, store, debounceMs: 50 })

    const report = await persistence.start()

    expect(report).toEqual({ status: 'reset-required', reason: 'schema_version 不认识' })
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toEqual([])
    expect(Object.keys(store.getSnapshot().layout.panes)).toEqual(['pane_1'])
    expect(persistence.getStatus()).toEqual({ status: 'idle' })
    await vi.advanceTimersByTimeAsync(200)
  })

  it('本地读不懂的 payload 只重置布局，并保留 revision 供下次覆盖', async () => {
    const port = createMemorySnapshotPort(
      {
        schemaVersion: 1,
        workspaceId: 'ws_1',
        revision: 7,
        layout: { kind: 'mystery' },
        panes: [],
        viewStates: {},
      },
      7,
    )
    const store = stateWithTab()
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 20 })

    const report = await persistence.start()
    expect(report.status).toBe('reset-required')
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toEqual([])

    // 下一次用户改动用 expectedRevision = 7 覆盖坏快照。
    store.openTab(DOC)
    await persistence.flush()

    expect(port.currentRevision()).toBe(8)
    const saved = await loadWorkspaceSnapshot(port)
    expect(saved.status).toBe('loaded')
    if (saved.status !== 'loaded') throw new Error(saved.status)
    expect(saved.revision).toBe(8)
  })

  it('不可用时报告 unavailable，且不动本地布局', async () => {
    const unavailablePort: SnapshotPort = {
      async load() {
        return { status: 'unavailable', message: '连不上本地服务', retryable: true }
      },
      async save() {
        return { status: 'failed', message: '连不上本地服务', retryable: true }
      },
    }
    const store = stateWithTab()
    const persistence = createWorkspacePersistence({
      port: unavailablePort,
      store,
      debounceMs: 50,
    })

    const report = await persistence.start()

    expect(report).toEqual({ status: 'unavailable', message: '连不上本地服务' })
    expect(persistence.getStatus()).toEqual({
      status: 'unavailable',
      message: '连不上本地服务',
    })
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toHaveLength(1)
  })
})

describe('防抖保存', () => {
  it('窗口内的多次变化合并为一次 PUT，写入最新布局', async () => {
    const port = createMemorySnapshotPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 100 })
    await persistence.start()

    store.openTab(NOTE)
    store.openTab(DOC)
    store.split('pane_1', 'horizontal')

    expect(port.currentRevision()).toBe(0)
    await vi.advanceTimersByTimeAsync(100)

    expect(port.currentRevision()).toBe(1)
    const saved = await loadWorkspaceSnapshot(port)
    if (saved.status !== 'loaded') throw new Error(saved.status)
    expect(saved.state.layout).toEqual(store.getSnapshot().layout)
    expect(Object.keys(saved.state.layout.panes)).toEqual(['pane_1', 'pane_2'])
  })

  it('保存状态按 saving → saved 迁移', async () => {
    const port = createMemorySnapshotPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const persistence = createWorkspacePersistence({
      port,
      store,
      debounceMs: 10,
      now: () => '2026-11-05T10:00:00Z',
    })
    await persistence.start()

    const seen = trackStatuses(persistence)
    store.openTab(NOTE)
    await persistence.flush()

    expect(seen).toEqual(['saving', 'saved'])
    expect(persistence.getStatus()).toEqual({
      status: 'saved',
      revision: 1,
      savedAt: '2026-11-05T10:00:00Z',
    })
  })

  it('静默的 view state 写入需要显式 flush 才落盘', async () => {
    const port = createMemorySnapshotPort()
    const store = stateWithTab()
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 50 })
    await persistence.start()

    store.setViewState('pane_1::tab_1', { scrollTop: 320 })
    await vi.advanceTimersByTimeAsync(200)
    expect(port.currentRevision()).toBe(0)

    await persistence.flush()

    const saved = await loadWorkspaceSnapshot(port)
    if (saved.status !== 'loaded') throw new Error(saved.status)
    expect(saved.state.viewStates).toEqual({ 'pane_1::tab_1': { scrollTop: 320 } })
  })

  it('dispose 取消待保存的定时器', async () => {
    const port = createMemorySnapshotPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 100 })
    await persistence.start()

    store.openTab(NOTE)
    persistence.dispose()
    await vi.advanceTimersByTimeAsync(500)

    expect(port.currentRevision()).toBe(0)
  })
})

describe('冲突', () => {
  async function conflictingSetup() {
    const port = createMemorySnapshotPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 20 })
    await persistence.start()

    // 另一个窗口先保存了一版（远端 revision 1）。
    const remote = createWorkspaceStore({ workspaceId: 'ws_1' })
    remote.openTab({ kind: 'note', id: 'note_remote', revision: 1 })
    remote.split('pane_1', 'vertical')
    await port.save(snapshotFromState(remote.getSnapshot()), { expectedRevision: 0 })

    return { port, store, persistence, remote }
  }

  it('冲突时保留本地布局，不自动重试、不覆盖远端', async () => {
    const { port, store, persistence } = await conflictingSetup()

    store.openTab(NOTE)
    await persistence.flush()

    expect(persistence.getStatus()).toMatchObject({ status: 'conflict', remoteRevision: 1 })
    expect(tabContents(store)).toEqual([NOTE])
    expect(port.currentRevision()).toBe(1)
  })

  it('keepLocal 用远端 revision 覆盖保存', async () => {
    const { port, store, persistence } = await conflictingSetup()

    store.openTab(NOTE)
    await persistence.flush()
    await persistence.keepLocal()

    expect(persistence.getStatus()).toMatchObject({ status: 'saved', revision: 2 })
    expect(port.currentRevision()).toBe(2)
    const saved = await loadWorkspaceSnapshot(port)
    if (saved.status !== 'loaded') throw new Error(saved.status)
    expect(tabContents({ getSnapshot: () => saved.state } as unknown as WorkspaceStore)).toEqual([
      NOTE,
    ])
  })

  it('useRemote 采用服务端布局并回到 idle', async () => {
    const { store, persistence } = await conflictingSetup()

    store.openTab(NOTE)
    await persistence.flush()

    const adopted = await persistence.useRemote()

    expect(adopted).not.toBeNull()
    expect(tabContents(store)).toEqual([{ kind: 'note', id: 'note_remote', revision: 1 }])
    expect(Object.keys(store.getSnapshot().layout.panes)).toEqual(['pane_1', 'pane_2'])
    expect(persistence.getStatus()).toEqual({ status: 'idle' })

    // 采用远端之后不应再自动把本地旧布局写回去。
    await vi.advanceTimersByTimeAsync(200)
    expect(persistence.getStatus()).toEqual({ status: 'idle' })
  })
})

describe('失败与重试', () => {
  function flakyPort() {
    let revision = 0
    let attempts = 0
    const port: SnapshotPort = {
      async load() {
        return { status: 'absent' }
      },
      async save(_snapshot, saveOptions) {
        attempts += 1
        if (attempts === 1) {
          return { status: 'failed', message: '网络中断', retryable: true }
        }
        if (saveOptions.expectedRevision !== revision) {
          return { status: 'conflict', currentRevision: revision }
        }
        revision += 1
        return { status: 'saved', revision, savedAt: 'T' + revision }
      },
    }
    return { port, attempts: () => attempts, revision: () => revision }
  }

  it('失败保留待保存状态，retry 成功', async () => {
    const { port, attempts } = flakyPort()
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    const persistence = createWorkspacePersistence({ port, store, debounceMs: 20 })
    await persistence.start()

    store.openTab(NOTE)
    await persistence.flush()

    expect(persistence.getStatus()).toEqual({
      status: 'failed',
      message: '网络中断',
      retryable: true,
    })
    expect(attempts()).toBe(1)

    await persistence.retry()

    expect(attempts()).toBe(2)
    expect(persistence.getStatus()).toMatchObject({ status: 'saved', revision: 1 })
  })
})
