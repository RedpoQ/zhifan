import { describe, expect, it } from 'vitest'

import {
  createContextEnvelope,
  expectedRevisionOf,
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
