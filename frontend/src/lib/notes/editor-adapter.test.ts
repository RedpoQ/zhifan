/**
 * 编辑器端口、视图状态编解码与笔记 ViewAdapter 的行为。
 *
 * 这些测试不 mock 工作区：它们用真实的 `ResourceDraftStore` 与真实的 DOM
 * textarea，验证的是「端点行为」而不是转发调用。
 */
import { beforeEach, describe, expect, it } from 'vitest'

import { createResourceDraftStore } from '@/lib/workspace/resource-draft-store'
import type { ContentRef } from '@/lib/workspace/content-ref'
import {
  attachNoteEditor,
  createNoteViewAdapter,
  createTextareaEditorAdapter,
  decodeNoteViewState,
  detachNoteEditor,
  getAttachedNoteEditor,
  noteDraftStore,
  noteViewKey,
  reportNoteRevision,
  resetNoteViewBridge,
} from './editor-adapter'

const NOTE: ContentRef = { kind: 'note', id: 'note-1', revision: 3 }
const INIT = { paneId: 'pane_1', tabId: 'tab_1' }

function mountTextarea(initial = '第一段\n第二段'): HTMLTextAreaElement {
  const element = document.createElement('textarea')
  element.value = initial
  document.body.appendChild(element)
  return element
}

beforeEach(() => {
  resetNoteViewBridge()
  document.body.innerHTML = ''
  noteDraftStore.clear(NOTE)
})

describe('临时 textarea 编辑器适配器', () => {
  it('读写文本、选区与滚动位置', () => {
    const element = mountTextarea('hello 世界')
    const editor = createTextareaEditorAdapter(element)

    expect(editor.key).toBe('temporary-textarea')
    expect(editor.getValue()).toBe('hello 世界')

    editor.setValue('换掉的正文')
    expect(editor.getValue()).toBe('换掉的正文')

    editor.setSelection({ start: 2, end: 4 })
    expect(editor.getSelection()).toEqual({ start: 2, end: 4 })
    // 越界选区被夹回文本范围，而不是留下非法值。
    editor.setSelection({ start: 99, end: 1 })
    expect(editor.getSelection()).toEqual({ start: 1, end: editor.getValue().length })

    editor.scrollTo(42)
    expect(editor.getScrollTop()).toBe(42)

    editor.destroy()
  })

  it('变更通知只在输入时触发，销毁后不再触发', () => {
    const element = mountTextarea('')
    const editor = createTextareaEditorAdapter(element)
    const seen: string[] = []
    const unsubscribe = editor.onChange((text) => seen.push(text))

    element.value = '手动输入'
    element.dispatchEvent(new Event('input'))
    expect(seen).toEqual(['手动输入'])

    unsubscribe()
    element.value = '取消订阅后'
    element.dispatchEvent(new Event('input'))
    expect(seen).toEqual(['手动输入'])

    const other: string[] = []
    editor.onChange((text) => other.push(text))
    editor.destroy()
    element.value = '销毁后'
    element.dispatchEvent(new Event('input'))
    expect(other).toEqual([])
  })

  it('组字期间标记 isComposing，组字结束后把最终文本交给订阅者', () => {
    const element = mountTextarea('')
    const editor = createTextareaEditorAdapter(element)
    const seen: string[] = []
    editor.onChange((text) => seen.push(text))

    element.dispatchEvent(new Event('compositionstart'))
    expect(editor.isComposing()).toBe(true)
    element.value = 'zhong'
    element.dispatchEvent(new Event('input'))
    element.value = '中文'
    element.dispatchEvent(new Event('compositionend'))

    expect(editor.isComposing()).toBe(false)
    expect(seen.at(-1)).toBe('中文')
    editor.destroy()
  })
})

describe('视图状态编解码', () => {
  it('接受合法状态并拒绝其它形状', () => {
    expect(decodeNoteViewState({ selectionStart: 1, selectionEnd: 3, scrollTop: 0 })).toEqual({
      selectionStart: 1,
      selectionEnd: 3,
      scrollTop: 0,
    })
    expect(decodeNoteViewState(null)).toBeNull()
    expect(decodeNoteViewState(undefined)).toBeNull()
    expect(decodeNoteViewState('nope')).toBeNull()
    expect(decodeNoteViewState({})).toBeNull()
    expect(decodeNoteViewState({ selectionStart: -1, selectionEnd: 2, scrollTop: 0 })).toBeNull()
    expect(decodeNoteViewState({ selectionStart: 1, selectionEnd: 2.5, scrollTop: 0 })).toBeNull()
    expect(decodeNoteViewState({ selectionStart: 4, selectionEnd: 2, scrollTop: 0 })).toBeNull()
    // 未知旧版本多余字段不影响已知字段。
    expect(decodeNoteViewState({ selectionStart: 0, selectionEnd: 0, scrollTop: 0, zoom: 2 })).toEqual({
      selectionStart: 0,
      selectionEnd: 0,
      scrollTop: 0,
    })
  })
})

describe('笔记 ViewAdapter', () => {
  it('只接管 note 引用，并把 revision 交给上下文', async () => {
    const adapter = createNoteViewAdapter(INIT)

    await expect(adapter.load({ kind: 'document', id: 'doc-1' })).rejects.toThrow('note')
    expect(adapter.readContext()).toBeNull()

    await adapter.load(NOTE)
    expect(adapter.readContext()).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'note', id: 'note-1', revision: 3 },
      expectedRevision: 3,
    })
  })

  it('渲染器登记的当前 revision 优先于打开时的引用版本', async () => {
    const adapter = createNoteViewAdapter(INIT)
    await adapter.load(NOTE)
    reportNoteRevision(noteViewKey(INIT), 5)

    expect(adapter.readContext()).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'note', id: 'note-1', revision: 5 },
      expectedRevision: 5,
    })
  })

  it('没有版本号时不编造 expectedRevision', async () => {
    const adapter = createNoteViewAdapter(INIT)
    await adapter.load({ kind: 'note', id: 'note-1' })

    expect(adapter.readContext()).toEqual({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'note', id: 'note-1' },
    })
  })

  it('isDirty 跟随共享草稿，按资源身份而不是按视图', async () => {
    const drafts = createResourceDraftStore()
    const first = createNoteViewAdapter(INIT, drafts)
    const second = createNoteViewAdapter({ paneId: 'pane_2', tabId: 'tab_2' }, drafts)
    await first.load(NOTE)
    await second.load(NOTE)

    expect(first.isDirty()).toBe(false)
    drafts.set(NOTE, '未保存的正文')
    expect(first.isDirty()).toBe(true)
    // 两个 view 共用同一份草稿（按资源身份，不按 pane）。
    expect(second.isDirty()).toBe(true)

    drafts.markSaved(NOTE)
    expect(first.isDirty()).toBe(false)
  })

  it('视图状态以挂载的编辑器为准，未挂载时回落到 restoreState 的值', async () => {
    const adapter = createNoteViewAdapter(INIT)
    await adapter.load(NOTE)
    expect(adapter.serializeState()).toBeNull()

    adapter.restoreState({ selectionStart: 1, selectionEnd: 2, scrollTop: 7 })
    expect(adapter.serializeState()).toEqual({ selectionStart: 1, selectionEnd: 2, scrollTop: 7 })

    adapter.restoreState('坏数据')
    expect(adapter.serializeState()).toBeNull()

    adapter.restoreState({ selectionStart: 0, selectionEnd: 0, scrollTop: 0 })
    const element = mountTextarea('正文')
    const editor = createTextareaEditorAdapter(element)
    attachNoteEditor(noteViewKey(INIT), editor)
    editor.setSelection({ start: 1, end: 2 })
    editor.scrollTo(33)

    expect(adapter.serializeState()).toEqual({ selectionStart: 1, selectionEnd: 2, scrollTop: 33 })
    adapter.release()
    expect(getAttachedNoteEditor(noteViewKey(INIT))).toBeNull()
  })

  it('release 之后不再提供上下文，也不再拿新的编辑器', async () => {
    const adapter = createNoteViewAdapter(INIT)
    await adapter.load(NOTE)
    const element = mountTextarea('正文')
    attachNoteEditor(noteViewKey(INIT), createTextareaEditorAdapter(element))

    adapter.release()

    expect(adapter.readContext()).toBeNull()
    expect(getAttachedNoteEditor(noteViewKey(INIT))).toBeNull()
    // 草稿属于资源，不因一个视图释放而消失（A06）。
    noteDraftStore.set(NOTE, '仍有草稿')
    expect(adapter.isDirty()).toBe(true)
  })

  it('detach 只移除同一实例，避免快速切换误删新视图', () => {
    const first = createTextareaEditorAdapter(mountTextarea('a'))
    const second = createTextareaEditorAdapter(mountTextarea('b'))
    attachNoteEditor('pane_1::tab_1', first)
    attachNoteEditor('pane_1::tab_1', second)

    detachNoteEditor('pane_1::tab_1', first)
    expect(getAttachedNoteEditor('pane_1::tab_1')).toBe(second)

    detachNoteEditor('pane_1::tab_1', second)
    expect(getAttachedNoteEditor('pane_1::tab_1')).toBeNull()
  })

  it('release 不会因为迟到的 load 把上下文复活', async () => {
    const adapter = createNoteViewAdapter(INIT)
    adapter.release()
    await adapter.load(NOTE)
    expect(adapter.readContext()).toBeNull()
  })

  it('测试隔离：resetNoteViewBridge 清空登记但不动资源级草稿', async () => {
    const adapter = createNoteViewAdapter(INIT)
    await adapter.load(NOTE)
    noteDraftStore.set(NOTE, '草稿')
    reportNoteRevision(noteViewKey(INIT), 9)
    const element = mountTextarea('x')
    attachNoteEditor(noteViewKey(INIT), createTextareaEditorAdapter(element))

    resetNoteViewBridge()

    expect(getAttachedNoteEditor(noteViewKey(INIT))).toBeNull()
    expect(adapter.isDirty()).toBe(true)
  })
})
