/**
 * 笔记组织面板（W4-03）：文件夹、标签、目标关联。
 *
 * 边界：
 * - “未整理”是一个**查询视图**（`folderId = null`），不是隐藏文件夹：下拉里那一项
 *   的值就是空字符串，提交时发送 `folderId: null`，不会凭空创建一个“未整理”文件夹；
 * - 移动/打标签/关联目标都是组织操作：不改正文、不改 revision，因此**不**传
 *   `expectedRevision`。文本框由 `NoteView` 单独负责，两者互不覆盖；
 * - 多目标关联只是关系行的增减：一篇笔记两份关系，正文仍然只有一份（A16）；
 * - 数据只经 `lib/clients/notes.ts`；组件不碰 `fetch`，也不改工作区/路由。
 * - 目标列表由宿主通过 `goals` prop 提供：W5 的 goals 路由本轮尚未注册，组件不自己
 *   取跨域列表；未提供时不渲染目标区，而不是显示一个必然失败的区域。
 */

import { useCallback, useEffect, useState } from 'react'

import {
  NotesApiError,
  getNote,
  listNoteFolders,
  listNoteTags,
  moveNoteToFolder,
  setNoteGoals,
  setNoteTags,
  type NoteFolder,
  type NoteRecord,
  type NoteTag,
} from '@/lib/clients/notes'

export type NoteOrganizerGoal = { id: string; title: string }

export type NoteOrganizerProps = {
  noteId: string
  /** 可选：宿主提供目标列表后才会渲染目标关联区。 */
  goals?: NoteOrganizerGoal[]
  /** 组织操作成功后回调（宿主可据此刷新列表）。 */
  onChanged?: (note: NoteRecord) => void
}

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; note: NoteRecord; folders: NoteFolder[]; tags: NoteTag[]; unfiledCount: number }
  | { status: 'error'; message: string }

type SaveState = { status: 'idle' } | { status: 'saving' } | { status: 'saved' } | { status: 'failed'; message: string }

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return '请求失败，请稍后重试。'
}

export function NoteOrganizer({ noteId, goals, onChanged }: NoteOrganizerProps) {
  const [load, setLoad] = useState<LoadState>({ status: 'loading' })
  const [save, setSave] = useState<SaveState>({ status: 'idle' })
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const [note, folders, tags] = await Promise.all([
          getNote(noteId),
          listNoteFolders(),
          listNoteTags(),
        ])
        if (cancelled) return
        setLoad({
          status: 'ready',
          note,
          folders: folders.items,
          tags: tags.items,
          unfiledCount: folders.unfiledCount,
        })
      } catch (error) {
        if (cancelled) return
        setLoad({ status: 'error', message: messageOf(error) })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [noteId, reloadToken])

  const applyNote = useCallback(
    (note: NoteRecord) => {
      setLoad((current) => (current.status === 'ready' ? { ...current, note } : current))
      setSave({ status: 'saved' })
      onChanged?.(note)
    },
    [onChanged],
  )

  const run = useCallback(
    async (action: () => Promise<NoteRecord>) => {
      setSave({ status: 'saving' })
      try {
        applyNote(await action())
      } catch (error) {
        const detail =
          error instanceof NotesApiError && error.code ? `（${error.code}）` : ''
        setSave({ status: 'failed', message: `${messageOf(error)}${detail}` })
      }
    },
    [applyNote],
  )

  if (load.status === 'loading') {
    return (
      <p role="status" data-testid="note-organizer-loading" className="px-4 py-3 text-xs text-[var(--secondary)]">
        正在读取笔记的组织信息…
      </p>
    )
  }

  if (load.status === 'error') {
    return (
      <div
        role="alert"
        data-testid="note-organizer-error"
        className="flex flex-wrap items-center gap-3 border-b border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-xs text-[var(--secondary)]"
      >
        <span>{load.message}</span>
        <button
          type="button"
          onClick={() => {
            setLoad({ status: 'loading' })
            setReloadToken((token) => token + 1)
          }}
          className="rounded-lg border border-[var(--border)] px-2 py-1 font-semibold"
        >
          重试
        </button>
      </div>
    )
  }

  const { note, folders, tags, unfiledCount } = load
  const selectedTagIds = new Set((note.tags ?? []).map((tag) => tag.id))
  const selectedGoalIds = new Set(note.goalIds ?? [])

  return (
    <section
      data-testid="note-organizer"
      data-note-id={note.id}
      className="flex flex-col gap-3 border-b border-[var(--border)] px-4 py-3 text-xs text-[var(--secondary)]"
    >
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={`note-folder-${note.id}`} className="font-semibold text-[var(--ink)]">
          文件夹
        </label>
        <select
          id={`note-folder-${note.id}`}
          data-testid="note-folder-select"
          value={note.folderId ?? ''}
          disabled={save.status === 'saving'}
          onChange={(event) => {
            const value = event.target.value
            void run(() => moveNoteToFolder(note.id, value === '' ? null : value))
          }}
          className="rounded-lg border border-[var(--border)] bg-white px-2 py-1 text-xs text-[var(--ink)]"
        >
          <option value="">未整理（{unfiledCount}）</option>
          {folders.map((folder) => (
            <option key={folder.id} value={folder.id}>
              {folder.parentId ? `— ${folder.name}` : folder.name}（{folder.noteCount}）
            </option>
          ))}
        </select>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-[var(--ink)]">标签</span>
        {tags.length === 0 ? (
          <span data-testid="note-tags-empty">还没有标签。</span>
        ) : (
          tags.map((tag) => {
            const active = selectedTagIds.has(tag.id)
            return (
              <button
                key={tag.id}
                type="button"
                aria-pressed={active}
                data-testid={`note-tag-${tag.id}`}
                disabled={save.status === 'saving'}
                onClick={() => {
                  const next = active
                    ? [...selectedTagIds].filter((id) => id !== tag.id)
                    : [...selectedTagIds, tag.id]
                  void run(() => setNoteTags(note.id, next))
                }}
                className={
                  active
                    ? 'rounded-full bg-[var(--primary)] px-2 py-0.5 text-[11px] font-semibold text-white'
                    : 'rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px]'
                }
              >
                {tag.name}
              </button>
            )
          })
        )}
      </div>

      {goals && goals.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-[var(--ink)]">目标</span>
          {goals.map((goal) => {
            const active = selectedGoalIds.has(goal.id)
            return (
              <button
                key={goal.id}
                type="button"
                aria-pressed={active}
                data-testid={`note-goal-${goal.id}`}
                disabled={save.status === 'saving'}
                onClick={() => {
                  const next = active
                    ? [...selectedGoalIds].filter((id) => id !== goal.id)
                    : [...selectedGoalIds, goal.id]
                  void run(() => setNoteGoals(note.id, next))
                }}
                className={
                  active
                    ? 'rounded-full bg-[var(--accent)] px-2 py-0.5 text-[11px] font-semibold text-[var(--primary)]'
                    : 'rounded-full border border-[var(--border)] px-2 py-0.5 text-[11px]'
                }
              >
                {goal.title}
              </button>
            )
          })}
        </div>
      ) : null}

      <p role="status" data-testid="note-organizer-status" data-state={save.status} className="text-[11px]">
        {save.status === 'saving'
          ? '保存中…'
          : save.status === 'saved'
            ? '组织信息已保存（正文与 revision 未变）'
            : save.status === 'failed'
              ? `保存失败：${save.message}`
              : ''}
      </p>
      <p className="text-[11px]">
        组织操作不会改动正文与 revision；「未整理」是查询视图，不是文件夹。
      </p>
    </section>
  )
}
