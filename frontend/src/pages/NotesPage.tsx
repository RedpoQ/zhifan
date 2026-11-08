import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { NoteSearch } from '@/components/notes/NoteSearch'
import { Button } from '@/components/ui/button'
import { listGoals, type GoalSummary } from '@/lib/clients/goals'
import { createNote, listNotes, type NoteRecord, type NoteSearchHit } from '@/lib/clients/notes'
import { WORKSPACE_PATH } from '@/lib/routes'
import type { ContentRef } from '@/lib/workspace/content-ref'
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
 */

type Loaded<T> =
  | { status: 'loading' }
  | { status: 'ready'; data: T }
  | { status: 'error'; message: string }

/** 一次读取的结果：`total` 是后端的总数，`items` 只是本次加载的页。 */
type NoteList = { items: NoteRecord[]; total: number }

type NotesTab = 'all' | 'recent'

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
  const [notes, setNotes] = useState<Loaded<NoteList>>({ status: 'loading' })
  const [goals, setGoals] = useState<Loaded<GoalSummary[]>>({ status: 'loading' })
  const [tab, setTab] = useState<NotesTab>('all')
  const [goalId, setGoalId] = useState('')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [goalsReloadToken, setGoalsReloadToken] = useState(0)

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

  const openNoteIds = new Set(
    Object.values(state.layout.panes).flatMap((pane) =>
      pane.tabs.filter((tabItem) => tabItem.content.kind === 'note').map((tabItem) => ('id' in tabItem.content ? tabItem.content.id : '')),
    ),
  )

  const loadedCount = notes.status === 'ready' ? notes.data.items.length : 0
  const totalCount = notes.status === 'ready' ? notes.data.total : 0
  /** 后端还有没加载进来的笔记；此时筛选与排序只覆盖已加载的部分，文案要说清。 */
  const partiallyLoaded = totalCount > loadedCount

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

      <section className="rounded-[28px] border border-[var(--border)] bg-white shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <NoteSearch onOpen={openHit} />
        <p className="px-4 pb-3 text-[11px] text-[var(--secondary)]">
          搜索在全部笔记的标题与正文里查找，不受下面的页签和目标筛选影响。
        </p>
      </section>

      <section className="rounded-[28px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]">
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="笔记列表页签">
          <Button
            variant={tab === 'all' ? 'default' : 'ghost'}
            aria-pressed={tab === 'all'}
            data-testid="notes-tab-all"
            onClick={() => setTab('all')}
          >
            全部笔记
          </Button>
          <Button
            variant={tab === 'recent' ? 'default' : 'ghost'}
            aria-pressed={tab === 'recent'}
            data-testid="notes-tab-recent"
            onClick={() => setTab('recent')}
          >
            最近编辑
          </Button>
        </div>

        {notes.status === 'ready' ? (
          <p className="mt-3 text-xs text-[var(--secondary)]" data-testid="notes-order-note">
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

        {goals.status === 'ready' && goals.data.length > 0 ? (
          <label htmlFor="notes-goal-filter" className="mt-3 flex flex-wrap items-center gap-2 text-xs text-[var(--secondary)]">
            按目标筛选
            <select
              id="notes-goal-filter"
              data-testid="notes-goal-filter"
              value={goalId}
              onChange={(event) => setGoalId(event.target.value)}
              className="rounded-lg border border-[var(--border)] bg-white px-2 py-1 text-xs text-[var(--ink)]"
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
            <div className="space-y-2 text-sm text-[var(--secondary)]" data-testid="notes-empty">
              <p>还没有笔记。新建一篇后可以在这里打开、继续编辑。</p>
              <div className="flex flex-wrap gap-2">
                <Button onClick={() => void createNewNote()} disabled={creating}>新建笔记</Button>
                <Button asChild variant="ghost"><Link to={WORKSPACE_PATH}>去学习</Link></Button>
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
            <ul className="divide-y divide-[var(--border)]" data-testid="notes-list">
              {visibleNotes.map((note) => (
                <li key={note.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-[var(--ink)]">{note.title || '未命名笔记'}</p>
                    <p className="text-xs text-[var(--secondary)]">
                      {note.folderId ? '文件夹内' : '未整理'} · 修订 {note.revision}
                      {note.goalIds && note.goalIds.length > 0 ? ` · 关联 ${note.goalIds.length} 个目标` : ''}
                      {openNoteIds.has(note.id) ? ' · 已在工作区打开' : ''}
                    </p>
                  </div>
                  <Button variant="ghost" onClick={() => openNote(note)}>打开</Button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      </section>
    </div>
  )
}
