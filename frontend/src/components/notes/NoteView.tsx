/**
 * 笔记视图（W4-02）：Markdown 正文的读取、编辑、保存与冲突恢复。
 *
 * 与宿主的分工（W3 `TabRendererProps` / `ViewAdapter`）：
 * - 宿主经由 `createAdapter` 创建 {@link NoteViewAdapter}，把它作为 `adapter` prop
 *   传给本组件；本组件**不做第二套 adapter**，也**不**把 `adapter` 当可选项忽略：
 *   编辑器实例通过 `attachEditor()` 交给它，加载/保存后 `reportRevision()` 登记
 *   服务端 revision，`ContextEnvelope.target.expectedRevision` 由此而来；
 * - 宿主的 `restoreState()` 在 `load()` 前执行，本组件首次挂载编辑器时从
 *   `restoredViewState()` 取回选区/滚动；
 * - adapter 不是笔记 adapter（未注册 `createAdapter` 或传了别的实现）时，编辑仍可用，
 *   但本视图不再向外提供 revision 与视图状态，`data-adapter` 标记为 `missing`，
 *   便于诊断接线错误——不假装已经接好。
 *
 * 其它边界：
 * - 数据只经 `lib/clients/notes.ts`（再经 `getTransport()`），组件不直接 `fetch`；
 * - 正文草稿归 W3 的 `ResourceDraftStore`（按资源身份共享，两个 pane 打开同一笔记
 *   共用一份草稿），每个 pane 的选区/滚动归自己的编辑器实例；
 * - 保存必须带 `expectedRevision`。冲突时**保留本地草稿**、显示服务端 revision，
 *   由用户决定「读取最新版本」或「放弃草稿」；绝不静默覆盖、绝不自动重试写入；
 * - 删除、重命名、目录/标签/链接不在此切片（C 波次）。标题在本视图只读显示。
 *
 * 加载/保存/冲突状态都显式呈现（计划 §10）：加载失败与「没有笔记」不是同一种空。
 * 读取沿用 `lib/use-document.ts` 的形状：请求键 + 快照，`loading` 由渲染期派生，
 * 而不是在 effect 里先 setState 再请求。
 */

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'

import type { TabRendererProps } from '@/components/workspace-host/registry'
import {
  NotesApiError,
  createIdempotencyKey,
  getNote,
  updateNote,
  type NoteRecord,
} from '@/lib/clients/notes'
import {
  createTextareaEditorAdapter,
  isNoteViewAdapter,
  noteDraftStore,
  TEMPORARY_EDITOR_NOTICE,
  type EditorAdapter,
  type NoteViewAdapter,
} from '@/lib/notes/editor-adapter'
import type { NoteContentRef } from '@/lib/workspace/content-ref'

type LoadError = { message: string; code: string | undefined }

/** 一次读取的结果；`key` 让它只能被对应那次请求渲染。 */
type LoadSnapshot = { key: string; note: NoteRecord | null; error: LoadError | null }

type LoadView =
  | { status: 'loading' }
  | { status: 'ready'; note: NoteRecord }
  | { status: 'error'; message: string; code: string | undefined }

type SaveState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved'; revision: number }
  | { status: 'failed'; message: string }
  | { status: 'conflict'; message: string; currentRevision: number | null }

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return '请求失败，请稍后重试。'
}

function codeOf(error: unknown): string | undefined {
  return error instanceof NotesApiError ? error.code : undefined
}

function viewOf(snapshot: LoadSnapshot | null, key: string): LoadView {
  if (!snapshot || snapshot.key !== key) return { status: 'loading' }
  if (snapshot.note) return { status: 'ready', note: snapshot.note }
  return {
    status: 'error',
    message: snapshot.error?.message ?? '笔记加载失败。',
    code: snapshot.error?.code,
  }
}

export function NoteView({ content, active = true, adapter, reportTitle }: TabRendererProps) {
  if (content.kind !== 'note') {
    // 注册表按 kind 分发，走到这里说明接线错了：显式说明，不假装是空笔记。
    return (
      <p role="status" className="px-4 py-6 text-sm text-[var(--secondary)]">
        这里只能显示笔记内容。
      </p>
    )
  }
  return (
    <NoteEditorSurface content={content} active={active} adapter={adapter} reportTitle={reportTitle} />
  )
}

type NoteEditorSurfaceProps = {
  content: NoteContentRef
  active: boolean
  /** 宿主提供的 ViewAdapter；只有笔记 adapter 才能接管编辑器与 revision。 */
  adapter: TabRendererProps['adapter']
  /** 标题就绪后报告给标签条（`TabStrip` 显示标题而不是 kind 名）。 */
  reportTitle?: TabRendererProps['reportTitle']
}

function NoteEditorSurface({ content, active, adapter, reportTitle }: NoteEditorSurfaceProps) {
  const noteAdapter: NoteViewAdapter | null = isNoteViewAdapter(adapter) ? adapter : null
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const editorRef = useRef<EditorAdapter | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [snapshot, setSnapshot] = useState<LoadSnapshot | null>(null)
  const [save, setSave] = useState<SaveState>({ status: 'idle' })

  const requestKey = `${content.id}|${reloadToken}`
  const view = useMemo(() => viewOf(snapshot, requestKey), [snapshot, requestKey])

  // 标题是标签条唯一该显示的名字：加载成功就登记；加载失败不假装有标题
  // （标签条保留「标题尚未加载的笔记」这个真实状态）。
  useEffect(() => {
    if (view.status === 'ready') reportTitle?.(view.note.title)
  }, [reportTitle, view])

  // 共享草稿：同一笔记在另一个 pane 输入时这里也会更新（A06）。
  const draft = useSyncExternalStore(
    useCallback((listener: () => void) => noteDraftStore.subscribe(content, listener), [content]),
    useCallback(() => noteDraftStore.get(content), [content]),
  )

  // 读取：一个请求键一次请求，迟到的结果不会顶掉新请求。
  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const note = await getNote(content.id)
        if (cancelled) return
        setSnapshot({ key: requestKey, note, error: null })
        noteAdapter?.reportRevision(note.revision)
      } catch (error) {
        if (cancelled) return
        setSnapshot({
          key: requestKey,
          note: null,
          error: { message: messageOf(error), code: codeOf(error) },
        })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [content.id, noteAdapter, requestKey])

  // 编辑器实例按视图挂载：选区/滚动是 view state，正文是资源状态。
  const ready = view.status === 'ready'
  useEffect(() => {
    if (!ready) return
    const element = textareaRef.current
    if (!element) return
    const editor = createTextareaEditorAdapter(element)
    editorRef.current = editor
    noteAdapter?.attachEditor(editor)

    // 宿主已在 load() 前 restoreState()；这里只负责把值应用到真实编辑器。
    const restored = noteAdapter?.restoredViewState() ?? null
    if (restored) {
      editor.setSelection({ start: restored.selectionStart, end: restored.selectionEnd })
      editor.scrollTo(restored.scrollTop)
    }

    const unsubscribe = editor.onChange((text) => {
      noteDraftStore.set(content, text)
    })
    return () => {
      unsubscribe()
      // 先 detach（缓存最新选区/滚动）再销毁：宿主的 serializeState() 可能在
      // 本组件 cleanup 之后才调用。
      noteAdapter?.detachEditor()
      editor.destroy()
      editorRef.current = null
    }
  }, [ready, content, noteAdapter])

  // 外部更新（另一个 pane 输入、放弃草稿、重新读取）时同步文本；组字中不打断输入。
  const draftText = draft?.text
  const loadedBody = view.status === 'ready' ? view.note.bodyMarkdown : ''
  useEffect(() => {
    const editor = editorRef.current
    if (!editor) return
    const next = draftText ?? loadedBody
    if (editor.getValue() !== next && !editor.isComposing()) editor.setValue(next)
  }, [draftText, loadedBody])

  const dirty = draft?.dirty ?? false
  const currentText = draft?.text ?? loadedBody

  const saveDraft = useCallback(async () => {
    if (view.status !== 'ready') return
    const note = view.note
    const editor = editorRef.current
    const bodyMarkdown = editor ? editor.getValue() : currentText
    setSave({ status: 'saving' })
    try {
      const result = await updateNote(note.id, {
        expectedRevision: note.revision,
        idempotencyKey: createIdempotencyKey(),
        bodyMarkdown,
      })
      setSnapshot({ key: requestKey, note: result.note, error: null })
      noteDraftStore.markSaved(content)
      noteAdapter?.reportRevision(result.note.revision)
      setSave({ status: 'saved', revision: result.note.revision })
    } catch (error) {
      if (error instanceof NotesApiError && error.code === 'REVISION_CONFLICT') {
        const currentRevision =
          typeof error.details?.currentRevision === 'number' ? error.details.currentRevision : null
        setSave({ status: 'conflict', message: error.message, currentRevision })
        return
      }
      setSave({ status: 'failed', message: messageOf(error) })
    }
  }, [content, currentText, noteAdapter, requestKey, view])

  // 「读取最新版本」保留本地草稿：读取后 revision 前进，下次保存才有机会成功。
  const reloadKeepingDraft = useCallback(() => {
    setSave({ status: 'idle' })
    setReloadToken((token) => token + 1)
  }, [])

  const retryLoad = useCallback(() => {
    setReloadToken((token) => token + 1)
  }, [])

  const discardDraft = useCallback(() => {
    noteDraftStore.clear(content)
    setSave({ status: 'idle' })
  }, [content])

  return (
    <section
      data-testid="note-view"
      data-note-id={content.id}
      data-active={active ? 'true' : 'false'}
      data-adapter={noteAdapter ? 'note' : 'missing'}
      aria-busy={view.status === 'loading' || save.status === 'saving'}
      className="flex h-full min-h-0 flex-col bg-[var(--panel-bg)]"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-base font-semibold text-[var(--ink)]" data-testid="note-title">
            {view.status === 'ready' ? view.note.title : '笔记'}
          </p>
          <p className="mt-1 text-xs text-[var(--secondary)]" data-testid="note-meta">
            {view.status === 'ready'
              ? `revision ${view.note.revision} · 保存于 ${view.note.updatedAt}`
              : '正在读取…'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            data-testid="note-save"
            onClick={() => void saveDraft()}
            disabled={!ready || !dirty || save.status === 'saving' || save.status === 'conflict'}
            className="rounded-xl bg-[var(--primary)] px-3 py-1.5 text-xs font-semibold text-[var(--on-primary)] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {save.status === 'saving' ? '保存中…' : '保存'}
          </button>
          <button
            type="button"
            data-testid="note-reload"
            onClick={reloadKeepingDraft}
            disabled={!ready}
            className="rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-semibold text-[var(--secondary)] disabled:opacity-40"
          >
            读取最新版本
          </button>
        </div>
      </header>

      <StatusLine
        load={view}
        save={save}
        dirty={dirty}
        onRetry={retryLoad}
        onDiscard={discardDraft}
      />

      {view.status === 'ready' ? (
        <textarea
          ref={textareaRef}
          data-testid="note-editor"
          aria-label="笔记正文（Markdown）"
          defaultValue={currentText}
          spellCheck={false}
          className="min-h-0 flex-1 resize-none border-0 bg-transparent px-4 py-3 font-mono text-sm leading-6 text-[var(--ink)] outline-none"
        />
      ) : (
        <div className="flex min-h-0 flex-1 items-center justify-center px-4 py-10 text-center">
          <p className="text-sm leading-6 text-[var(--secondary)]">
            {view.status === 'loading' ? '正在读取笔记…' : '笔记尚未显示。'}
          </p>
        </div>
      )}

      <footer className="border-t border-[var(--border)] px-4 py-2 text-xs text-[var(--secondary)]">
        {TEMPORARY_EDITOR_NOTICE}
      </footer>
    </section>
  )
}

type StatusLineProps = {
  load: LoadView
  save: SaveState
  dirty: boolean
  onRetry: () => void
  onDiscard: () => void
}

function StatusLine({ load, save, dirty, onRetry, onDiscard }: StatusLineProps) {
  if (load.status === 'error') {
    return (
      <div
        role="alert"
        data-testid="note-load-error"
        className="flex flex-wrap items-center gap-3 border-b border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-xs text-[var(--secondary)]"
      >
        <span>{load.code === 'RESOURCE_NOT_FOUND' ? '笔记不存在或已删除。' : load.message}</span>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-lg border border-[var(--border)] px-2 py-1 font-semibold"
        >
          重试
        </button>
      </div>
    )
  }

  if (save.status === 'conflict') {
    return (
      <div
        role="alert"
        data-testid="note-conflict"
        className="flex flex-wrap items-center gap-3 border-b border-[var(--warning-border)] bg-[var(--warning-bg)] px-4 py-2 text-xs text-[var(--warning-text)]"
      >
        <span>
          这份笔记已在别处更新
          {save.currentRevision !== null ? `（服务端 revision ${save.currentRevision}）` : ''}
          。本地草稿已保留，不会自动覆盖。
        </span>
        <button
          type="button"
          data-testid="note-discard"
          onClick={onDiscard}
          className="rounded-lg border border-[var(--warning-border)] px-2 py-1 font-semibold"
        >
          放弃本地草稿
        </button>
      </div>
    )
  }

  if (save.status === 'failed') {
    return (
      <div
        role="alert"
        data-testid="note-save-error"
        className="border-b border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-xs text-[var(--secondary)]"
      >
        保存失败：{save.message}。草稿仍在本地，可重试。
      </div>
    )
  }

  const text = (() => {
    if (save.status === 'saving') return '保存中…'
    // 先看草稿：保存过后又改了字，不能还显示“已保存”。
    if (dirty) return '有未保存的修改'
    if (save.status === 'saved') return `已保存为 revision ${save.revision}`
    return ''
  })()

  if (!text) return null
  return (
    <p
      role="status"
      data-testid="note-status"
      data-state={save.status === 'saving' ? 'saving' : dirty ? 'dirty' : 'saved'}
      className="border-b border-[var(--border)] px-4 py-2 text-xs text-[var(--secondary)]"
    >
      {text}
    </p>
  )
}
