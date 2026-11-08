import { describe, expect, it } from 'vitest'

import {
  buildViewTarget,
  createContextEnvelope,
  createContextEnvelopeForView,
  defaultResourceName,
  describeMention,
  expectedRevisionOf,
  listViewSelections,
  resolveContextResponse,
  validateContextTarget,
  type ViewTarget,
} from './context-envelope'
import type { ContentRef } from './content-ref'
import { createWorkspaceStore } from './workspace-store'

const NOTE: ContentRef = { kind: 'note', id: 'note_1', revision: 3 }

function noteWorkspace() {
  const store = createWorkspaceStore({ workspaceId: 'ws_1' })
  store.openTab(NOTE)
  return store
}

function targetFor(paneId: string, tabId: string, resource: ContentRef = NOTE): ViewTarget {
  const expectedRevision = expectedRevisionOf(resource)
  return {
    paneId,
    tabId,
    resource: { ...resource } as ContentRef,
    ...(expectedRevision !== undefined ? { expectedRevision } : {}),
  }
}

describe('发送时冻结', () => {
  it('信封与目标被深度冻结', () => {
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: targetFor('pane_1', 'tab_1'),
      relatedRefs: [NOTE],
    })

    expect(Object.isFrozen(envelope)).toBe(true)
    expect(Object.isFrozen(envelope.target)).toBe(true)
    expect(Object.isFrozen(envelope.target?.resource)).toBe(true)
    expect(Object.isFrozen(envelope.relatedRefs)).toBe(true)
  })

  it('调用方之后修改自己的目标对象，不影响已冻结的信封', () => {
    const target = targetFor('pane_1', 'tab_1')
    const envelope = createContextEnvelope({ workspaceId: 'ws_1', conversationId: 'conv_1', target })

    const resource = target.resource as { id: string }
    resource.id = 'note_2'

    expect(envelope.target?.resource).toEqual({ kind: 'note', id: 'note_1', revision: 3 })
  })

  it('选区随信封冻结，两个视图的选区互不共享', () => {
    const first = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      selection: { text: '第一段', anchor: 'p1:c0', resourceRevision: 2 },
    })
    const second = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      selection: { text: '第二段', anchor: 'p3:c2', resourceRevision: 2 },
    })

    expect(Object.isFrozen(first.selection)).toBe(true)
    expect(first.selection).toEqual({ text: '第一段', anchor: 'p1:c0', resourceRevision: 2 })
    expect(second.selection).toEqual({ text: '第二段', anchor: 'p3:c2', resourceRevision: 2 })
  })

  it('没有目标时信封不带 target', () => {
    const envelope = createContextEnvelope({ workspaceId: 'ws_1', conversationId: 'conv_1' })
    expect(envelope.target).toBeUndefined()
    expect(validateContextTarget(envelope, noteWorkspace().getSnapshot().layout)).toEqual({
      status: 'no-target',
    })
  })
})

describe('返回时校验目标', () => {
  it('tab 与资源仍然存在 → ok', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: targetFor('pane_1', 'tab_1'),
    })

    expect(validateContextTarget(envelope, store.getSnapshot().layout)).toEqual({
      status: 'ok',
      target: envelope.target,
    })
  })

  it('原 tab 已关闭 → STALE_CONTEXT / tab-closed，且回带原目标', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: targetFor('pane_1', 'tab_1'),
    })

    store.closeTab('tab_1')
    const result = validateContextTarget(envelope, store.getSnapshot().layout)

    expect(result.status).toBe('stale')
    if (result.status !== 'stale') throw new Error('expected stale')
    expect(result.code).toBe('STALE_CONTEXT')
    expect(result.reason).toBe('tab-closed')
    expect(result.target).toBe(envelope.target)
  })

  it('原 pane 已关闭 → pane-closed', () => {
    const store = noteWorkspace()
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab({ kind: 'note', id: 'note_2' }, { paneId: secondPane })

    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: targetFor(secondPane, 'tab_2', { kind: 'note', id: 'note_2' }),
    })

    store.closePane(secondPane)
    const result = validateContextTarget(envelope, store.getSnapshot().layout)

    expect(result.status).toBe('stale')
    if (result.status !== 'stale') throw new Error('expected stale')
    expect(result.reason).toBe('pane-closed')
  })

  it('同一 tab 换成别的资源 → resource-changed（不写入新焦点）', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: targetFor('pane_1', 'tab_1'),
    })

    store.closeTab('tab_1')
    store.openTab({ kind: 'lesson', id: 'lesson_1' }, { tabId: 'tab_1' })

    const before = JSON.stringify(envelope)
    const result = validateContextTarget(envelope, store.getSnapshot().layout)

    expect(result.status).toBe('stale')
    if (result.status !== 'stale') throw new Error('expected stale')
    expect(result.reason).toBe('resource-changed')
    expect(JSON.stringify(envelope)).toBe(before)
  })
})

describe('expectedRevision', () => {
  it('只有整数版本的资源产生 expectedRevision', () => {
    expect(expectedRevisionOf(NOTE)).toBe(3)
    expect(expectedRevisionOf({ kind: 'document', id: 'doc_1', contentRevisionId: 'rev_a' })).toBeUndefined()
  })

  it('adapter 报告更新的 note revision 不让上下文失效（同一份正文）', () => {
    const store = noteWorkspace()
    // tab 里记录的 revision 是 3；adapter 在加载/保存后报告 5。
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: {
        paneId: 'pane_1',
        tabId: 'tab_1',
        resource: { kind: 'note', id: 'note_1', revision: 5 },
        expectedRevision: 5,
      },
    })

    expect(validateContextTarget(envelope, store.getSnapshot().layout)).toEqual({
      status: 'ok',
      target: envelope.target,
    })
    expect(resolveContextResponse(envelope, store.getSnapshot().layout)).toMatchObject({
      status: 'apply',
      relocated: false,
    })
  })

  it('版本已变化 → revision-changed', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelope({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      target: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE, expectedRevision: 2 },
    })

    const result = validateContextTarget(envelope, store.getSnapshot().layout)
    expect(result.status).toBe('stale')
    if (result.status !== 'stale') throw new Error('expected stale')
    expect(result.reason).toBe('revision-changed')
  })
})

describe('@分区选择', () => {
  function mixedWorkspace() {
    const store = createWorkspaceStore({ workspaceId: 'ws_1' })
    store.openTab({ kind: 'note', id: 'note_1', revision: 4 })
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    store.openTab({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' }, { paneId: secondPane })
    store.openTab({ kind: 'unresolved', reason: 'unknown-kind', rawKind: 'plan', raw: '{}' }, { paneId: secondPane })
    store.focusPane('pane_1')
    return store
  }

  it('每个视图同时给出人类可读名与稳定 ID', () => {
    const store = mixedWorkspace()
    const selections = listViewSelections(store.getSnapshot().layout, {
      focusedPaneId: store.getSnapshot().focusedPaneId,
    })

    expect(selections.map((selection) => selection.viewKey)).toEqual([
      'pane_1::tab_1',
      'pane_2::tab_2',
    ])
    expect(selections[0].label).toBe('笔记 · note_1')
    expect(selections[0].mention).toBe('@笔记 · note_1')
    expect(selections[0].isFocused).toBe(true)
    expect(selections[1].label).toBe('阅读 · unit_1')
    expect(selections[1].isFocused).toBe(false)
    expect(describeMention(selections[1])).toEqual({
      text: '@阅读 · unit_1',
      id: 'pane_2::tab_2',
    })
  })

  it('不可恢复的占位不是可引用目标', () => {
    const store = mixedWorkspace()
    const selections = listViewSelections(store.getSnapshot().layout)
    expect(selections.every((selection) => typeof selection.resource.kind === 'string')).toBe(true)
    expect(selections).toHaveLength(2)
  })

  it('允许用真实标题替换默认名，但 ID 不变', () => {
    const store = mixedWorkspace()
    const selections = listViewSelections(store.getSnapshot().layout, {
      nameOf: () => '第二章 二分查找',
    })
    expect(selections[0].mention).toBe('@笔记 · 第二章 二分查找')
    expect(selections[0].viewKey).toBe('pane_1::tab_1')
  })

  it('默认名 reading 用单元 ID', () => {
    expect(defaultResourceName({ kind: 'reading', documentId: 'doc_1', unitId: 'unit_9' })).toBe('unit_9')
  })
})

describe('发送时的目标', () => {
  it('adapter 的上下文优先，但 pane/tab 始终来自视图本身', () => {
    const viaAdapter = buildViewTarget(
      { paneId: 'pane_1', tabId: 'tab_1', resource: { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1' } },
      {
        readContext: () => ({
          paneId: 'pane_9',
          tabId: 'tab_9',
          resource: { kind: 'reading', documentId: 'doc_1', unitId: 'unit_1', contentRevisionId: 'rev_a' },
        }),
      },
    )

    expect(viaAdapter.paneId).toBe('pane_1')
    expect(viaAdapter.tabId).toBe('tab_1')
    expect(viaAdapter.resource).toEqual({
      kind: 'reading',
      documentId: 'doc_1',
      unitId: 'unit_1',
      contentRevisionId: 'rev_a',
    })
  })

  it('没有 adapter 时回退到标签内容，并带上整数版本', () => {
    const target = buildViewTarget(
      { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      null,
    )
    expect(target.expectedRevision).toBe(3)
  })

  it('构造出的信封在离开调用方之前就已冻结', () => {
    const envelope = createContextEnvelopeForView({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      view: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      adapter: null,
    })

    expect(Object.isFrozen(envelope)).toBe(true)
    expect(Object.isFrozen(envelope.target)).toBe(true)
    expect(envelope.target?.resource).toEqual(NOTE)
  })
})

describe('响应返回时的处置', () => {
  it('目标仍成立 → apply', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelopeForView({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      view: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      adapter: null,
    })

    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)
    expect(resolution.status).toBe('apply')
    if (resolution.status !== 'apply') throw new Error('expected apply')
    expect(resolution.relocated).toBe(false)
  })

  it('标签只是被移到别的分区 → 仍 apply（同一个 tabId）', () => {
    const store = noteWorkspace()
    const secondPane = store.split('pane_1', 'horizontal')
    if (!secondPane) throw new Error('split failed')
    const envelope = createContextEnvelopeForView({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      view: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      adapter: null,
    })

    store.moveTab('tab_1', secondPane)
    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)

    expect(resolution.status).toBe('apply')
    if (resolution.status !== 'apply') throw new Error('expected apply')
    expect(resolution.relocated).toBe(true)
    expect(resolution.target.paneId).toBe(secondPane)
  })

  it('标签已关闭 → reopen，只回带可打开的资源', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelopeForView({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      view: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      adapter: null,
    })

    store.closeTab('tab_1')
    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)

    expect(resolution.status).toBe('reopen')
    if (resolution.status !== 'reopen') throw new Error('expected reopen')
    expect(resolution.code).toBe('STALE_CONTEXT')
    expect(resolution.reason).toBe('tab-closed')
    expect(resolution.openable).toEqual(NOTE)
  })

  it('目标被换成别的资源 → reopen，不指向新资源', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelopeForView({
      workspaceId: 'ws_1',
      conversationId: 'conv_1',
      view: { paneId: 'pane_1', tabId: 'tab_1', resource: NOTE },
      adapter: null,
    })

    store.closeTab('tab_1')
    store.openTab({ kind: 'lesson', id: 'lesson_1' }, { tabId: 'tab_2' })
    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)

    expect(resolution.status).toBe('reopen')
    if (resolution.status !== 'reopen') throw new Error('expected reopen')
    expect(resolution.reason).toBe('tab-closed')
    expect(resolution.openable).toEqual(NOTE)
  })

  it('没有目标 → no-target', () => {
    const store = noteWorkspace()
    const envelope = createContextEnvelope({ workspaceId: 'ws_1', conversationId: 'conv_1' })
    expect(resolveContextResponse(envelope, store.getSnapshot().layout)).toEqual({ status: 'no-target' })
  })
})
