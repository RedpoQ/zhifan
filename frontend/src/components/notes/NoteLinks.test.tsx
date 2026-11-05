/**
 * NoteLinks：出链 / 反链 / 未解析 / 重名 / 断链提示。
 *
 * 数据走真实 client + transport（`fetch` 用替身），因此请求路径是实际形状。
 * 断言的重点是 A17 与断链语义：重名只给候选、未解析不给跳转、目标已删除不给跳转。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { NoteLinks } from './NoteLinks'

const NOTE_ID = 'note-source'

type Call = { url: URL }

type Reply = { status?: number; body: unknown }

function stubApi(links: Reply, backlinks: Reply): Call[] {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input))
    calls.push({ url })
    const reply = url.pathname.endsWith('/backlinks') ? backlinks : links
    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

function link(overrides: Record<string, unknown> = {}) {
  return {
    label: '目标笔记',
    status: 'resolved',
    targetNoteId: 'note-target',
    targetTitle: '目标笔记',
    targetRevision: 3,
    sourceRevision: 2,
    candidates: [],
    hint: '',
    ...overrides,
  }
}

const EMPTY_BACKLINKS = { items: [], total: 0 }

afterEach(() => {
  vi.unstubAllGlobals()
})

it('读取出链与反链，并允许打开已解析的目标', async () => {
  const calls = stubApi(
    { body: { items: [link()], total: 1, revision: 2 } },
    {
      body: {
        items: [
          {
            sourceNoteId: 'note-a',
            sourceTitle: '来源一',
            sourceRevision: 4,
            label: '这篇笔记',
            updatedAt: '2026-11-05T09:00:00+00:00',
          },
        ],
        total: 1,
      },
    },
  )
  const opened: string[] = []
  render(<NoteLinks noteId={NOTE_ID} onOpen={(id, revision) => opened.push(`${id}@${revision}`)} />)

  const list = await screen.findByTestId('note-links-list')
  expect(list).toHaveTextContent('目标笔记')
  expect(screen.getByTestId('note-link-status-目标笔记')).toHaveTextContent('已解析')

  fireEvent.click(screen.getByTestId('note-link-open-目标笔记'))
  expect(opened).toEqual(['note-target@3'])

  fireEvent.click(await screen.findByTestId('note-backlink-note-a'))
  expect(opened).toEqual(['note-target@3', 'note-a@4'])

  expect(calls.map((call) => call.url.pathname).sort()).toEqual([
    `/api/notes/${NOTE_ID}/backlinks`,
    `/api/notes/${NOTE_ID}/links`,
  ])
})

it('重名只给候选，不提供“连到第一条”的动作', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: '同名',
            status: 'ambiguous',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: '有多篇同名笔记，链接未自动选择；请写明完整标题，或先查看候选。',
            candidates: [
              { id: 'note-dup-1', title: '同名' },
              { id: 'note-dup-2', title: '同名' },
            ],
          }),
        ],
        total: 1,
        revision: 1,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  const opened: string[] = []
  render(<NoteLinks noteId={NOTE_ID} onOpen={(id) => opened.push(id)} />)

  expect(await screen.findByTestId('note-link-status-同名')).toHaveTextContent('名称重复')
  expect(screen.getByTestId('note-link-hint-同名')).toHaveTextContent('未自动选择')
  // 没有“打开目标”的入口：没有目标。
  expect(screen.queryByTestId('note-link-open-同名')).toBeNull()

  fireEvent.click(screen.getByTestId('note-link-candidate-note-dup-2'))
  expect(opened).toEqual(['note-dup-2'])
})

it('未解析链接只显示提示，不可跳转', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: '还没写',
            status: 'unresolved',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: '还没有同名笔记；保存不会自动创建，链接保持未解析。',
          }),
        ],
        total: 1,
        revision: 1,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  const opened: string[] = []
  render(<NoteLinks noteId={NOTE_ID} onOpen={(id) => opened.push(id)} />)

  expect(await screen.findByTestId('note-link-status-还没写')).toHaveTextContent('未解析')
  expect(screen.getByTestId('note-link-hint-还没写')).toHaveTextContent('不会自动创建')
  expect(screen.queryByTestId('note-link-open-还没写')).toBeNull()
  expect(opened).toEqual([])
})

it('目标已删除时显示断链提示，且不提供跳转', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: '要删的',
            status: 'deleted',
            targetNoteId: 'note-gone',
            targetTitle: '要删的',
            hint: '目标笔记已删除，链接已断。',
          }),
        ],
        total: 1,
        revision: 1,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  const opened: string[] = []
  render(<NoteLinks noteId={NOTE_ID} onOpen={(id) => opened.push(id)} />)

  expect(await screen.findByTestId('note-link-status-要删的')).toHaveTextContent('目标已删除')
  expect(screen.getByTestId('note-link-hint-要删的')).toHaveTextContent('链接已断')
  // 断链保留目标 id 用于诊断，但不把用户送进一篇已删除笔记。
  expect(screen.queryByTestId('note-link-open-要删的')).toBeNull()
  expect(opened).toEqual([])
})

it('改名后的链接仍然可打开，并给出改名提示', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: '旧标题',
            targetTitle: '新标题',
            targetRevision: 7,
            hint: '目标已改名为「新标题」，链接仍然有效。',
          }),
        ],
        total: 1,
        revision: 3,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  const opened: string[] = []
  render(<NoteLinks noteId={NOTE_ID} onOpen={(id, revision) => opened.push(`${id}@${revision}`)} />)

  expect(await screen.findByTestId('note-link-hint-旧标题')).toHaveTextContent('已改名')
  fireEvent.click(screen.getByTestId('note-link-open-旧标题'))
  expect(opened).toEqual(['note-target@7'])
})

it('没有链接时给出两个空状态，而不是空白', async () => {
  stubApi(
    { body: { items: [], total: 0, revision: 1 } },
    { body: EMPTY_BACKLINKS },
  )
  render(<NoteLinks noteId={NOTE_ID} />)

  expect(await screen.findByTestId('note-links-empty')).toHaveTextContent('还没有 [[链接]]')
  expect(screen.getByTestId('note-backlinks-empty')).toHaveTextContent('还没有笔记链接到这里')
})

it('读取失败给出错误与重试，不伪装成“没有链接”', async () => {
  let attempt = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input))
    attempt += 1
    if (attempt <= 2) {
      return new Response(
        JSON.stringify({ detail: { code: 'MIGRATION_REQUIRED', message: '数据库尚未初始化。' } }),
        { status: 503, headers: { 'Content-Type': 'application/json' } },
      )
    }
    const body = url.pathname.endsWith('/backlinks')
      ? EMPTY_BACKLINKS
      : { items: [link()], total: 1, revision: 1 }
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fetchMock)

  render(<NoteLinks noteId={NOTE_ID} />)

  const error = await screen.findByTestId('note-links-error')
  expect(error).toHaveTextContent('数据库尚未初始化')
  expect(screen.queryByTestId('note-links-empty')).toBeNull()

  fireEvent.click(screen.getByText('重试'))
  await waitFor(async () => expect(await screen.findByTestId('note-links-list')).toBeInTheDocument())
})
