import { describe, expect, it, vi } from 'vitest'

import { createContextBridge, STALE_CONTEXT_NOTICE } from './context-bridge'
import { createNoteViewAdapter } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'
import type { ContextEnvelope } from '@/lib/workspace/context-envelope'
import { createWorkspaceStore, viewStateKey } from '@/lib/workspace/workspace-store'
import { createAdapterIndex } from '@/lib/workspace/view-adapter'
/** 外部 transport 的错误文本是数据（不是界面文案）。 */
const BACKEND_ERROR = '后端不可用'

const NOTE: ContentRef = { kind: 'note', id: 'note_1', revision: 2 }

function mountedNote() {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab(NOTE)
  const adapterIndex = createAdapterIndex()
  const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
  adapterIndex.set(viewStateKey('pane_1', 'tab_1'), adapter)
  return { store, adapterIndex, adapter }
}

describe('ContextEnvelope 由宿主从 adapter 组成', () => {
  it('目标取自 adapter 的 readContext()，并在发送前冻结', async () => {
    const { store, adapterIndex, adapter } = mountedNote()
    await adapter.load(NOTE)
    adapter.reportRevision(7)

    const seen: ContextEnvelope[] = []
    const dispatch = vi.fn(async (envelope: ContextEnvelope) => {
      seen.push(envelope)
    })
    const bridge = createContextBridge({
      store,
      adapterIndex,
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      dispatch,
    })

    const outcome = await bridge.sendForView({ paneId: 'pane_1', tabId: 'tab_1', resource: NOTE })

    expect(outcome.status).toBe('applied')
    expect(dispatch).toHaveBeenCalledTimes(1)
    const envelope = seen[0]
    expect(Object.isFrozen(envelope)).toBe(true)
    expect(Object.isFrozen(envelope.target)).toBe(true)
    expect(envelope.target).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'note', id: 'note_1', revision: 7 },
      expectedRevision: 7,
    })
  })

  it('标签关闭后返回 STALE_CONTEXT 只读结果，不写任何分区', async () => {
    const { store, adapterIndex, adapter } = mountedNote()
    await adapter.load(NOTE)

    let resolveDispatch: ((value: unknown) => void) | undefined
    const dispatch = vi.fn(
      () =>
        new Promise<unknown>((resolve) => {
          resolveDispatch = resolve
        }),
    )
    const bridge = createContextBridge({
      store,
      adapterIndex,
      conversationId: 'conv_1',
      dispatch,
    })

    const pending = bridge.sendForView({ paneId: 'pane_1', tabId: 'tab_1', resource: NOTE })
    await Promise.resolve()
    store.closeTab('tab_1')
    resolveDispatch?.(undefined)

    const outcome = await pending

    expect(outcome.status).toBe('stale')
    if (outcome.status !== 'stale') throw new Error('expected stale')
    expect(outcome.code).toBe('STALE_CONTEXT')
    expect(outcome.reason).toBe('tab-closed')
    expect(outcome.openable).toEqual(NOTE)
    expect(outcome.notice).toBe(STALE_CONTEXT_NOTICE)
    // 冻结的目标仍是原视图，不会指向新焦点。
    expect(outcome.target).toMatchObject({ paneId: 'pane_1', tabId: 'tab_1' })

    // 没有写入：布局仍是空的，也没有任何 view state。
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toEqual([])
    expect(store.getViewState(viewStateKey('pane_1', 'tab_1'))).toBeUndefined()
  })

  it('adapter 已被换掉（资源变了）时同样只读降级', async () => {
    const { store, adapterIndex, adapter } = mountedNote()
    await adapter.load(NOTE)

    const dispatch = vi.fn(async () => undefined)
    const bridge = createContextBridge({ store, adapterIndex, conversationId: 'conv_1', dispatch })

    const pending = bridge.sendForView({ paneId: 'pane_1', tabId: 'tab_1', resource: NOTE })
    store.closeTab('tab_1')
    store.openTab({ kind: 'lesson', id: 'lesson_1' }, { tabId: 'tab_1' })

    const outcome = await pending

    expect(outcome.status).toBe('stale')
    if (outcome.status !== 'stale') throw new Error('expected stale')
    expect(outcome.reason).toBe('resource-changed')
    expect(outcome.openable).toEqual(NOTE)
  })

  it('发送失败只回报错误，不动布局', async () => {
    const { store, adapterIndex, adapter } = mountedNote()
    await adapter.load(NOTE)

    const bridge = createContextBridge({
      store,
      adapterIndex,
      conversationId: 'conv_1',
      dispatch: async () => {
        throw new Error(BACKEND_ERROR)
      },
    })

    const before = store.getSnapshot().layout
    const outcome = await bridge.sendForView({ paneId: 'pane_1', tabId: 'tab_1', resource: NOTE })

    expect(outcome).toEqual({ status: 'failed', message: BACKEND_ERROR })
    expect(store.getSnapshot().layout).toBe(before)
  })
})
