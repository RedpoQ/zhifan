import { useEffect, useMemo, useRef, useState } from 'react'
import { NotebookPen, Plus } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { ExternalLearningForm } from '@/components/goals/ExternalLearningForm'
import { NoteSearch } from '@/components/notes/NoteSearch'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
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
import { WORKSPACE_PATH } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * 笔记导航页：只负责列出、筛选与打开笔记。
 *
 * 编辑、组织归 `components/notes/**`；这里不复制编辑器规则，只把已有 client 的
 * 读取结果列出来，并把笔记作为 `note` 内容引用打开到中央工作区。
 *
 * 三种「列表」严格分开，不互相冒充：
 * - **全部笔记**：`GET /api/notes` 的返回顺序（后端当前按 `updated_at DESC, id ASC`）；
 * - **最近编辑**：同一批记录在页面内按 `updatedAt` 倒序重排（只用已有字段，不新增
 *   后端参数、不新增日期格式；时间相同时按 id 稳定排序）；
 * - **搜索**：走 `GET /api/notes/search`（`NoteSearch` 组件），在**全部**笔记里查，
 *   不受页签与目标筛选影响；空结果与请求失败是两种状态。
 *
 * 目标筛选只读既有的 `NoteRecord.goalIds`（后端 `_with_relations` 附带的关联），
 * 不新建关系表、不做目标分类体系。筛选为空时说明是「该目标暂无笔记」，而不是
 * 「一篇笔记都没有」。
 *
 * 删除（W4-01）走既有的软删接口 `DELETE /api/notes/{id}`：
 * - 行内两步确认，第一次点击只把按钮换成「确认删除/取消」，请求要第二次点击才发；
 * - 请求**带 `expectedRevision`**（正文写入的冲突口径同样适用于删除），`applied` 与
 *   `already_applied` 都算成功（软删可重复调用，幂等），不显示“删除失败”；
 * - 只有服务端确认后才把该行移出本次列表，然后走**同一个** `listNotes` effect
 *   重新对账，不新增状态层、不做乐观移除；
 * - 失败时行保留，行内给出可读原因与「重试」；焦点在确认、取消、删除完成三种情况下
 *   都落回可预期位置（确认按钮 / 该行的删除按钮 / 列表）。
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

/** 一次读取的结果：`total` 是后端的总数，`items` 只是本次加载的页。 */
type NoteList = { items: NoteRecord[]; total: number }

type NotesTab = 'all' | 'recent'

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

/** 已经打开的同类内容只切焦点，不重复开标签（实现已提升到 `lib/workspace/open-content`）。 */

export function NotesPage() {
  const navigate = useNavigate()
  const state = useWorkspaceState(workspaceStore)
  const [notes, setNotes] = useState<Loaded<NoteList>>({ status: 'loading' })
  const [goals, setGoals] = useState<Loaded<GoalSummary[]>>({ status: 'loading' })
  const [tab, setTab] = useState<NotesTab>('all')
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
  /** 焦点请求只在提交后的那次渲染里兑现一次：不在 effect 里 setState。 */
  const focusRequestRef = useRef<FocusRequest | null>(null)

  // 首屏状态就是 loading；重试时由 {@link reload} 显式复位，effect 里只发请求。
  useEffect(() => {
    let cancelled = false
    listNotes({ limit: LIST_LIMIT })
      .then((result) => {
        if (!cancelled) setNotes({ status: 'ready', data: { items: result.items, total: result.total } })
      })
      .catch((reason: unknown) => {
        if (!cancelled) setNotes({ status: 'error', message: describeError(reason) })
      })
    return () => {
      cancelled = true
    }
  }, [reloadToken])

  // 目标名只用于筛选下拉的标签；读取失败不阻断笔记列表，所以单独一层状态。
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

  /** 提交/取消后把焦点放回可预期位置；被点掉的按钮已经不在了，不能留在 body 上。 */
  useEffect(() => {
    const request = focusRequestRef.current
    if (!request) return
    focusRequestRef.current = null
    if (request.target === 'list') listRef.current?.focus()
    else if (request.target === 'confirm') confirmButtonRef.current?.focus()
    else rowDeleteRefs.current.get(request.noteId)?.focus()
  })

  /** 第一步：只换按钮，不发请求（“不能一点就删”）。 */
  function startDelete(noteId: string) {
    focusRequestRef.current = { target: 'confirm' }
    setDeleteState({ status: 'confirming', noteId })
  }

  function cancelDelete(noteId: string) {
    focusRequestRef.current = { target: 'row', noteId }
    setDeleteState(null)
  }

  /**
   * 第二步：带 `expectedRevision` 落到既有软删接口。
   *
   * `already_applied` 是同一结果的重放（笔记此前已软删），按成功处理；只有 reject
   * 才算失败，失败不动列表，因此不存在“乐观移除后再复活”。
   */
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
      // 删掉的是本地这一页：再走同一个 effect 与后端对账，不新增第二套取数路径。
      setReloadToken((token) => token + 1)
      focusRequestRef.current = { target: 'list' }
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
  /** 目标名读不到时退回 id：不编造名字。 */
  const goalFilterLabel = goalName ? goalLabel(goalName) : goalId

  /** 已加载页的一篇子集：先按目标筛选，再按页签决定顺序。 */
  const visibleNotes = useMemo(() => {
    if (notes.status !== 'ready') return []
    const filtered = goalId
      ? notes.data.items.filter((note) => (note.goalIds ?? []).includes(goalId))
      : notes.data.items
    if (tab === 'all') return filtered
    return [...filtered].sort(compareByUpdatedAtDesc)
  }, [notes, goalId, tab])

  /**
   * 工作区里已经打开的笔记（按标签去重）。
   *
   * 标签引用只带 `kind + id`，**id 不是给读者看的标题**（B3）：标题从本次读到的
   * 笔记列表里回填；回填不到就说「标题尚未加载」，id 只留在 `title` 属性/`data-`
   * 里供调试，不进主视线。不为了显示标题额外发请求，也不编一个名字。
   */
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

  const loadedCount = notes.status === 'ready' ? notes.data.items.length : 0
  const totalCount = notes.status === 'ready' ? notes.data.total : 0
  /** 后端还有没加载进来的笔记；此时筛选与排序只覆盖已加载的部分，文案要说清。 */
  const partiallyLoaded = totalCount > loadedCount
  const hasGoalFilter = goals.status === 'ready' && goals.data.length > 0

  return (
    <div className="space-y-6" data-testid="notes-page">
      <PageHeader
        title="笔记"
        description="本地保存的学习笔记索引，可检索正文或关联外部学习原文。"
        actions={
          /* 新建笔记的唯一主按钮：空状态不再复制一份同文案的主按钮（UX 审计 F9）。 */
          <Button variant="primary" onClick={() => void createNewNote()} disabled={creating}>
            <Plus aria-hidden="true" className="h-4 w-4" />
            {creating ? '正在新建…' : '新建笔记'}
          </Button>
        }
      />

      {createError ? (
        <p role="alert" className="rounded-card border border-[var(--error-border)] bg-[var(--error-bg)]/45 px-4 py-3 text-sm text-[var(--error-text)]">
          新建笔记失败：{createError}
        </p>
      ) : null}

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.55fr)_300px]">
        <div className="min-w-0 space-y-5">
      <section className={SURFACE_BLOCK}>
        <NoteSearch onOpen={openHit} />
        <p data-testid="notes-search-scope-note" className="px-4 pb-3 text-xs text-[var(--secondary)]">
          {hasGoalFilter
            ? '搜索覆盖全部笔记的标题与正文，不受下方页签和目标筛选限制。'
            : '搜索覆盖全部笔记的标题与正文，不受下方页签限制。'}
        </p>
      </section>

      <section className={`${SURFACE_SECTION} px-6 py-5`}>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className={CARD_TITLE}>笔记列表</h2>
          <p
            data-testid="notes-navigation-note"
            className="text-xs text-[var(--secondary)]"
          >
            点击条目将在中央工作区打开，切换导航不丢草稿。
          </p>
        </div>
        <div
          className="mt-3 inline-flex flex-wrap items-center gap-1 rounded-control bg-[var(--surface-soft)] p-0.5"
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

        {notes.status === 'ready' ? (
          <p
            className="mt-3 text-xs text-[var(--secondary)]"
            data-testid="notes-order-note"
            data-notes-order-status={tab === 'all' ? 'api_order' : 'recent_first'}
            data-notes-count={visibleNotes.length}
            data-notes-window-status={partiallyLoaded ? 'partial' : 'full'}
          >
            {tab === 'all'
              ? `共 ${visibleNotes.length} 篇 · 接口返回顺序`
              : `共 ${visibleNotes.length} 篇 · 按更新时间从新到旧`}
            {partiallyLoaded ? `（只加载了最近 ${loadedCount} 篇，共 ${totalCount} 篇）` : ''}
          </p>
        ) : null}

        {goals.status === 'error' ? (
          <div role="alert" className="mt-3 space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-goals-error">
            <p className="font-medium text-[var(--error-text)]">读取目标列表失败：{goals.message}</p>
            <p>目标筛选暂不可用；下面的笔记列表不受影响。</p>
            <Button variant="secondary" onClick={reloadGoals}>重试读取目标</Button>
          </div>
        ) : null}

        {hasGoalFilter ? (
          <label htmlFor="notes-goal-filter" className="mt-3 flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
            按目标筛选
            <select
              id="notes-goal-filter"
              data-testid="notes-goal-filter"
              value={goalId}
              onChange={(event) => setGoalId(event.target.value)}
              className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)]"
            >
              <option value="">全部目标</option>
              {goals.data.map((goal) => (
                <option key={goal.id} value={goal.id}>{goalLabel(goal)}</option>
              ))}
            </select>
          </label>
        ) : null}

        <div className="mt-4">
          {notes.status === 'loading' ? <p role="status" className="text-sm text-[var(--secondary)]">正在读取笔记…</p> : null}

          {notes.status === 'error' ? (
            <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]">
              <p className="font-medium text-[var(--error-text)]">读取笔记失败：{notes.message}</p>
              <p>这不代表没有笔记；接口恢复后重试即可。</p>
              <Button variant="secondary" onClick={reload}>重试</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && totalCount === 0 ? (
            <div className="flex items-start gap-4 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-5 text-sm text-[var(--secondary)]" data-testid="notes-empty">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-control border border-[var(--brand-border)] bg-[var(--accent)] text-[var(--primary)]">
                <NotebookPen aria-hidden="true" className="h-5 w-5" />
              </span>
              <div className="space-y-2.5">
                {/* 同一个动作只留页头那一个主按钮：这里只指明入口，不再重复按钮。 */}
                <p className="leading-relaxed">还没有笔记。点击右上角「新建笔记」开始记录。</p>
                <Button asChild variant="secondary"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
              </div>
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

          {notes.status === 'ready' && totalCount > 0 && visibleNotes.length === 0 && !goalId ? (
            <div role="alert" className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-list-empty-page">
              <p className="font-medium text-[var(--error-text)]">接口报告共 {totalCount} 篇笔记，但本次没有返回可显示的内容。</p>
              <p>这不代表笔记被删除；重试读取一次。</p>
              <Button variant="secondary" onClick={reload}>重试</Button>
            </div>
          ) : null}

          {notes.status === 'ready' && visibleNotes.length > 0 ? (
            <ul
              ref={listRef}
              tabIndex={-1}
              aria-label="笔记列表"
              className="divide-y divide-[var(--border)] rounded-control focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              data-testid="notes-list"
            >
              {visibleNotes.map((note) => {
                const pending = deleteState?.noteId === note.id ? deleteState : null
                const title = note.title || '未命名笔记'
                return (
                  <li key={note.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                    <div className="min-w-0">
                      {/* 行标题是用户认得出的标题；内部 id 只放在 `title` 属性里。 */}
                      <p
                        className="truncate text-sm font-medium text-[var(--ink)]"
                        title={`${title} · ${note.id}`}
                      >
                        {title}
                      </p>
                      <p className="text-xs text-[var(--secondary)]">
                        {note.folderId ? '文件夹内' : '未整理'} · 修订 {note.revision}
                        {note.goalIds && note.goalIds.length > 0 ? ` · 关联 ${note.goalIds.length} 个目标` : ''}
                        {openNoteIds.has(note.id) ? ' · 已在工作区打开' : ''}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        type="button"
                        variant="secondary"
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
                            className="min-h-8 px-2.5 py-1 text-xs"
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
                          className="min-h-8 px-2.5 py-1 text-xs text-[var(--error-text)] hover:bg-[var(--error-bg)]/60 hover:text-[var(--error-text)]"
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
        </div>
        <aside className="space-y-4">
          {/* 工作区里已打开的内容：移动到右侧辅助栏，保持主区聚焦。 */}
          {openNoteEntries.length > 0 ? (
            <section
              className={`${SURFACE_BLOCK} space-y-2.5 p-5`}
              data-testid="notes-open-tabs"
              aria-label="工作区中已打开的笔记"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className={CARD_TITLE}>工作区中已打开</h2>
                <Link
                  to={WORKSPACE_PATH}
                  className="text-xs font-medium text-[var(--primary)] underline-offset-4 hover:underline"
                >
                  回到工作区
                </Link>
              </div>
              <ul className="flex flex-wrap gap-2 text-xs">
                {openNoteEntries.map((entry) => (
                  <li
                    key={entry.id}
                    title={`笔记 · ${entry.id}`}
                    data-note-id={entry.id}
                    className="rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2.5 py-1 text-[var(--ink)]"
                  >
                    {entry.title}
                  </li>
                ))}
              </ul>
              <p className="text-xs leading-relaxed text-[var(--secondary)]">
                编辑区在中央工作区；本页只负责导航，不重复一份编辑器。
              </p>
            </section>
          ) : null}

          <section className={`${SURFACE_BLOCK} space-y-3 p-5`} data-testid="create-linked-note-section">
            <h2 className={CARD_TITLE}>从外部来源新建笔记</h2>
            <p className="text-xs leading-relaxed text-[var(--secondary)]">
              创建笔记并在同一事务内关联外部学习原文（仅保存引用，不复制原文到正文）。
            </p>
            <form
              className="space-y-2.5"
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
                aria-label="外部学习记录 ID"
                data-testid="linked-note-record-id-input"
                placeholder="外部 Record ID"
                value={linkedRecordId}
                onChange={(event) => {
                  setLinkedRecordId(event.target.value)
                  linkedKeyRef.current = null
                }}
              />
              <Button
                type="submit"
                variant="secondary"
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

          <ExternalLearningForm
            mode="record"
            saveVariant="secondary"
            onSaved={(write) => {
              setLinkedRecordId(write.record.id)
              linkedKeyRef.current = null
            }}
            onOpenRecord={(recordId) => {
              openContent({ kind: 'external', id: recordId })
              navigate(WORKSPACE_PATH)
            }}
            onLinkedNoteCreated={(note) => {
              openContent({ kind: 'note', id: note.id, revision: note.revision })
              navigate(WORKSPACE_PATH)
            }}
          />
        </aside>
      </div>
    </div>
  )
}
