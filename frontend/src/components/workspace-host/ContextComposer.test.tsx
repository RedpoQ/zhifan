import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ContextComposer } from './ContextComposer'
import { ContextTargetPicker } from './ContextTargetPicker'
import { contentKindLabel } from '@/lib/workspace/content-ref'
import { listViewSelections, type ContextEnvelope } from '@/lib/workspace/context-envelope'
import { createWorkspaceStore } from '@/lib/workspace/workspace-store'
import { createAdapterIndex, type ViewAdapter } from '@/lib/workspace/view-adapter'

const NOTE = { kind: 'note' as const, id: 'note_1', revision: 2 }

function createDispatch(result: Promise<unknown> = Promise.resolve({ ok: true })) {
  return vi.fn<(envelope: ContextEnvelope) => Promise<unknown>>(() => result)
}

function fakeAdapter(readContext: ViewAdapter['readContext']): ViewAdapter {
  return {
    rendererKey: 'fake',
    async load() {
      return undefined
    },
    readContext,
    serializeState() {
      return null
    },
    restoreState() {
      return undefined
    },
    isDirty() {
      return false
    },
    release() {
      return undefined
    },
  }
}

function noteWorkspace() {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab(NOTE)
  return store
}

/**
 * 状态断言读 `data-state`（`ComposerStatus.kind` 的映射），不读状态句；
 * 保留的只有错误原文与“已在新标签打开”这类结果句（常量唯一来源）。
 */
const STATUS = {
  applied: 'applied',
  appliedRelocated: 'applied-relocated',
  stale: 'stale',
}
const COPY = {
  openedInNewTab: '已在新标签打开',
  backendError: '后端不可用',
}
/** 提及标签由 `contentKindLabel` + 资源 id 拼出（数据），测试同样拼。 */
const MENTION = `@${contentKindLabel('note')} · note_1`

describe('@分区选择器', () => {
  it('同时显示人类可读名与稳定 ID', () => {
    const store = noteWorkspace()
    const selections = listViewSelections(store.getSnapshot().layout, {
      focusedPaneId: store.getSnapshot().focusedPaneId,
    })

    render(
      <ContextTargetPicker
        selections={selections}
        selectedViewKey={selections[0].viewKey}
        onSelect={() => undefined}
      />,
    )

    const option = screen.getByRole('option')
    expect(option).toHaveTextContent(MENTION)
    expect(option).toHaveAttribute('data-view-key', 'pane_1::tab_1')
    expect(option).toHaveTextContent('pane_1::tab_1')
    expect(option).toHaveAttribute('aria-selected', 'true')
  })

  it('点击选项回调稳定 ID', () => {
    const store = noteWorkspace()
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab({ kind: 'document', id: 'doc_1' }, { paneId: secondPane })
    const selections = listViewSelections(store.getSnapshot().layout)
    const onSelect = vi.fn()

    render(
      <ContextTargetPicker selections={selections} selectedViewKey={selections[0].viewKey} onSelect={onSelect} />,
    )

    fireEvent.click(screen.getByTestId(`context-option-${secondPane}::tab_2`))
    expect(onSelect).toHaveBeenCalledWith(`${secondPane}::tab_2`)
  })

  it('没有可引用分区时给出空状态', () => {
    render(<ContextTargetPicker selections={[]} selectedViewKey={null} onSelect={() => undefined} />)
    expect(screen.getByTestId('context-empty')).toBeInTheDocument()
  })
})

describe('发送与冻结', () => {
  it('发送的是已冻结的信封，目标来自当前分区', async () => {
    const store = noteWorkspace()
    const dispatch = createDispatch()

    render(
      <ContextComposer
        store={store}
        adapterIndex={createAdapterIndex()}
        workspaceId="ws_1"
        conversationId="conv_1"
        dispatch={dispatch}
      />,
    )

    expect(screen.getByTestId('context-mention')).toHaveTextContent(MENTION)

    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(1))

    const envelope = dispatch.mock.calls[0][0]
    expect(Object.isFrozen(envelope)).toBe(true)
    expect(Object.isFrozen(envelope.target)).toBe(true)
    expect(envelope.target).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: NOTE,
      expectedRevision: 2,
    })

    await waitFor(() =>
      expect(screen.getByTestId('context-status')).toHaveAttribute('data-state', STATUS.applied),
    )
    // 有效目标不创建新标签、不移动任何东西。
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toHaveLength(1)
  })

  it('adapter 报告的真实 revision 进入目标，pane/tab 仍来自视图', async () => {
    const store = noteWorkspace()
    const adapterIndex = createAdapterIndex()
    adapterIndex.set(
      'pane_1::tab_1',
      fakeAdapter(() => ({
        paneId: 'pane_9',
        tabId: 'tab_9',
        resource: { kind: 'note', id: 'note_1', revision: 5 },
      })),
    )
    const dispatch = createDispatch()

    render(
      <ContextComposer
        store={store}
        adapterIndex={adapterIndex}
        workspaceId="ws_1"
        conversationId="conv_1"
        dispatch={dispatch}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(1))

    const target = dispatch.mock.calls[0][0].target
    expect(target?.paneId).toBe('pane_1')
    expect(target?.tabId).toBe('tab_1')
    expect(target?.resource).toEqual({ kind: 'note', id: 'note_1', revision: 5 })
  })

  it('发送失败时只显示错误，不写任何分区', async () => {
    const store = noteWorkspace()
    const dispatch = createDispatch(Promise.reject(new Error('后端不可用')))

    render(
      <ContextComposer
        store={store}
        adapterIndex={createAdapterIndex()}
        workspaceId="ws_1"
        conversationId="conv_1"
        dispatch={dispatch}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() =>
      expect(screen.getByTestId('context-status')).toHaveTextContent(COPY.backendError),
    )
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toHaveLength(1)
  })
})

describe('响应返回时目标失效', () => {
  function pendingDispatch() {
    let resolve!: (value: unknown) => void
    const promise = new Promise<unknown>((done) => {
      resolve = done
    })
    return { dispatch: createDispatch(promise), resolve: (value: unknown) => resolve(value) }
  }

  it('原标签已关闭时不写新焦点，只提供可打开的结果', async () => {
    const store = noteWorkspace()
    const { dispatch, resolve } = pendingDispatch()

    render(
      <ContextComposer
        store={store}
        adapterIndex={createAdapterIndex()}
        workspaceId="ws_1"
        conversationId="conv_1"
        dispatch={dispatch}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(dispatch).toHaveBeenCalled())

    act(() => {
      store.closeTab('tab_1')
    })
    act(() => {
      resolve({ ok: true })
    })

    await waitFor(() =>
      expect(screen.getByTestId('context-status')).toHaveAttribute('data-state', STATUS.stale),
    )
    // 没有自动打开任何东西。
    expect(store.getSnapshot().layout.panes.pane_1.tabs).toEqual([])
    expect(screen.getByTestId('context-openable')).toHaveTextContent(MENTION.replace('@', ''))

    fireEvent.click(screen.getByTestId('context-open-result'))

    const tabs = store.getSnapshot().layout.panes.pane_1.tabs
    expect(tabs).toHaveLength(1)
    expect(tabs[0].content).toEqual(NOTE)
    expect(screen.getByTestId('context-open-result')).toHaveTextContent(COPY.openedInNewTab)
  })

  it('标签被移到别的分区时仍写回同一个标签', async () => {
    const store = noteWorkspace()
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    const { dispatch, resolve } = pendingDispatch()

    render(
      <ContextComposer
        store={store}
        adapterIndex={createAdapterIndex()}
        workspaceId="ws_1"
        conversationId="conv_1"
        dispatch={dispatch}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    await waitFor(() => expect(dispatch).toHaveBeenCalled())

    act(() => {
      store.moveTab('tab_1', secondPane)
    })
    act(() => {
      resolve({ ok: true })
    })

    await waitFor(() =>
      expect(screen.getByTestId('context-status')).toHaveAttribute(
        'data-state',
        STATUS.appliedRelocated,
      ),
    )
    expect(store.getSnapshot().layout.panes[secondPane].tabs.map((tab) => tab.tabId)).toEqual(['tab_1'])
  })
})
