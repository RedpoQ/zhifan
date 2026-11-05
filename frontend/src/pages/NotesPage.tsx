import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { createNote, listNotes, type NoteRecord } from '@/lib/clients/notes'
import { WORKSPACE_PATH } from '@/lib/routes'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * 笔记导航页：只负责列出与打开笔记。
 *
 * 编辑、组织与搜索归 W4（`components/notes/**`、`lib/notes/**`）；这里不复制
 * 编辑器规则，只把已有 client 的读取结果列出来，并把笔记作为 `note` 内容引用
 * 打开到中央工作区。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

/** 已经打开的同类内容只切焦点，不重复开标签。 */
function openContent(content: ContentRef) {
  const state = workspaceStore.getSnapshot()
  for (const pane of Object.values(state.layout.panes)) {
    const existing = pane.tabs.find((tab) => {
      if (tab.content.kind !== content.kind) return false
      return 'id' in tab.content && 'id' in content && tab.content.id === content.id
    })
    if (existing) {
      workspaceStore.focusTab(pane.paneId, existing.tabId)
      return
    }
  }
  workspaceStore.openTab(content)
}

export function NotesPage() {
  const navigate = useNavigate()
  const state = useWorkspaceState(workspaceStore)
  const [notes, setNotes] = useState<Loaded<NoteRecord[]>>({ status: 'loading' })
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)

  // 首屏状态就是 loading；重试时由 {@link reload} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false
    listNotes({ limit: 50 })
      .then((result) => {
        if (!cancelled) setNotes({ status: 'ready', data: result.items })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setNotes({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [reloadToken])

  function reload() {
    setNotes({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }

  async function createNewNote() {
    if (creating) return
    setCreating(true)
    setCreateError(null)
    try {
      const result = await createNote({ title: '未命名笔记' })
      openContent({ kind: 'note', id: result.note.id, revision: result.note.revision })
      navigate(WORKSPACE_PATH)
    } catch (reason) {
      setCreateError(describeError(reason))
    } finally {
      setCreating(false)
    }
  }

  function openNote(note: NoteRecord) {
    openContent({ kind: 'note', id: note.id, revision: note.revision })
    navigate(WORKSPACE_PATH)
  }

  const openNoteIds = new Set(
    Object.values(state.layout.panes).flatMap((pane) =>
      pane.tabs.filter((tab) => tab.content.kind === 'note').map((tab) => ('id' in tab.content ? tab.content.id : '')),
    ),
  )

  return (
    <div className="space-y-5" data-testid="notes-page">
      <section className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-[var(--primary-dark)]">笔记</p>
          <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">笔记</h1>
          <p className="mt-2 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
            笔记的正文保存在本机数据库里。打开后会进入中央工作区，切换导航不会丢掉草稿。
          </p>
        </div>
        <Button onClick={() => void createNewNote()} disabled={creating}>
          {creating ? '正在新建…' : '新建笔记'}
        </Button>
      </section>

      {createError ? (
        <p role="alert" className="rounded-xl border border-[var(--border)] bg-white px-4 py-3 text-sm text-[var(--secondary)]">
          新建笔记失败：{createError}
        </p>
      ) : null}

      <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        {notes.status === 'loading' ? <p role="status" className="text-sm text-[var(--secondary)]">正在读取笔记…</p> : null}

        {notes.status === 'error' ? (
          <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]">
            <p className="font-medium text-[var(--error-text)]">读取笔记失败：{notes.message}</p>
            <p>这不代表没有笔记；接口恢复后重试即可。</p>
            <Button variant="secondary" onClick={reload}>重试</Button>
          </div>
        ) : null}

        {notes.status === 'ready' && notes.data.length === 0 ? (
          <div className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-empty">
            <p>还没有笔记。新建一篇后可以在这里打开、继续编辑。</p>
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => void createNewNote()} disabled={creating}>新建笔记</Button>
              <Button asChild variant="ghost"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
            </div>
          </div>
        ) : null}

        {notes.status === 'ready' && notes.data.length > 0 ? (
          <ul className="divide-y divide-[var(--border)]" data-testid="notes-list">
            {notes.data.map((note) => (
              <li key={note.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-[var(--ink)]">{note.title || '未命名笔记'}</p>
                  <p className="text-xs text-[var(--secondary)]">
                    {note.folderId ? '文件夹内' : '未整理'} · 修订 {note.revision}
                    {openNoteIds.has(note.id) ? ' · 已在工作区打开' : ''}
                  </p>
                </div>
                <Button variant="ghost" onClick={() => openNote(note)}>打开</Button>
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  )
}
