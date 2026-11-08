/**
 * 笔记编辑器的端口，以及笔记视图（W3 `ViewAdapter`）的实现。
 *
 * ## 为什么这里同时放两件事
 *
 * 宿主（`components/workspace-host`）只通过 `registry.register(kind, {renderer,
 * createAdapter})` 拿到一个纯对象；`lib/workspace/**` 不能 import 组件，所以
 * ViewAdapter 实现必须留在 `lib` 里。它依赖的全部是端口：编辑器、共享草稿
 * （`ResourceDraftStore`），不渲染任何 UI。
 *
 * ## 谁拥有什么
 *
 * - **宿主**：创建 adapter、在 `load()` 前 `restoreState()`、卸载时先
 *   `serializeState()` 再 `release()`（见 `workspace-host/PaneView.tsx`）；
 * - **渲染器**（`components/notes/NoteView.tsx`）：取正文、编辑、保存。它通过
 *   `attachEditor()` / `detachEditor()` 把编辑器实例交给 adapter，并在加载/保存后
 *   `reportRevision()` 登记服务端 revision；
 * - **adapter**：持有引用、当前 revision、编辑器与可恢复视图状态。
 *   `readContext()` / `serializeState()` / `isDirty()` 全部由这些字段回答，
 *   不依赖任何模块级登记表，因此同一资源开两个 pane 不会互相踩状态。
 *
 * 之前用「按 view key 的模块级 map」做桥接；W3 把 adapter 直接传给渲染器之后，
 * 桥接变成 adapter 自己的字段，少一层隐式全局，也修掉了「子组件 cleanup 早于宿主
 * cleanup 时丢选区」的顺序依赖。
 *
 * ## 临时适配器
 *
 * `createTextareaEditorAdapter` 是**临时适配器**：CodeMirror 6 在
 * `docs/architecture/DESKTOP_V1_CONTRACTS.md` §5 里仍标记为「待 W0 依赖 ADR，
 * 未安装」。本轮不安装依赖，也不假装已经换成正式编辑器。切换时只需要再实现一个
 * `EditorAdapter`，`NoteView` 与 ViewAdapter 不用改。
 *
 * 临时适配器的最小能力：取值/赋值、选区（UTF-16 偏移，与 textarea 一致）、
 * 滚动位置、聚焦、中文 IME 组字状态与变更订阅。撤销/重做交给浏览器原生能力，
 * 换成 CodeMirror 后由它自己的 history 接管。
 */
import type { ContentRef, NoteContentRef } from '@/lib/workspace/content-ref'
import {
  createResourceDraftStore,
  type ResourceDraftStore,
} from '@/lib/workspace/resource-draft-store'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'

/** 编辑器选区，单位是 UTF-16 code unit（textarea 的 `selectionStart`）。 */
export type EditorSelection = { start: number; end: number }

/** 一个笔记视图可恢复的编辑器状态（进入工作区快照，必须可 JSON 序列化）。 */
export type NoteViewState = {
  selectionStart: number
  selectionEnd: number
  scrollTop: number
}

/**
 * 编辑器端口。实现者必须容忍「内容在组字期间被外部更新」这类情况，因此
 * `isComposing()` 与 `onChange` 是接口的一部分，而不是 textarea 的实现细节。
 */
export type EditorAdapter = {
  /** 诊断用标识；不代表 React 组件。 */
  readonly key: string
  getValue(): string
  setValue(text: string): void
  getSelection(): EditorSelection
  setSelection(selection: EditorSelection): void
  getScrollTop(): number
  scrollTo(top: number): void
  focus(): void
  /** 中文/日文 IME 组字中：此时不要用外部值覆盖用户正在输入的文本。 */
  isComposing(): boolean
  onChange(listener: (text: string) => void): () => void
  destroy(): void
}

export const TEMPORARY_TEXTAREA_EDITOR_KEY = 'temporary-textarea'
export const TEMPORARY_EDITOR_NOTICE =
  '临时适配器：CodeMirror 6 未获依赖授权（DESKTOP_V1_CONTRACTS §5），当前使用原生 textarea。'

function clampIndex(element: HTMLTextAreaElement, value: number): number {
  const length = element.value.length
  if (!Number.isFinite(value)) return length
  return Math.min(Math.max(Math.trunc(value), 0), length)
}

/**
 * 临时 textarea 适配器。受控地由调用方 `setValue`，但**不**接管 React 的
 * `value` prop：文本所有权在编辑器本身，草稿存储只是镜像，这样才能保证
 * 组字过程中的光标不被重渲染打断。
 */
export function createTextareaEditorAdapter(element: HTMLTextAreaElement): EditorAdapter {
  const listeners = new Set<(text: string) => void>()
  let composing = false
  let destroyed = false

  const emit = () => {
    if (destroyed) return
    const value = element.value
    for (const listener of [...listeners]) listener(value)
  }
  const onInput = () => emit()
  const onCompositionStart = () => {
    composing = true
  }
  const onCompositionEnd = () => {
    composing = false
    emit()
  }

  element.addEventListener('input', onInput)
  element.addEventListener('compositionstart', onCompositionStart)
  element.addEventListener('compositionend', onCompositionEnd)

  const readSelection = (): EditorSelection => {
    const start = clampIndex(element, element.selectionStart ?? 0)
    const end = clampIndex(element, element.selectionEnd ?? start)
    return { start: Math.min(start, end), end: Math.max(start, end) }
  }

  const writeSelection = (selection: EditorSelection) => {
    const start = clampIndex(element, selection.start)
    const end = clampIndex(element, selection.end)
    try {
      element.setSelectionRange(Math.min(start, end), Math.max(start, end))
    } catch {
      // 未挂载/隐藏的 textarea 在个别浏览器里会抛错；选区丢失不应中断编辑。
    }
  }

  return {
    key: TEMPORARY_TEXTAREA_EDITOR_KEY,

    getValue() {
      return element.value
    },

    setValue(text) {
      if (element.value === text) return
      const { start, end } = readSelection()
      element.value = text
      // 外部更新后把光标夹回新文本范围内，避免越界选区。
      writeSelection({ start, end })
    },

    getSelection: readSelection,

    setSelection: writeSelection,

    getScrollTop() {
      return typeof element.scrollTop === 'number' ? element.scrollTop : 0
    },

    scrollTo(top) {
      if (Number.isFinite(top)) element.scrollTop = Math.max(0, Math.trunc(top))
    },

    focus() {
      element.focus()
    },

    isComposing() {
      return composing
    },

    onChange(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },

    destroy() {
      destroyed = true
      listeners.clear()
      element.removeEventListener('input', onInput)
      element.removeEventListener('compositionstart', onCompositionStart)
      element.removeEventListener('compositionend', onCompositionEnd)
    },
  }
}

/** 从编辑器读出可恢复的视图状态（选区 + 滚动）。 */
export function editorViewState(editor: EditorAdapter): NoteViewState {
  const { start, end } = editor.getSelection()
  return { selectionStart: start, selectionEnd: end, scrollTop: editor.getScrollTop() }
}

/** 严格解码视图状态：坏数据（旧版本、手工编辑）降级为 `null`，不让整页失败。 */
export function decodeNoteViewState(value: unknown): NoteViewState | null {
  if (typeof value !== 'object' || value === null) return null
  const record = value as Record<string, unknown>
  const start = record.selectionStart
  const end = record.selectionEnd
  const top = record.scrollTop
  if (!isIndex(start) || !isIndex(end) || !isIndex(top)) return null
  if (end < start) return null
  return { selectionStart: start, selectionEnd: end, scrollTop: top }
}

function isIndex(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

/** 笔记正文的共享草稿：按资源身份（不含 revision），两个 pane 打开同一笔记共用。 */
export const noteDraftStore: ResourceDraftStore = createResourceDraftStore()

/**
 * 笔记视图 adapter（`ViewAdapter` 的笔记扩展）。
 *
 * 多出来的四个成员是渲染器与 adapter 之间唯一允许的额外约定；宿主持有的仍然是
 * 标准 `ViewAdapter`，`PaneView` 不需要知道笔记的任何细节。
 */
export type NoteViewAdapter = ViewAdapter & {
  readonly noteView: 'note'
  /** 渲染器把挂载好的编辑器交给 adapter（`serializeState` 的来源）。 */
  attachEditor(editor: EditorAdapter): void
  /** 卸载或切换内容时调用：先把最新选区/滚动存下来，再解除引用。 */
  detachEditor(): void
  /** 渲染器登记「服务端当前 revision」——`readContext().expectedRevision` 的唯一来源。 */
  reportRevision(revision: unknown): void
  /** 宿主的 `restoreState()` 暂存值，供渲染器首次挂载时应用。 */
  restoredViewState(): NoteViewState | null
}

export function isNoteViewAdapter(
  adapter: ViewAdapter | null | undefined,
): adapter is NoteViewAdapter {
  if (!adapter) return false
  return (adapter as { noteView?: unknown }).noteView === 'note'
}

/**
 * 笔记的 `ViewAdapter` 实现。
 *
 * `load()` 只认引用、登记版本，不取正文：加载失败必须由渲染器呈现为可重试的错误
 * 状态并保留草稿，而不是让宿主把整个 tab 换成「加载失败」。
 */
export function createNoteViewAdapter(
  init: ViewAdapterInit,
  drafts: ResourceDraftStore = noteDraftStore,
): NoteViewAdapter {
  let ref: NoteContentRef | null = null
  let editor: EditorAdapter | null = null
  let revision: number | null = null
  let cachedState: NoteViewState | null = null
  let released = false

  function rememberEditorState(): void {
    if (editor) cachedState = editorViewState(editor)
  }

  return {
    rendererKey: 'note:textarea',
    noteView: 'note',

    async load(next: ContentRef) {
      if (next.kind !== 'note') {
        throw new Error('NoteView 只能打开 note 类型的内容。')
      }
      ref = next
      if (typeof next.revision === 'number') revision = next.revision
    },

    readContext() {
      if (!ref || released) return null
      const expected = revision ?? ref.revision
      const resource: ContentRef =
        expected === undefined
          ? { kind: 'note', id: ref.id }
          : { kind: 'note', id: ref.id, revision: expected }
      return expected === undefined
        ? { paneId: init.paneId, tabId: init.tabId, resource }
        : { paneId: init.paneId, tabId: init.tabId, resource, expectedRevision: expected }
    },

    serializeState() {
      // 编辑器还在就读它；已卸载则回放 detach 时存下的值，宿主 cleanup 顺序不影响结果。
      return editor ? editorViewState(editor) : cachedState
    },

    restoreState(state: unknown) {
      cachedState = decodeNoteViewState(state)
    },

    isDirty() {
      return ref === null ? false : drafts.isDirty(ref)
    },

    release() {
      if (released) return
      rememberEditorState()
      released = true
      editor = null
    },

    attachEditor(next) {
      if (released) return
      editor = next
    },

    detachEditor() {
      rememberEditorState()
      editor = null
    },

    reportRevision(next) {
      if (typeof next !== 'number' || !Number.isInteger(next) || next < 1) return
      revision = next
    },

    restoredViewState() {
      return cachedState
    },
  }
}
