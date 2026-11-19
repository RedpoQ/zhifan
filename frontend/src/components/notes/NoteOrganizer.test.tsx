/**
 * NoteOrganizer：文件夹 / 标签 / 目标关联。
 *
 * `fetch` 用替身、真实 client 与 transport 不变，所以请求路径与 JSON body 都是实际
 * 形状。断言的重点是「组织操作不碰正文与 revision」，以及“未整理”始终是空 folderId
 * 而不是一个真文件夹。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { NoteOrganizer } from './NoteOrganizer'

type Call = { method: string; url: string; body: unknown }

type Reply = { status?: number; body: unknown }

type Routes = {
  note: () => Reply
  folders?: () => Reply
  tags?: () => Reply
  goals?: () => Reply
  move?: (call: Call) => Reply
  tagSet?: (call: Call) => Reply
  goalSet?: (call: Call) => Reply
}

const NOTE = {
  id: 'note-1',
  title: '二分查找',
  bodyMarkdown: '每次把区间减半',
  revision: 2,
  createdAt: '2026-11-05T08:00:00+00:00',
  updatedAt: '2026-11-05T09:00:00+00:00',
  deletedAt: null,
  folderId: null as string | null,
  tags: [] as { id: string; name: string }[],
  goalIds: [] as string[],
}

function stubApi(routes: Routes): Call[] {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const url = String(input)
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
    const call: Call = { method, url, body }
    calls.push(call)

    let reply: Reply | undefined
    if (url.endsWith('/api/notes/note-1/folder')) reply = routes.move?.(call)
    else if (url.endsWith('/api/notes/note-1/tags')) reply = routes.tagSet?.(call)
    else if (url.endsWith('/api/notes/note-1/goals')) reply = routes.goalSet?.(call)
    else if (url.endsWith('/api/notes/note-1')) reply = routes.note()
    else if (url.endsWith('/api/notes/folders')) reply = routes.folders?.()
    else if (url.endsWith('/api/notes/tags')) reply = routes.tags?.()
    else if (url.endsWith('/api/goals')) reply = routes.goals?.()
    if (!reply) reply = { status: 500, body: { detail: { code: 'UNEXPECTED', message: '未预期的请求' } } }

    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

const FOLDERS = {
  items: [
    {
      id: 'folder-algo',
      name: '算法',
      parentId: null,
      createdAt: 't',
      updatedAt: 't',
      deletedAt: null,
      noteCount: 3,
    },
  ],
  unfiledCount: 7,
}

const TAGS = {
  items: [
    { id: 'tag-a', name: '复习', createdAt: 't', noteCount: 2 },
    { id: 'tag-b', name: '重点', createdAt: 't', noteCount: 1 },
  ],
}

function goalSummary(id: string, name: string) {
  return {
    id,
    createdAt: 't',
    intentStatus: 'current',
    name,
    shortName: null,
    goalKind: 'exam',
    deadline: null,
    weeklyBudgetMinutes: null,
    intentVersionNo: 1,
    lifecycleStatus: 'active',
    planRevisionNo: null,
  }
}

beforeEach(() => {
  NOTE.folderId = null
  NOTE.tags = []
  NOTE.goalIds = []
})

afterEach(() => {
  vi.unstubAllGlobals()
})

/** 目标标题是 fixture 数据；错误原文只在这里写一次。 */
const GOAL_TITLE = '通过考试'
const COPY = { missingNote: '笔记不存在' }

it('把“未整理”渲染成空 folderId，并显示各类计数', async () => {
  stubApi({ note: () => ({ body: { ...NOTE } }), folders: () => ({ body: FOLDERS }), tags: () => ({ body: TAGS }) })
  render(<NoteOrganizer noteId="note-1" />)

  const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
  expect(select.value).toBe('')
  // 选项文案是数据拼出来的：断言未整理计数与第一个文件夹名（来自 fixture）。
  expect(select.options[0].textContent).toContain(String(FOLDERS.unfiledCount))
  expect(select.options[1].textContent).toContain(FOLDERS.items[0]!.name)
  // 没有标签、没有目标时也给出说明，而不是空白区域。
  expect(screen.queryByTestId('note-tags-empty')).toBeNull()
  expect(screen.getByTestId('note-tag-tag-a')).toHaveAttribute('aria-pressed', 'false')
})

it('移动到文件夹只发 folderId，不上送 revision', async () => {
  const calls = stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    move: ({ body }) => ({ body: { ...NOTE, folderId: (body as { folderId: string }).folderId } }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
  fireEvent.change(select, { target: { value: 'folder-algo' } })

  await waitFor(() => expect((screen.getByTestId('note-folder-select') as HTMLSelectElement).value).toBe('folder-algo'))
  const move = calls.find((call) => call.method === 'PUT')
  expect(move?.url).toBe('http://127.0.0.1:8010/api/notes/note-1/folder')
  expect(move?.body).toEqual({ folderId: 'folder-algo' })
  expect(screen.getByTestId('note-organizer-status')).toHaveAttribute('data-state', 'saved')
})

it('可以移回未整理，发送 folderId: null', async () => {
  NOTE.folderId = 'folder-algo'
  const calls = stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    move: () => ({ body: { ...NOTE, folderId: null } }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
  expect(select.value).toBe('folder-algo')
  fireEvent.change(select, { target: { value: '' } })

  await waitFor(() => expect((screen.getByTestId('note-folder-select') as HTMLSelectElement).value).toBe(''))
  expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({ folderId: null })
})

it('标签是集合语义：切换后发送完整集合', async () => {
  NOTE.tags = [{ id: 'tag-a', name: '复习' }]
  const calls = stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    tagSet: ({ body }) => ({
      body: {
        ...NOTE,
        tags: (body as { tagIds: string[] }).tagIds.map((id) => ({ id, name: id === 'tag-a' ? '复习' : '重点' })),
      },
    }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  const first = await screen.findByTestId('note-tag-tag-a')
  expect(first).toHaveAttribute('aria-pressed', 'true')

  fireEvent.click(screen.getByTestId('note-tag-tag-b'))

  await waitFor(() => expect(screen.getByTestId('note-tag-tag-b')).toHaveAttribute('aria-pressed', 'true'))
  const put = calls.find((call) => call.method === 'PUT')
  expect(put?.url).toBe('http://127.0.0.1:8010/api/notes/note-1/tags')
  expect((put?.body as { tagIds: string[] }).tagIds.sort()).toEqual(['tag-a', 'tag-b'])
})

it('目标关联可以有两个目标，界面上仍是同一篇笔记', async () => {
  const calls = stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    goalSet: ({ body }) => ({ body: { ...NOTE, goalIds: (body as { goalIds: string[] }).goalIds } }),
  })
  render(
    <NoteOrganizer
      noteId="note-1"
      goals={[
        { id: 'goal-1', title: '通过考试' },
        { id: 'goal-2', title: '理解原理' },
      ]}
    />,
  )

  fireEvent.click(await screen.findByTestId('note-goal-goal-1'))
  await waitFor(() => expect(screen.getByTestId('note-goal-goal-1')).toHaveAttribute('aria-pressed', 'true'))
  fireEvent.click(screen.getByTestId('note-goal-goal-2'))

  await waitFor(() => expect(screen.getByTestId('note-goal-goal-2')).toHaveAttribute('aria-pressed', 'true'))
  const puts = calls.filter((call) => call.method === 'PUT')
  expect(puts).toHaveLength(2)
  expect(puts[1]?.url).toBe('http://127.0.0.1:8010/api/notes/note-1/goals')
  expect((puts[1]?.body as { goalIds: string[] }).goalIds.sort()).toEqual(['goal-1', 'goal-2'])
  expect(screen.getByTestId('note-organizer')).toHaveAttribute('data-note-id', 'note-1')
})

it('默认从 goals client 取目标列表并渲染关联入口', async () => {
  stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    goals: () => ({ body: { goals: [goalSummary('goal-1', GOAL_TITLE)], total: 1 } }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  expect(await screen.findByTestId('note-goal-goal-1')).toHaveTextContent(GOAL_TITLE)
})

it('目标列表取不到时只隐藏目标区，不让整个组织面板失败', async () => {
  stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    goals: () => ({ status: 503, body: { detail: { code: 'MIGRATION_REQUIRED', message: '不可用' } } }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  await screen.findByTestId('note-folder-select')
  // 目标区整块不渲染：没有目标按钮（标题文案随之消失）。
  expect(screen.queryAllByTestId(/^note-goal-/)).toHaveLength(0)
  expect(screen.queryByTestId('note-organizer-error')).toBeNull()
})

it('组织写入失败时保留原状态并给出错误码', async () => {
  NOTE.folderId = 'folder-algo'
  stubApi({
    note: () => ({ body: { ...NOTE } }),
    folders: () => ({ body: FOLDERS }),
    tags: () => ({ body: TAGS }),
    move: () => ({
      status: 404,
      body: { detail: { code: 'RESOURCE_NOT_FOUND', message: '文件夹不存在。' } },
    }),
  })
  render(<NoteOrganizer noteId="note-1" />)

  const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
  fireEvent.change(select, { target: { value: '' } })

  await waitFor(() =>
    expect(screen.getByTestId('note-organizer-status')).toHaveAttribute('data-state', 'failed'),
  )
  expect(screen.getByTestId('note-organizer-status')).toHaveTextContent('RESOURCE_NOT_FOUND')
  // 失败不改变已确认的服务端状态。
  expect((screen.getByTestId('note-folder-select') as HTMLSelectElement).value).toBe('folder-algo')
})

it('加载失败给出可重试的错误', async () => {
  let attempt = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    attempt += 1
    const url = String(input)
    if (url.endsWith('/api/notes/note-1') && attempt <= 3) {
      return new Response(JSON.stringify({ detail: { code: 'RESOURCE_NOT_FOUND', message: '笔记不存在。' } }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      })
    }
    const body = url.endsWith('/api/notes/folders')
      ? FOLDERS
      : url.endsWith('/api/notes/tags')
        ? TAGS
        : url.endsWith('/api/goals')
          ? { goals: [], total: 0 }
          : { ...NOTE }
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<NoteOrganizer noteId="note-1" />)

  const alert = await screen.findByTestId('note-organizer-error')
  expect(alert).toHaveTextContent(COPY.missingNote)

  fireEvent.click(alert.querySelector('button') as HTMLElement)
  expect(await screen.findByTestId('note-folder-select')).toBeInTheDocument()
})
