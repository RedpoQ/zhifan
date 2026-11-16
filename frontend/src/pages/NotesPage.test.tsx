import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { listGoals } from '@/lib/clients/goals'
import { createNote, listNotes, searchNotes } from '@/lib/clients/notes'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import { NotesPage } from './NotesPage'

vi.mock('@/lib/clients/notes', () => ({
  listNotes: vi.fn(),
  createNote: vi.fn(),
  searchNotes: vi.fn(),
}))
vi.mock('@/lib/clients/goals', () => ({ listGoals: vi.fn() }))

const listNotesMock = vi.mocked(listNotes)
const createNoteMock = vi.mocked(createNote)
const searchNotesMock = vi.mocked(searchNotes)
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

    // 页面动作里只有一个实心主按钮。排除两类本来就不属于“页面动作”的控件：
    // 页签是 `aria-pressed` 分段控件（视图状态），搜索提交是搜索框自己的提交键。
    const actions = primaryControls(container).filter(
      (element) =>
        element.closest('[role="group"]') === null &&
        element.closest('[data-testid="note-search"]') === null,
    )
    expect(actions).toHaveLength(1)
    expect(actions[0]).toBe(newNote[0])

    // 空状态本身只留次级动作，不再与页头抢主按钮。
    const empty = screen.getByTestId('notes-empty')
    expect(primaryControls(empty as HTMLElement)).toHaveLength(0)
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
  it('names the notes that are already open in the workspace instead of showing internal ids', async () => {
    readyNotes([note({ id: 'note_1', title: '二分查找要点' })], 1)
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 4 })
    workspaceStore.openTab({ kind: 'note', id: 'note_not_loaded', revision: 1 })

    renderNotes()

    const open = await screen.findByTestId('notes-open-tabs')
    expect(open).toHaveTextContent('二分查找要点')
    // 标题还没加载到时说明「还没加载」，不把 id 摆到主视线里。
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
