import { useEffect, useMemo, useRef, useState } from 'react'
import { Plus } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { ExternalLearningForm } from '@/components/goals/ExternalLearningForm'
import { NoteSearch } from '@/components/notes/NoteSearch'
import { reportTabTitle } from '@/components/workspace-host/tab-titles'
import { Button } from '@/components/ui/button'
import { Disclosure } from '@/components/ui/collapse'
import { Icon } from '@/components/ui/icon'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_GROUP } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import { listGoals, type GoalSummary } from '@/lib/clients/goals'
import {
  createIdempotencyKey,
  createNote,
  deleteNote,
  listNotes,
  NotesApiError,
  type NoteRecord,
  type NoteSearchHit,
} from '@/lib/clients/notes'
import { studyThreadPath, WORKSPACE_PATH } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

/** 一次读取的结果：`total` 是后端的总数，`items` 只是本次加载的页。 */
type NoteList = { items: NoteRecord[]; total: number }

type NotesTab = 'all' | 'recent'
type NotesSourceFilter = 'all' | 'standalone' | 'thread'

function noteSnippet(bodyMarkdown: string): string {
  const lines = bodyMarkdown.split(/\r?\n/)
  for (const raw of lines) {
    const trimmed = raw.trim()
    if (!trimmed) continue
    if (trimmed.startsWith('出处：')) continue
    if (/^#{1,6}\s+/.test(trimmed)) continue
    const cleaned = trimmed.replace(/^(?:[-*+]|\d+[.)])\s+/, '').trim()
    if (!cleaned) continue
    return cleaned.length > 72 ? `${cleaned.slice(0, 72)}…` : cleaned
  }
  return ''
}

/** 行内删除的两步确认状态：同一时刻只有一行在确认/删除/失败重试。 */
type DeleteState =
  | { status: 'confirming'; noteId: string }
  | { status: 'deleting'; noteId: string }
  | { status: 'failed'; noteId: string; message: string }

/** 渲染后要把焦点放回哪里：确认按钮 / 该行的删除按钮 / 列表本身。 */
type FocusRequest =
  | { target: 'confirm' }
  | { target: 'row'; noteId: string }
  | { target: 'list' }

/** 列表分页大小：不新增后端参数，沿用原页面的 50 条。 */
const LIST_LIMIT = 50

function describeError(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : '读取失败，请稍后重试'
}

function goalLabel(goal: GoalSummary): string {
  return goal.name ?? goal.shortName ?? goal.id
}

/** `updatedAt` 倒序；解析失败或时间相同则按 id 升序，保证顺序稳定。 */
function compareByUpdatedAtDesc(a: NoteRecord, b: NoteRecord): number {
  const delta = Date.parse(b.updatedAt) - Date.parse(a.updatedAt)
  if (Number.isFinite(delta) && delta !== 0) return delta
  if (a.id === b.id) return 0
  return a.id < b.id ? -1 : 1
}

export function NotesPage() {
  const navigate = useNavigate()
  const state = useWorkspaceState(workspaceStore)
  const [notes, setNotes] = useState<Loaded<NoteList>>({ status: 'loading' })
  const [goals, setGoals] = useState<Loaded<GoalSummary[]>>({ status: 'loading' })
  const [tab, setTab] = useState<NotesTab>('all')
  const [sourceFilter, setSourceFilter] = useState<NotesSourceFilter>('all')
  const [goalId, setGoalId] = useState('')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [linkedTitle, setLinkedTitle] = useState('')
  const [linkedRecordId, setLinkedRecordId] = useState('')
  const [creatingLinked, setCreatingLinked] = useState(false)
  const [linkedError, setLinkedError] = useState<string | null>(null)
  const linkedKeyRef = useRef<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [goalsReloadToken, setGoalsReloadToken] = useState(0)
  const [deleteState, setDeleteState] = useState<DeleteState | null>(null)
  const listRef = useRef<HTMLUListElement | null>(null)
  const confirmButtonRef = useRef<HTMLButtonElement | null>(null)
  const rowDeleteRefs = useRef(new Map<string, HTMLButtonElement>())
  // 焦点恢复请求必须是 state，不能是 ref（#430）。
  //
  // 用 ref 时它由一个「每次渲染都跑」的 effect 读取并清空：在「处理器写入请求」和
  // 「挂载焦点目标的这次提交」之间只要有任意一次无关提交，那次提交的 effect 就会读到
  // 请求、发现目标 ref 还是 null、然后把请求清掉 —— 请求被静默丢弃，焦点停在 body。
  //
  // 放在 state 里，请求与触发它的状态变更（deleteState / notes）进同一次提交；
  // 上一次提交的 effect 闭包只看到旧的 `null`，因此既不会误消费，也不会误抢焦点。
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null)

  useEffect(() => {
    let cancelled = false
    listNotes({ limit: LIST_LIMIT })
      .then((result) => {
        if (!cancelled) {
          for (const item of result.items) {
            reportTabTitle({ kind: 'note', id: item.id, revision: item.revision }, item.title || '未命名笔记')
          }
          setNotes({ status: 'ready', data: { items: result.items, total: result.total } })
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled) setNotes({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [reloadToken])

  useEffect(() => {
    let cancelled = false
    listGoals()
      .then((result) => {
        if (!cancelled) setGoals({ status: 'ready', data: result.goals })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setGoals({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [goalsReloadToken])

  function reload() {
    setNotes({ status: 'loading' })
    setReloadToken((token) => token + 1)
  }

  function reloadGoals() {
    setGoals({ status: 'loading' })
    setGoalsReloadToken((token) => token + 1)
  }

  useEffect(() => {
    if (!focusRequest) return
    if (focusRequest.target === 'list') listRef.current?.focus()
    else if (focusRequest.target === 'confirm') confirmButtonRef.current?.focus()
    else rowDeleteRefs.current.get(focusRequest.noteId)?.focus()
    // 不需要清空状态：每次请求都是一个新对象，deps 按身份比较，所以同一次请求
    // 只会被应用一次。
  }, [focusRequest])

  function startDelete(noteId: string) {
    setDeleteState({ status: 'confirming', noteId })
    setFocusRequest({ target: 'confirm' })
  }

  function cancelDelete(noteId: string) {
    setDeleteState(null)
    setFocusRequest({ target: 'row', noteId })
  }

  async function removeNote(note: NoteRecord) {
    if (deleteState?.status === 'deleting') return
    setDeleteState({ status: 'deleting', noteId: note.id })
    try {
      await deleteNote(note.id, { expectedRevision: note.revision })
      setDeleteState(null)
      setNotes((current) =>
        current.status === 'ready'
          ? {
              status: 'ready',
              data: {
                items: current.data.items.filter((item) => item.id !== note.id),
                total: Math.max(0, current.data.total - 1),
              },
            }
          : current,
      )
      setReloadToken((token) => token + 1)
      setFocusRequest({ target: 'list' })
    } catch (reason) {
      const code = reason instanceof NotesApiError && reason.code ? `（${reason.code}）` : ''
      setDeleteState({ status: 'failed', noteId: note.id, message: `${describeError(reason)}${code}` })
    }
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

  async function createLinkedNote() {
    const trimmedRecordId = linkedRecordId.trim()
    if (!trimmedRecordId || creatingLinked) return
    setCreatingLinked(true)
    setLinkedError(null)
    if (!linkedKeyRef.current) {
      linkedKeyRef.current = createIdempotencyKey()
    }
    try {
      const title = linkedTitle.trim() || '外部学习笔记'
      const result = await createNote({
        title,
        bodyMarkdown: '',
        externalRecordId: trimmedRecordId,
        idempotencyKey: linkedKeyRef.current,
      })
      linkedKeyRef.current = null
      setLinkedTitle('')
      setLinkedRecordId('')
      openContent({ kind: 'note', id: result.note.id, revision: result.note.revision })
      navigate(WORKSPACE_PATH)
    } catch (reason) {
      setLinkedError(describeError(reason))
    } finally {
      setCreatingLinked(false)
    }
  }

  function openNote(note: NoteRecord) {
    openContent({ kind: 'note', id: note.id, revision: note.revision })
    navigate(WORKSPACE_PATH)
  }

  function openHit(hit: NoteSearchHit) {
    openContent({ kind: 'note', id: hit.id, revision: hit.revision })
    navigate(WORKSPACE_PATH)
  }

  const goalName = goals.status === 'ready' ? goals.data.find((goal) => goal.id === goalId) : undefined
  const goalFilterLabel = goalName ? goalLabel(goalName) : goalId

  const visibleNotes = useMemo(() => {
    if (notes.status !== 'ready') return []
    const byGoal = goalId
      ? notes.data.items.filter((note) => (note.goalIds ?? []).includes(goalId))
      : notes.data.items
    const filtered = byGoal.filter((note) => {
      if (sourceFilter === 'thread') return Boolean(note.studyThread)
      if (sourceFilter === 'standalone') return !note.studyThread
      return true
    })
    if (tab === 'all') return filtered
    return [...filtered].sort(compareByUpdatedAtDesc)
  }, [notes, goalId, sourceFilter, tab])

  const threadNoteCount =
    notes.status === 'ready'
      ? notes.data.items.filter((note) => Boolean(note.studyThread)).length
      : 0
  const standaloneNoteCount =
    notes.status === 'ready' ? notes.data.items.length - threadNoteCount : 0

  const openNoteEntries = useMemo(() => {
    const titleById = new Map<string, string>()
    if (notes.status === 'ready') {
      for (const item of notes.data.items) {
        titleById.set(item.id, item.title || '未命名笔记')
      }
    }
    const seen = new Set<string>()
    const entries: { id: string; title: string }[] = []
    for (const pane of Object.values(state.layout.panes)) {
      for (const tabItem of pane.tabs) {
        if (tabItem.content.kind !== 'note' || !('id' in tabItem.content)) continue
        const id = tabItem.content.id
        if (seen.has(id)) continue
        seen.add(id)
        entries.push({ id, title: titleById.get(id) ?? '标题尚未加载的笔记' })
      }
    }
    return entries
  }, [notes, state.layout.panes])

  const openNoteIds = new Set(openNoteEntries.map((entry) => entry.id))
  const visibleNoteIds = new Set(visibleNotes.map((note) => note.id))
  // 列表里已经标出「已在工作区打开」的笔记不在下方重复展示，只补列未出现在当前列表里的打开标签。
  const extraOpenNoteEntries = openNoteEntries.filter((entry) => !visibleNoteIds.has(entry.id))

  const loadedCount = notes.status === 'ready' ? notes.data.items.length : 0
  const totalCount = notes.status === 'ready' ? notes.data.total : 0
  const partiallyLoaded = totalCount > loadedCount
  const hasGoalFilter = goals.status === 'ready' && goals.data.length > 0

  return (
    <div className="mx-auto w-full max-w-4xl space-y-6" data-testid="notes-page">
      <PageHeader
        title="笔记"
        actions={
          <Button variant="primary" className="h-8 min-h-8 px-3 text-xs font-medium" onClick={() => void createNewNote()} disabled={creating}>
            <Icon icon={Plus} className="h-5 w-5" />
            {creating ? '正在新建…' : '新建笔记'}
          </Button>
        }
      />

      {createError ? (
        <p role="alert" className="border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]">
          新建笔记失败：{createError}
        </p>
      ) : null}

      <div className="space-y-2">
        <NoteSearch onOpen={openHit} />
        <p data-testid="notes-search-scope-note" className={goalId || tab === 'recent' ? 'text-xs text-[var(--muted)]' : 'sr-only'}>
          {hasGoalFilter
            ? '搜索覆盖全部笔记，不受页签与目标筛选限制。'
            : '搜索覆盖全部笔记，不受页签限制。'}
        </p>
      </div>

      <Disclosure
        title="粘贴保存外部学习原文"
        data-testid="notes-external-capture"
        className="rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] px-4 py-3"
        summaryClassName="text-sm font-medium text-[var(--ink)]"
        contentClassName="pt-3"
      >
        <ExternalLearningForm
          mode="record"
          saveVariant="secondary"
          onOpenRecord={(recordId) => {
            void openContent({ kind: 'external', id: recordId })
            void navigate(WORKSPACE_PATH)
          }}
          onNoteSaved={(write) => {
            void openContent({ kind: 'note', id: write.note.id, revision: write.note.revision })
            void navigate(WORKSPACE_PATH)
          }}
        />
      </Disclosure>

      <section className="space-y-3">
        <div className="sr-only">
          <h2 className={CARD_TITLE}>笔记列表</h2>
          <p
            data-testid="notes-navigation-note"
            className="text-xs text-[var(--muted)]"
          >
            在中央工作区打开并编辑
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div
            className="inline-flex flex-wrap items-center gap-1 rounded-control bg-[var(--surface-soft)] p-1"
            role="group"
            aria-label="笔记列表页签"
          >
            <Button
              type="button"
              variant={tab === 'all' ? 'secondary' : 'ghost'}
              aria-pressed={tab === 'all'}
              data-testid="notes-tab-all"
              className="min-h-8 px-3 py-1 text-xs"
              onClick={() => setTab('all')}
            >
              全部笔记
            </Button>
            <Button
              type="button"
              variant={tab === 'recent' ? 'secondary' : 'ghost'}
              aria-pressed={tab === 'recent'}
              data-testid="notes-tab-recent"
              className="min-h-8 px-3 py-1 text-xs"
              onClick={() => setTab('recent')}
            >
              最近编辑
            </Button>
          </div>

          {notes.status === 'ready' && threadNoteCount > 0 ? (
            <div
              role="group"
              aria-label="按笔记来源筛选"
              data-testid="notes-source-filter"
              className="flex flex-wrap items-center gap-1 rounded-control bg-[var(--surface-soft)] p-1"
            >
              {(
                [
                  { id: 'all', label: `全部 (${notes.data.items.length})` },
                  { id: 'standalone', label: `独立 (${standaloneNoteCount})` },
                  { id: 'thread', label: `线程笔记 (${threadNoteCount})` },
                ] as const
              ).map((item) => (
                <Button
                  key={item.id}
                  type="button"
                  variant={sourceFilter === item.id ? 'secondary' : 'ghost'}
                  aria-pressed={sourceFilter === item.id}
                  data-testid={`notes-source-filter-${item.id}`}
                  className="min-h-8 px-2 py-1 text-xs"
                  onClick={() => setSourceFilter(item.id)}
                >
                  {item.label}
                </Button>
              ))}
            </div>
          ) : null}

          {hasGoalFilter ? (
            <label htmlFor="notes-goal-filter" className="flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
              按目标筛选
              <select
                id="notes-goal-filter"
                data-testid="notes-goal-filter"
                value={goalId}
                onChange={(event) => setGoalId(event.target.value)}
                className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                <option value="">全部目标</option>
                {goals.data.map((goal) => (
                  <option key={goal.id} value={goal.id}>{goalLabel(goal)}</option>
                ))}
              </select>
            </label>
          ) : null}

          {notes.status === 'ready' ? (
            <p
              className="ml-auto text-xs text-[var(--secondary)]"
              data-testid="notes-order-note"
              data-notes-order-status={tab === 'all' ? 'api_order' : 'recent_first'}
              data-notes-count={visibleNotes.length}
              data-notes-window-status={partiallyLoaded ? 'partial' : 'full'}
            >
              {tab === 'all'
                ? `共 ${visibleNotes.length} 篇 · 默认顺序`
                : `共 ${visibleNotes.length} 篇 · 按更新时间从新到旧`}
              {partiallyLoaded ? `（只加载了最近 ${loadedCount} 篇，共 ${totalCount} 篇）` : ''}
            </p>
          ) : null}
        </div>

        {goals.status === 'error' ? (
          <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-goals-error">
            <p className="font-medium text-[var(--error-text)]">读取目标列表失败：{goals.message}</p>
            <p>目标筛选暂不可用；下面的笔记列表不受影响。</p>
            <Button variant="secondary" onClick={reloadGoals}>重试读取目标</Button>
          </div>
        ) : null}

        <div className={`${SURFACE_GROUP} px-4 py-1`}>
          {notes.status === 'loading' ? <p role="status" className="text-sm text-[var(--secondary)]">正在读取笔记…</p> : null}

          {notes.status === 'error' ? (
            <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]">
              <p className="font-medium text-[var(--error-text)]">读取笔记失败：{notes.message}</p>
              <p>这不代表没有笔记；请稍后重试。</p>
              <Button variant="secondary" onClick={reload}>重试</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && totalCount === 0 ? (
            <div className="flex flex-wrap items-center justify-between gap-3 py-4 text-sm text-[var(--secondary)]" data-testid="notes-empty">
              <p>还没有笔记。点击右上角「新建笔记」开始记录。</p>
              <Button asChild variant="secondary"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
            </div>
          ) : null}

          {notes.status === 'ready' && totalCount > 0 && visibleNotes.length === 0 && goalId ? (
            <div className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-filter-empty">
              <p>
                {partiallyLoaded
                  ? `目标「${goalFilterLabel}」在已加载的 ${loadedCount} 篇笔记里没有记录。`
                  : `目标「${goalFilterLabel}」暂无笔记。`}
              </p>
              <p>
                {partiallyLoaded
                  ? `共 ${totalCount} 篇笔记，这里只加载了最近 ${loadedCount} 篇；可能有未加载的笔记关联了这个目标。`
                  : `其余 ${totalCount} 篇笔记仍然存在，清除目标筛选就能看到。`}
              </p>
              <Button variant="secondary" onClick={() => setGoalId('')}>清除目标筛选</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && totalCount > 0 && visibleNotes.length === 0 && !goalId && sourceFilter !== 'all' ? (
            <div className="space-y-2 py-3 text-sm text-[var(--secondary)]" data-testid="notes-source-filter-empty">
              <p>{sourceFilter === 'thread' ? '当前没有学习线程笔记。' : '当前没有独立笔记。'}</p>
              <Button variant="secondary" onClick={() => setSourceFilter('all')}>查看全部来源</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && totalCount > 0 && visibleNotes.length === 0 && !goalId && sourceFilter === 'all' ? (
            <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-list-empty-page">
              <p className="font-medium text-[var(--error-text)]">共有 {totalCount} 篇笔记，但当前未能加载显示内容。</p>
              <p>这不代表笔记被删除；重试读取一次。</p>
              <Button variant="secondary" onClick={reload}>重试</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && visibleNotes.length > 0 ? (
            <ul
              ref={listRef}
              tabIndex={-1}
              aria-label="笔记列表"
              className="divide-y divide-[var(--border-soft)] rounded-control focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              data-testid="notes-list"
            >
              {visibleNotes.map((note) => {
                const pending = deleteState?.noteId === note.id ? deleteState : null
                const title = note.title || '未命名笔记'
                const snippet = noteSnippet(note.bodyMarkdown)
                return (
                  <li key={note.id} className="group flex flex-wrap items-center justify-between gap-3 py-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p
                          className="truncate text-sm font-medium text-[var(--ink)]"
                          title={`${title} · ${note.id}`}
                        >
                          {title}
                        </p>
                        {note.studyThread ? (
                          <span
                            data-testid={`notes-thread-badge-${note.id}`}
                            className="inline-flex shrink-0 items-center rounded-full bg-[var(--info-bg)] px-2 py-1 text-xs font-medium text-[var(--info-text)]"
                          >
                            线程笔记 · {note.studyThread.title || '学习空间'}
                          </span>
                        ) : null}
                      </div>
                      {snippet ? (
                        <p
                          data-testid={`notes-snippet-${note.id}`}
                          className="truncate text-xs text-[var(--secondary)]"
                        >
                          {snippet}
                        </p>
                      ) : null}
                      <p className="text-xs text-[var(--secondary)]" title={`修订 ${note.revision}`}>
                        {note.folderId ? '文件夹内' : '未整理'}
                        {note.goalIds && note.goalIds.length > 0 ? ` · 关联 ${note.goalIds.length} 个目标` : ''}
                        {openNoteIds.has(note.id) ? ' · 已在工作区打开' : ''}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {note.studyThread ? (
                        <Link
                          to={studyThreadPath(note.studyThread.id)}
                          data-testid={`notes-open-thread-${note.id}`}
                          className="inline-flex min-h-8 items-center rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 text-xs font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        >
                          回到线程
                        </Link>
                      ) : null}
                      <Button
                        type="button"
                        variant="ghost"
                        className="min-h-8 px-3 py-1 text-xs"
                        onClick={() => openNote(note)}
                      >
                        打开
                      </Button>
                      {pending ? (
                        <>
                          {pending.status === 'confirming' ? (
                            <span
                              data-testid={`notes-delete-prompt-${note.id}`}
                              className="text-xs font-medium text-[var(--error-text)]"
                            >
                              确认移除？
                            </span>
                          ) : null}
                          <Button
                            ref={confirmButtonRef}
                            type="button"
                            variant="destructive"
                            className="min-h-8 px-3 py-1 text-xs"
                            data-testid={`notes-delete-confirm-${note.id}`}
                            title="从列表移除；正文与历史版本仍保存在本机"
                            disabled={pending.status === 'deleting'}
                            onClick={() => void removeNote(note)}
                          >
                            {pending.status === 'deleting'
                              ? '删除中…'
                              : pending.status === 'failed'
                                ? '重试'
                                : '确认删除'}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            className="min-h-8 px-3 py-1 text-xs"
                            data-testid={`notes-delete-cancel-${note.id}`}
                            disabled={pending.status === 'deleting'}
                            onClick={() => cancelDelete(note.id)}
                          >
                            取消
                          </Button>
                        </>
                      ) : (
                        <Button
                          type="button"
                          variant="ghost"
                          className="min-h-8 px-3 py-1 text-xs text-[var(--error-text)] opacity-75 md:opacity-0 transition-opacity duration-[var(--duration-micro)] group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 hover:bg-[var(--error-bg)] hover:text-[var(--error-text)]"
                          data-testid={`notes-delete-${note.id}`}
                          ref={(element) => {
                            if (element) rowDeleteRefs.current.set(note.id, element)
                            else rowDeleteRefs.current.delete(note.id)
                          }}
                          aria-label={`删除「${title}」`}
                          onClick={() => startDelete(note.id)}
                        >
                          删除
                        </Button>
                      )}
                    </div>
                    {pending?.status === 'failed' ? (
                      <p
                        role="alert"
                        data-testid={`notes-delete-error-${note.id}`}
                        className="w-full text-xs text-[var(--error-text)]"
                      >
                        删除失败：{pending.message}
                      </p>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          ) : null}
        </div>
      </section>

      <div className={extraOpenNoteEntries.length > 0 ? 'space-y-6 border-t border-[var(--border-soft)] pt-6' : 'space-y-6'}>
        {extraOpenNoteEntries.length > 0 ? (
          <section
            className="space-y-3"
            data-testid="notes-open-tabs"
            aria-label="工作区中已打开的笔记"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className={CARD_TITLE}>工作区中已打开</h2>
              <Link
                to={WORKSPACE_PATH}
                className="text-xs font-medium text-[var(--primary)] underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                回到工作区
              </Link>
            </div>
            <ul className="flex flex-wrap gap-2 text-xs">
              {extraOpenNoteEntries.map((entry) => (
                <li
                  key={entry.id}
                  title={`笔记 · ${entry.id}`}
                  data-note-id={entry.id}
                  className="rounded-control bg-[var(--surface-soft)] px-3 py-1 text-[var(--ink)]"
                >
                  {entry.title}
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        <details className="px-1 py-2">
          <summary className="cursor-pointer text-sm font-medium text-[var(--secondary)] hover:text-[var(--ink)]">
            更多：关联其他来源记录
          </summary>
          <div className="mt-4 space-y-6 border-t border-[var(--border-soft)] pt-4">
            <section className="space-y-3" data-testid="create-linked-note-section">
              <h2 className={CARD_TITLE}>从已有外部记录新建笔记</h2>
              <p className="text-xs text-[var(--secondary)]">
                仅关联外部学习记录引用，不复制原文到笔记正文。粘贴一段新原文时用上方的「保存为笔记」。
              </p>
              <form
                className="flex flex-col gap-3 sm:flex-row sm:items-center"
                onSubmit={(event) => {
                  event.preventDefault()
                  void createLinkedNote()
                }}
              >
                <Input
                  aria-label="关联笔记标题"
                  data-testid="linked-note-title-input"
                  placeholder="笔记标题（默认：外部学习笔记）"
                  value={linkedTitle}
                  onChange={(event) => {
                    setLinkedTitle(event.target.value)
                    linkedKeyRef.current = null
                  }}
                />
                <Input
                  aria-label="外部学习记录编号"
                  data-testid="linked-note-record-id-input"
                  placeholder="粘贴外部学习记录编号"
                  value={linkedRecordId}
                  onChange={(event) => {
                    setLinkedRecordId(event.target.value)
                    linkedKeyRef.current = null
                  }}
                />
                <Button
                  type="submit"
                  variant="secondary"
                  className="shrink-0"
                  data-testid="create-linked-note-submit"
                  disabled={creatingLinked || !linkedRecordId.trim()}
                >
                  {creatingLinked ? '正在创建…' : '创建并关联来源'}
                </Button>
              </form>
              {linkedError ? (
                <p role="alert" data-testid="create-linked-note-error" className="text-xs text-[var(--error-text)]">
                  创建失败：{linkedError}
                </p>
              ) : null}
            </section>
          </div>
        </details>
      </div>
    </div>
  )
}
