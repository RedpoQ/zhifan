import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { listGoals } from '@/lib/clients/goals'
import {
  createNote,
  deleteNote,
  listNotes,
  NotesApiError,
  searchNotes,
} from '@/lib/clients/notes'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { NotesPage } from './NotesPage'

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  // 保留真实的 `NotesApiError`：错误的 `code` 映射是产品行为，不是测试细节。
  return {
    ...actual,
    listNotes: vi.fn(),
    createNote: vi.fn(),
    searchNotes: vi.fn(),
    deleteNote: vi.fn(),
  }
})
vi.mock('@/lib/clients/goals', () => ({ listGoals: vi.fn() }))

const listNotesMock = vi.mocked(listNotes)
const createNoteMock = vi.mocked(createNote)
const searchNotesMock = vi.mocked(searchNotes)
const deleteNoteMock = vi.mocked(deleteNote)
const listGoalsMock = vi.mocked(listGoals)

function LocationProbe() {
  return <output data-testid="path">{useLocation().pathname}</output>
}

function renderNotes() {
  return render(<MemoryRouter><NotesPage /><LocationProbe /></MemoryRouter>)
}

type TestNote = {
  id: string
  title: string
  bodyMarkdown: string
  revision: number
  createdAt: string
  updatedAt: string
  deletedAt: string | null
  folderId: string | null
  tags: never[]
  goalIds: string[]
  studyThread?: { id: string; title: string } | null
}

function note(overrides: Partial<TestNote> = {}): TestNote {
  return {
    id: 'note_1',
    title: '二分查找要点',
    bodyMarkdown: '# 要点',
    revision: 4,
    createdAt: '2026-11-01T00:00:00Z',
    updatedAt: '2026-11-02T00:00:00Z',
    deletedAt: null,
    folderId: null,
    tags: [],
    goalIds: [],
    ...overrides,
  }
}

const NOTE = note()

function readyNotes(items: TestNote[], total = items.length) {
  listNotesMock.mockResolvedValue({ items, total, limit: 50, offset: 0 })
}

beforeEach(() => {
  vi.clearAllMocks()
  workspaceStore.reset()
  readyNotes([])
  listGoalsMock.mockResolvedValue({ goals: [], total: 0 })
})

/** 「主按钮」= 实心 `--primary` 底的控件；secondary/ghost 都不算。 */
function primaryControls(container: HTMLElement): Element[] {
  return Array.from(container.querySelectorAll('button, a')).filter((element) =>
    (element.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
  )
}

// ---------------------------------------------------------------------------
// F9：空状态不再复制页头的「新建笔记」。同一屏、同一动作只留一个主按钮。
// ---------------------------------------------------------------------------
describe('NotesPage action hierarchy', () => {
  it('keeps exactly one "新建笔记" and one primary action on the empty screen', async () => {
    const { container } = renderNotes()

    expect(await screen.findByTestId('notes-empty')).toBeInTheDocument()
    // 同文案、同动作的第二个按钮已删除：页头那份是唯一入口。
    const newNote = screen.getAllByRole('button', { name: '新建笔记' })
    expect(newNote).toHaveLength(1)
    expect(newNote[0]!.closest('header')).not.toBeNull()

    // 页面上（含页签与搜索框）总共只有一个实心主按钮，即页头的「新建笔记」。
    const actions = primaryControls(container)
    expect(actions).toHaveLength(1)
    expect(actions[0]).toBe(newNote[0])

    // 空状态本身只留次级动作，不再与页头抢主按钮。
    const empty = screen.getByTestId('notes-empty')
    expect(primaryControls(empty as HTMLElement)).toHaveLength(0)
  })

  it('keeps primary <= 1 with listed notes, deduplicates workspace copy, and syncs search hint with goal filter (#160)', async () => {
    readyNotes([NOTE], 1)
    const { container } = renderNotes()

    await screen.findByTestId('notes-list')
    expect(primaryControls(container)).toHaveLength(1)
    expect(screen.queryByRole('heading', { name: '笔记与工作区' })).not.toBeInTheDocument()
    expect(screen.getByTestId('notes-search-scope-note')).not.toHaveTextContent('目标筛选')
  })

  it('mentions goal filter in search scope hint only when goal filter is available (#160)', async () => {
    readyNotes([NOTE], 1)
    listGoalsMock.mockResolvedValue({
      goals: [{ id: 'goal_1', name: '线性代数', shortName: null } as never],
      total: 1,
    })
    renderNotes()

    await screen.findByTestId('notes-goal-filter')
    expect(screen.getByTestId('notes-search-scope-note')).toHaveTextContent('目标筛选')
  })

  it('keeps the creating state on the single remaining entry', async () => {
    let resolveCreate!: (value: unknown) => void
    createNoteMock.mockImplementation(
      () => new Promise((resolve) => { resolveCreate = resolve }) as never,
    )
    renderNotes()

    expect(await screen.findByTestId('notes-empty')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: '新建笔记' })
    fireEvent.click(button)

    expect(await screen.findByRole('button', { name: '正在新建…' })).toBeDisabled()
    resolveCreate({ status: 'applied', resourceIds: ['note_2'], revisions: { note_2: 1 }, note: NOTE })
    await waitFor(() => expect(screen.getByRole('button', { name: '新建笔记' })).toBeEnabled())
  })
})

describe('NotesPage', () => {
  it('lists notes and opens them in the shared workspace instead of a page-local editor', async () => {
    readyNotes([NOTE], 1)
    renderNotes()

    const open = await screen.findByRole('button', { name: '打开' })
    fireEvent.click(open)

    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    const pane = workspaceStore.getSnapshot().layout.panes.pane_1!
    expect(pane.tabs).toHaveLength(1)
    expect(pane.tabs[0]!.content).toEqual({ kind: 'note', id: 'note_1', revision: 4 })
  })

  it('offers a real "new note" entry and keeps it out of the empty-state-only path', async () => {
    createNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note_new'],
      revisions: { note_new: 1 },
      note: { ...NOTE, id: 'note_new', title: '未命名笔记', revision: 1 },
    })
    renderNotes()

    expect(await screen.findByTestId('notes-empty')).toBeInTheDocument()
    const buttons = screen.getAllByRole('button', { name: '新建笔记' })
    expect(buttons).toHaveLength(1)
    fireEvent.click(buttons[0]!)

    await waitFor(() => expect(createNoteMock).toHaveBeenCalledWith({ title: '未命名笔记' }))
    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    expect(workspaceStore.getSnapshot().layout.panes.pane_1!.tabs[0]!.content).toEqual({
      kind: 'note',
      id: 'note_new',
      revision: 1,
    })
  })

  it('reports a read failure instead of an empty list', async () => {
    listNotesMock.mockRejectedValue(new Error('笔记接口不可用'))
    renderNotes()

    expect(await screen.findByText('读取笔记失败：笔记接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('notes-empty')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
  })

  it('默认“全部笔记”保持接口顺序，“最近编辑”按 updatedAt 从新到旧重排', async () => {
    // 接口顺序刻意不是时间顺序：最近编辑页签必须自己排，而不是照抄。
    readyNotes([
      note({ id: 'note_old', title: '旧笔记', updatedAt: '2026-10-01T00:00:00Z' }),
      note({ id: 'note_new', title: '新笔记', updatedAt: '2026-11-06T00:00:00Z' }),
      note({ id: 'note_mid', title: '中间笔记', updatedAt: '2026-11-01T00:00:00Z' }),
    ])
    renderNotes()

    const list = await screen.findByTestId('notes-list')
    expect(list.textContent).toContain('旧笔记')
    expect(screen.getByTestId('notes-tab-all')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('notes-order-note')).toHaveTextContent('默认顺序')
    expect(screen.getByTestId('notes-order-note')).not.toHaveTextContent('接口返回顺序')
    expect(list).not.toHaveTextContent(/修订 \d+/)
    expect(screen.getByTestId('linked-note-record-id-input')).not.toHaveAttribute('placeholder', '外部 Record ID')

    fireEvent.click(screen.getByTestId('notes-tab-recent'))

    const titles = screen
      .getByTestId('notes-list')
      .querySelectorAll('p.truncate')
    expect([...titles].map((node) => node.textContent)).toEqual(['新笔记', '中间笔记', '旧笔记'])
    expect(screen.getByTestId('notes-tab-recent')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('notes-order-note')).toHaveTextContent('按更新时间从新到旧')
  })

  it('按目标关联筛选，命中时只显示该目标的笔记', async () => {
    readyNotes([
      note({ id: 'note_a', title: '线性代数 A', goalIds: ['goal_1'] }),
      note({ id: 'note_b', title: '概率论 B', goalIds: ['goal_2'] }),
      note({ id: 'note_c', title: '无目标 C', goalIds: [] }),
    ])
    listGoalsMock.mockResolvedValue({
      goals: [{ id: 'goal_1', name: '线性代数', shortName: null } as never],
      total: 1,
    })
    renderNotes()

    const select = await screen.findByTestId('notes-goal-filter')
    await waitFor(() => expect(select).toHaveTextContent('线性代数'))
    fireEvent.change(select, { target: { value: 'goal_1' } })

    const list = await screen.findByTestId('notes-list')
    expect(list).toHaveTextContent('线性代数 A')
    expect(list).not.toHaveTextContent('概率论 B')
    expect(list).not.toHaveTextContent('无目标 C')
    expect(screen.queryByTestId('notes-empty')).not.toBeInTheDocument()
  })

  it('筛选结果为空时如实说“该目标暂无笔记”，不冒充“一篇笔记都没有”', async () => {
    readyNotes([note({ id: 'note_a', title: '线性代数 A', goalIds: ['goal_1'] })], 1)
    listGoalsMock.mockResolvedValue({
      goals: [{ id: 'goal_2', name: '概率论', shortName: null } as never],
      total: 1,
    })
    renderNotes()

    const select = await screen.findByTestId('notes-goal-filter')
    fireEvent.change(select, { target: { value: 'goal_2' } })

    expect(await screen.findByTestId('notes-filter-empty')).toHaveTextContent('目标「概率论」暂无笔记。')
    expect(screen.getByTestId('notes-filter-empty')).toHaveTextContent('其余 1 篇笔记仍然存在')
    expect(screen.queryByTestId('notes-empty')).not.toBeInTheDocument()
    expect(screen.queryByText('正在读取笔记…')).not.toBeInTheDocument()
  })

  it('目标列表读取失败时只禁用筛选，不隐藏笔记列表', async () => {
    readyNotes([note({ id: 'note_a', title: '线性代数 A', goalIds: ['goal_1'] })], 1)
    listGoalsMock.mockRejectedValue(new Error('目标接口不可用'))
    renderNotes()

    expect(await screen.findByTestId('notes-goals-error')).toHaveTextContent('读取目标列表失败：目标接口不可用')
    const list = screen.getByTestId('notes-list')
    expect(list).toHaveTextContent('线性代数 A')
    expect(screen.queryByTestId('notes-goal-filter')).not.toBeInTheDocument()
  })

  it('搜索覆盖全部笔记，点击结果把该笔记打开到工作区', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' })], 1)
    searchNotesMock.mockResolvedValue({
      items: [{
        id: 'note_9',
        revision: 7,
        title: '区间减半',
        excerpt: '…每次把区间减半…',
        folderId: null,
        updatedAt: '2026-11-05T09:00:00Z',
      }],
      total: 1,
      limit: 10,
      offset: 0,
      mode: 'fts',
    })
    renderNotes()

    fireEvent.change(await screen.findByTestId('note-search-input'), { target: { value: '区间' } })
    fireEvent.click(screen.getByTestId('note-search-submit'))

    await waitFor(() => expect(searchNotesMock).toHaveBeenCalledWith({ query: '区间', limit: 10, offset: 0 }))
    fireEvent.click(await screen.findByTestId('note-search-hit-note_9'))

    await waitFor(() => expect(screen.getByTestId('path')).toHaveTextContent('/learning'))
    expect(workspaceStore.getSnapshot().layout.panes.pane_1!.tabs[0]!.content).toEqual({
      kind: 'note',
      id: 'note_9',
      revision: 7,
    })
  })

  it('搜索失败时显示错误与重试，不把失败当成“没有结果”', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' })], 1)
    searchNotesMock.mockRejectedValue(new Error('搜索接口不可用'))
    renderNotes()

    fireEvent.change(await screen.findByTestId('note-search-input'), { target: { value: '区间' } })
    fireEvent.click(screen.getByTestId('note-search-submit'))

    expect(await screen.findByTestId('note-search-error')).toHaveTextContent('搜索接口不可用')
    expect(screen.queryByTestId('note-search-empty')).not.toBeInTheDocument()
    expect(screen.getByTestId('note-search-retry')).toBeInTheDocument()
    // 搜索失败不影响列表本身。
    expect(screen.getByTestId('notes-list')).toHaveTextContent('二分查找要点')
  })
})

// ---------------------------------------------------------------------------
// B3：笔记页信息架构。本页是导航，阅读/编辑区在工作区；两边的名字都必须是用户
// 认得出的标题，内部 id 只允许出现在 title 属性这类非主视线位置。
// ---------------------------------------------------------------------------
describe('NotesPage navigation and titles', () => {
  it('names open workspace notes without duplicating notes already tagged in the list (P2-3)', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' })], 1)
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 4 })
    workspaceStore.openTab({ kind: 'note', id: 'note_not_loaded', revision: 1 })

    renderNotes()

    // 已在主列表显示的 note_1 用行内「已在工作区打开」标示，不再在下方「工作区中已打开」重复展示。
    const list = await screen.findByTestId('notes-list')
    expect(list).toHaveTextContent('二分查找要点')
    expect(list).toHaveTextContent('已在工作区打开')

    const open = await screen.findByTestId('notes-open-tabs')
    expect(open).not.toHaveTextContent('二分查找要点')
    // 标题还没加载到且不在主列表里的标签留在下方，说明「还没加载」，不把 id 摆到主视线里。
    expect(open).toHaveTextContent('标题尚未加载')
    expect(open.textContent ?? '').not.toContain('note_not_loaded')
    // id 只放在 title 属性里（调试/悬停位置）。
    expect(open.querySelector('[title*="note_not_loaded"]')).not.toBeNull()
    expect(within(open).getByRole('link', { name: '回到工作区' })).toHaveAttribute(
      'href',
      '/learning',
    )
  })

  it('separates navigation from the editor: the list is labelled and the row keeps a readable title', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' })], 1)

    renderNotes()

    // 列表区有标题 + 一句「编辑区在工作区」，不再是无标题的裸列表。
    expect(await screen.findByRole('heading', { name: '笔记列表' })).toBeInTheDocument()
    expect(screen.getByTestId('notes-navigation-note')).toHaveTextContent('工作区')

    const list = await screen.findByTestId('notes-list')
    const title = list.querySelector('p.truncate')
    expect(title?.textContent).toBe('二分查找要点')
    // 行的 id 只在 title 属性里，正文不显示。
    expect(title?.getAttribute('title')).toContain('note_1')
    expect(list.textContent ?? '').not.toContain('note_1')
  })
})

// ---------------------------------------------------------------------------
// W4-01：列表行内删除。两步确认 → 带 `expectedRevision` 走既有软删接口 →
// 服务端确认后才把行移出列表，再走同一条 `listNotes` 刷新路径。
// ---------------------------------------------------------------------------
function noteWrite(status: 'applied' | 'already_applied', item: TestNote = NOTE) {
  return {
    status,
    resourceIds: [item.id],
    revisions: { [item.id]: item.revision },
    note: item,
  }
}

describe('NotesPage 行内删除', () => {
  it('每行都有删除入口，第一次点击只进入确认，不发请求', async () => {
    readyNotes([NOTE], 1)
    renderNotes()

    const openBtn = await screen.findByRole('button', { name: '打开' })
    const deleteEntry = screen.getByTestId('notes-delete-note_1')
    expect(openBtn.className).not.toContain('border-[var(--border)]')
    expect(deleteEntry.className).toContain('text-[var(--error-text)]')
    expect(deleteEntry.className).not.toContain('border-[var(--border)]')
    expect(deleteEntry.className).toContain('opacity-0')
    expect(deleteEntry.className).toContain('group-hover:opacity-100')
    expect(deleteEntry.className).toContain('group-focus-within:opacity-100')

    fireEvent.click(deleteEntry)

    // 「不能一点就删」：确认前一个请求都不发，行也还在，并出现危险态确认与提示。
    expect(deleteNoteMock).not.toHaveBeenCalled()
    expect(screen.getByTestId('notes-delete-prompt-note_1')).toHaveTextContent('确认移除？')
    const confirmBtn = screen.getByTestId('notes-delete-confirm-note_1')
    expect(confirmBtn).toHaveTextContent('确认删除')
    expect(confirmBtn.className).toContain('bg-[var(--error-bg)]')
    expect(confirmBtn.className).toContain('border-[var(--error-border)]')
    expect(confirmBtn.className).toContain('text-[var(--error-text)]')
    expect(screen.getByTestId('notes-delete-cancel-note_1')).toBeInTheDocument()
    expect(screen.getByTestId('notes-list')).toHaveTextContent('二分查找要点')
  })

  it('确认后带 expectedRevision 走既有软删接口，行消失并走同一条列表刷新路径', async () => {
    readyNotes(
      [note({ id: 'note_1', title: '二分查找要点', revision: 4 }), note({ id: 'note_2', title: '区间减半', revision: 2 })],
      2,
    )
    deleteNoteMock.mockResolvedValue(noteWrite('applied', note({ id: 'note_1', revision: 4 })))
    renderNotes()

    fireEvent.click(await screen.findByTestId('notes-delete-note_1'))
    // 刷新时后端已经只剩另一篇：这是同一条 `listNotes` 路径读到的事实。
    readyNotes([note({ id: 'note_2', title: '区间减半', revision: 2 })], 1)
    fireEvent.click(screen.getByTestId('notes-delete-confirm-note_1'))

    await waitFor(() => expect(deleteNoteMock).toHaveBeenCalledWith('note_1', { expectedRevision: 4 }))
    // 删除后重新取数走的就是首屏那个 effect（同一个 `listNotes`），没有第二套状态层。
    await waitFor(() => expect(listNotesMock).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getByTestId('notes-list')).not.toHaveTextContent('二分查找要点'))
    expect(screen.getByTestId('notes-list')).toHaveTextContent('区间减半')
  })

  it('already_applied 是同一结果的重放，按成功处理且不显示删除失败', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' }), note({ id: 'note_2', title: '区间减半' })], 2)
    deleteNoteMock.mockResolvedValue(noteWrite('already_applied'))
    renderNotes()

    fireEvent.click(await screen.findByTestId('notes-delete-note_1'))
    fireEvent.click(screen.getByTestId('notes-delete-confirm-note_1'))

    await waitFor(() => expect(screen.getByTestId('notes-list')).not.toHaveTextContent('二分查找要点'))
    expect(screen.queryByTestId('notes-delete-error-note_1')).toBeNull()
    expect(screen.queryByText(/删除失败/)).toBeNull()
  })

  it('删除失败时行保留，给出可读原因与重试；重试成功后才移除', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' }), note({ id: 'note_2', title: '区间减半' })], 2)
    deleteNoteMock.mockRejectedValueOnce(
      new NotesApiError('REVISION_CONFLICT', '笔记已在别处更新，请保留本地草稿并重新读取。', 409, {
        noteId: 'note_1',
        currentRevision: 5,
      }),
    )
    renderNotes()

    fireEvent.click(await screen.findByTestId('notes-delete-note_1'))
    fireEvent.click(screen.getByTestId('notes-delete-confirm-note_1'))

    const alert = await screen.findByTestId('notes-delete-error-note_1')
    expect(alert).toHaveTextContent('删除失败')
    // 冻结错误码一起给出：用户看到的不是一句无从下手的“失败了”。
    expect(alert).toHaveTextContent('REVISION_CONFLICT')
    // 失败不做乐观移除：行还在，列表也没有重取。
    expect(screen.getByTestId('notes-list')).toHaveTextContent('二分查找要点')
    expect(deleteNoteMock).toHaveBeenCalledTimes(1)
    expect(listNotesMock).toHaveBeenCalledTimes(1)

    // 同一位置变成「重试」，不必重新回到两步确认。
    expect(screen.getByTestId('notes-delete-confirm-note_1')).toHaveTextContent('重试')
    deleteNoteMock.mockResolvedValue(noteWrite('applied'))
    fireEvent.click(screen.getByTestId('notes-delete-confirm-note_1'))

    await waitFor(() => expect(deleteNoteMock).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getByTestId('notes-list')).not.toHaveTextContent('二分查找要点'))
    expect(screen.queryByTestId('notes-delete-error-note_1')).toBeNull()
  })

  it('确认与取消都能用键盘完成，焦点落在可预期位置', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' }), note({ id: 'note_2', title: '区间减半' })], 2)
    deleteNoteMock.mockResolvedValue(noteWrite('applied'))
    renderNotes()

    const entry = await screen.findByTestId('notes-delete-note_1')
    entry.focus()
    expect(entry).toHaveFocus()

    // 键盘激活入口（浏览器的 Enter/空格最终也是 click）。
    fireEvent.click(entry)
    const confirm = screen.getByTestId('notes-delete-confirm-note_1')
    await waitFor(() => expect(confirm).toHaveFocus())

    // 取消把焦点送回该行的删除入口，而不是掉到 body 上。
    fireEvent.click(screen.getByTestId('notes-delete-cancel-note_1'))
    await waitFor(() => expect(screen.getByTestId('notes-delete-note_1')).toHaveFocus())
    expect(deleteNoteMock).not.toHaveBeenCalled()

    // 确认删除后被点的按钮已经不存在：焦点回到列表（可预期的落点）。
    readyNotes([note({ id: 'note_2', title: '区间减半' })], 1)
    fireEvent.click(screen.getByTestId('notes-delete-note_1'))
    fireEvent.click(await screen.findByTestId('notes-delete-confirm-note_1'))
    await waitFor(() => expect(screen.getByTestId('notes-list')).toHaveFocus())
    expect(screen.getByTestId('notes-list')).not.toHaveTextContent('二分查找要点')
  })
})

// ---------------------------------------------------------------------------
// #1184：粘贴保存与两个动作在笔记区高频位置；按记录编号关联留在「更多」折叠。
// ---------------------------------------------------------------------------
describe('NotesPage external capture entry', () => {
  it('keeps paste-and-save above the list and the record-id linking inside 更多', async () => {
    renderNotes()

    const capture = await screen.findByTestId('notes-external-capture')
    expect(capture.closest('details')).toBeNull()
    expect(within(capture).getByTestId('external-learning-save')).toHaveTextContent('保存原文')
    expect(within(capture).getByTestId('external-learning-save-note')).toHaveTextContent('保存为笔记')

    const manual = screen.getByTestId('create-linked-note-section')
    const fold = manual.closest('details')
    expect(fold).not.toBeNull()
    expect(fold).not.toHaveAttribute('open')
    expect(screen.getByText('更多：关联其他来源记录')).toBeInTheDocument()
    expect(screen.getByTestId('linked-note-record-id-input')).toBeInTheDocument()
  })
})

describe('NotesPage thread pitfall attribution (#1217)', () => {
  it('shows thread badge, clean snippet, source filters, and link back to study thread', async () => {
    readyNotes(
      [
        note({
          id: 'note_standalone',
          title: '独立学习笔记',
          bodyMarkdown: '# 标题\n\n这是独立笔记的正文摘要。',
          studyThread: null,
        }),
        note({
          id: 'note_thread',
          title: '反向传播与链式法则',
          bodyMarkdown: '# 链式法则\n出处：原文第 2 页\n\n- 残差连接提供直达梯度通道',
          studyThread: { id: 'thread-bp-1', title: '反向传播直观理解' },
        }),
      ],
      2,
    )

    renderNotes()

    expect(await screen.findByTestId('notes-thread-badge-note_thread')).toHaveTextContent(
      '线程笔记 · 反向传播直观理解',
    )
    expect(screen.getByTestId('notes-snippet-note_thread')).toHaveTextContent(
      '残差连接提供直达梯度通道',
    )
    expect(screen.getByTestId('notes-snippet-note_standalone')).toHaveTextContent(
      '这是独立笔记的正文摘要。',
    )
    expect(screen.getByTestId('notes-open-thread-note_thread')).toHaveAttribute(
      'href',
      '/threads/thread-bp-1',
    )

    fireEvent.click(screen.getByTestId('notes-source-filter-thread'))
    expect(screen.getByTestId('notes-list')).toHaveTextContent('反向传播与链式法则')
    expect(screen.getByTestId('notes-list')).not.toHaveTextContent('独立学习笔记')

    fireEvent.click(screen.getByTestId('notes-source-filter-standalone'))
    expect(screen.getByTestId('notes-list')).toHaveTextContent('独立学习笔记')
    expect(screen.getByTestId('notes-list')).not.toHaveTextContent('反向传播与链式法则')
  })
})
