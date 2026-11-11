/**
 * 笔记组织面板（W4-03）：文件夹、标签、目标关联。
 *
 * 边界：
 * - “未整理”是一个**查询视图**（`folderId = null`），不是隐藏文件夹：下拉里那一项
 *   的值就是空字符串，提交时发送 `folderId: null`，不会凭空创建一个“未整理”文件夹；
 * - 移动/打标签/关联目标都是组织操作：不改正文、不改 revision，因此**不**传
 *   `expectedRevision`。文本框由 `NoteView` 单独负责，两者互不覆盖；
 * - 多目标关联只是关系行的增减：一篇笔记两份关系，正文仍然只有一份（A16）；
 * - 数据只经 `lib/clients/notes.ts`（目标列表经 W5 的 `lib/clients/goals.ts`，仍走同一个
 *   transport）：组件不碰 `fetch`，也不改工作区/路由；
 * - 目标列表默认由本组件自己取；宿主已经有一份列表时可以用 `goals` prop 覆盖，
 *   避免重复请求（也可以用它固定测试数据）。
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
import { listGoals } from '@/lib/clients/goals'

export type NoteOrganizerGoal = { id: string; title: string }

export type NoteOrganizerProps = {
  noteId: string
  /** 可选：宿主已有目标列表时直接传入，省一次请求。 */
  goals?: NoteOrganizerGoal[]
  /** 组织操作成功后回调（宿主可据此刷新列表）。 */
  onChanged?: (note: NoteRecord) => void
}

type LoadState =
  | { status: 'loading' }
  | {
      status: 'ready'
      note: NoteRecord
      folders: NoteFolder[]
      tags: NoteTag[]
      unfiledCount: number
      /** `null` 表示目标列表没取到：目标区隐藏，其余组织能力照常可用。 */
      goals: NoteOrganizerGoal[] | null
    }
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
  // 宿主传入的目标列表在挂载时快照一次：把它放 into effect 依赖会让内联数组每次渲染
  // 都触发新一轮请求。需要换列表时由宿主重新挂载（key）而不是热替换。
  const [goalsOverride] = useState(goals)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const [note, folders, tags] = await Promise.all([
          getNote(noteId),
          listNoteFolders(),
          listNoteTags(),
        ])
        // 目标列表是可选区：它取不到时整个面板不报错，只是不显示目标行
        // （组织笔记不必依赖 W5 的可用性）。
        const goalList =
          goalsOverride ??
          (await listGoals()
            .then((result) =>
              result.goals.map((goal) => ({
                id: goal.id,
                title: goal.name ?? goal.shortName ?? goal.id,
              })),
            )
            .catch(() => null))
        if (cancelled) return
        setLoad({
          status: 'ready',
          note,
          folders: folders.items,
          tags: tags.items,
          unfiledCount: folders.unfiledCount,
          goals: goalList,
        })
      } catch (error) {
        if (cancelled) return
        setLoad({ status: 'error', message: messageOf(error) })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [goalsOverride, noteId, reloadToken])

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

  const { note, folders, tags, unfiledCount, goals: availableGoals } = load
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
          className="rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)]"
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
                    ? 'rounded-full bg-[var(--primary)] px-2 py-0.5 text-xs font-semibold text-[var(--on-primary)]'
                    : 'rounded-full border border-[var(--border)] px-2 py-0.5 text-xs'
                }
              >
                {tag.name}
              </button>
            )
          })
        )}
      </div>

      {availableGoals && availableGoals.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-[var(--ink)]">目标</span>
          {availableGoals.map((goal) => {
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
                    ? 'rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-semibold text-[var(--primary)]'
                    : 'rounded-full border border-[var(--border)] px-2 py-0.5 text-xs'
                }
              >
                {goal.title}
              </button>
            )
          })}
        </div>
      ) : null}

      <p role="status" data-testid="note-organizer-status" data-state={save.status} className="text-xs">
        {save.status === 'saving'
          ? '保存中…'
          : save.status === 'saved'
            ? '组织信息已保存（正文与 revision 未变）'
            : save.status === 'failed'
              ? `保存失败：${save.message}`
              : ''}
      </p>
      <p className="text-xs">
        组织操作不会改动正文与 revision；「未整理」是查询视图，不是文件夹。
      </p>
    </section>
  )
}
