/**
 * 笔记编辑器的端口，以及笔记视图（W3 `ViewAdapter`）的实现。
 *
 * ## 为什么这里同时放两件事
 *
 * 宿主（`components/workspace-host`）只通过 `registry.register(kind, {renderer,
 * createAdapter})` 拿到一个纯对象；`lib/workspace/**` 不能 import 组件，所以
 * ViewAdapter 实现必须留在 `lib` 里。它依赖的全部是端口：编辑器、共享草稿
 * （`ResourceDraftStore`）与视图状态登记表，不渲染任何 UI。正文的加载与保存归
 * `components/notes/NoteView.tsx`（一个视图一个渲染器），不在这里再取一次。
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
import { viewStateKey } from '@/lib/workspace/workspace-store'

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

/**
 * 视图身份键：与 `lib/workspace/workspace-store.ts` 的 `viewStateKey` 同一个约定
 * （同一 `paneId` + `tabId` 就是一个视图）。共用同一个函数而不是再写一份格式化，
 * 避免两个模块对「同一视图」给出不同字符串。
 */
export function noteViewKey(init: ViewAdapterInit): string {
  return viewStateKey(init.paneId, init.tabId)
}

/** 笔记正文的共享草稿：按资源身份（不含 revision），两个 pane 打开同一笔记共用。 */
export const noteDraftStore: ResourceDraftStore = createResourceDraftStore()

const attachedEditors = new Map<string, EditorAdapter>()
const restoredStates = new Map<string, NoteViewState>()
const reportedRevisions = new Map<string, number>()

export function attachNoteEditor(viewKey: string, editor: EditorAdapter): void {
  attachedEditors.set(viewKey, editor)
}

/** 只移除仍然指向同一个编辑器的条目，避免快速切换时误删新视图。 */
export function detachNoteEditor(viewKey: string, editor?: EditorAdapter): void {
  const current = attachedEditors.get(viewKey)
  if (!current) return
  if (editor && current !== editor) return
  attachedEditors.delete(viewKey)
}

export function getAttachedNoteEditor(viewKey: string): EditorAdapter | null {
  return attachedEditors.get(viewKey) ?? null
}

/**
 * 渲染器把「当前已加载/已保存的服务端 revision」登记给 ViewAdapter。
 *
 * 为什么不让 adapter 自己取：一次打开只应有一个加载者（`NoteView`），否则同一
 * 内容会被取两次，且失败态会分叉。adapter 需要的只是版本号。
 */
export function reportNoteRevision(viewKey: string, revision: unknown): void {
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 1) return
  reportedRevisions.set(viewKey, revision)
}

export function reportedNoteRevision(viewKey: string): number | null {
  return reportedRevisions.get(viewKey) ?? null
}

/**
 * 视图状态由 `restoreState` 暂存；编辑器挂载后 `serializeState` 以编辑器为准。
 *
 * 注意：渲染器读初始滚动/选区走 `workspaceStore.getViewState`——宿主的 effect
 * 在子组件之后运行，等 adapter 的 `restoreState` 再驱动渲染会晚一拍。
 */
export function rememberNoteViewState(viewKey: string, state: unknown): void {
  const decoded = decodeNoteViewState(state)
  if (decoded === null) {
    restoredStates.delete(viewKey)
    return
  }
  restoredStates.set(viewKey, decoded)
}

export function recallNoteViewState(viewKey: string): NoteViewState | null {
  return restoredStates.get(viewKey) ?? null
}

/** 测试隔离用：清空视图级登记（草稿是资源级状态，按资源清理）。 */
export function resetNoteViewBridge(): void {
  attachedEditors.clear()
  restoredStates.clear()
  reportedRevisions.clear()
}

/**
 * 笔记的 `ViewAdapter`（DESKTOP_V1_CONTRACTS §1.6）。
 *
 * `load()` 只认引用、登记版本，不取正文：加载失败必须由渲染器呈现为可重试的错误
 * 状态并保留草稿，而不是让宿主把整个 tab 换成「加载失败」。
 */
export function createNoteViewAdapter(
  init: ViewAdapterInit,
  drafts: ResourceDraftStore = noteDraftStore,
): ViewAdapter {
  const viewKey = noteViewKey(init)
  let ref: NoteContentRef | null = null
  let released = false

  return {
    rendererKey: 'note:textarea',

    async load(next: ContentRef) {
      if (next.kind !== 'note') {
        throw new Error('NoteView 只能打开 note 类型的内容。')
      }
      ref = next
      if (typeof next.revision === 'number') reportNoteRevision(viewKey, next.revision)
    },

    readContext() {
      if (!ref || released) return null
      const revision = reportedNoteRevision(viewKey) ?? ref.revision
      const resource: ContentRef =
        revision === undefined
          ? { kind: 'note', id: ref.id }
          : { kind: 'note', id: ref.id, revision }
      return revision === undefined
        ? { paneId: init.paneId, tabId: init.tabId, resource }
        : { paneId: init.paneId, tabId: init.tabId, resource, expectedRevision: revision }
    },

    serializeState() {
      if (released) return recallNoteViewState(viewKey)
      const editor = getAttachedNoteEditor(viewKey)
      return editor ? editorViewState(editor) : recallNoteViewState(viewKey)
    },

    restoreState(state: unknown) {
      rememberNoteViewState(viewKey, state)
    },

    isDirty() {
      return ref === null ? false : drafts.isDirty(ref)
    },

    release() {
      released = true
      detachNoteEditor(viewKey)
    },
  }
}
