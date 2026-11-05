/**
 * NoteSearch：全文搜索的三种状态与分页。
 *
 * 数据走真实 client + transport（`fetch` 用替身），因此查询参数是实际形状。
 * 重点断言：空结果不是错误、请求失败不被伪装成“没有匹配”、短查询明确说明走了子串路径。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { NoteSearch } from './NoteSearch'

type Call = { url: URL; method: string }

type Reply = { status?: number; body: unknown }

function stubApi(reply: (url: URL) => Reply): Call[] {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input))
    calls.push({ url, method: (init?.method ?? 'GET').toUpperCase() })
    const response = reply(url)
    return new Response(JSON.stringify(response.body), {
      status: response.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

function hit(id: string, title = '二分查找') {
  return {
    id,
    revision: 2,
    title,
    excerpt: '…每次把区间减半…',
    folderId: null,
    updatedAt: '2026-11-05T09:00:00+00:00',
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

it('提交查询后按 FTS 结果渲染标题与片段', async () => {
  const calls = stubApi(() => ({
    body: {
      items: [hit('note-1'), hit('note-2', '区间减半')],
      total: 2,
      limit: 10,
      offset: 0,
      mode: 'fts',
    },
  }))
  render(<NoteSearch />)

  expect(screen.getByTestId('note-search-idle')).toBeInTheDocument()
  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间减半' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))

  const results = await screen.findByTestId('note-search-results')
  expect(results).toHaveTextContent('二分查找')
  expect(results).toHaveTextContent('区间减半')
  expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–2 / 2')

  const call = calls[0]
  expect(call.url.pathname).toBe('/api/notes/search')
  expect(call.url.searchParams.get('q')).toBe('区间减半')
  expect(call.url.searchParams.get('limit')).toBe('10')
  expect(call.url.searchParams.get('offset')).toBe('0')
  // FTS 结果不显示短查询提示。
  expect(screen.queryByTestId('note-search-mode')).toBeNull()
})

it('短查询明确显示子串匹配模式', async () => {
  stubApi(() => ({
    body: { items: [hit('note-1')], total: 1, limit: 10, offset: 0, mode: 'substring' },
  }))
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))

  expect(await screen.findByTestId('note-search-mode')).toHaveTextContent('至少三个字符')
})

it('没有匹配是空状态，不是错误', async () => {
  stubApi(() => ({ body: { items: [], total: 0, limit: 10, offset: 0, mode: 'fts' } }))
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '完全不存在的词' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))

  expect(await screen.findByTestId('note-search-empty')).toHaveTextContent('没有匹配「完全不存在的词」的笔记')
  expect(screen.queryByTestId('note-search-error')).toBeNull()
  expect(screen.queryByTestId('note-search-results')).toBeNull()
})

it('请求失败显示错误与重试，不伪装成空结果', async () => {
  let attempt = 0
  stubApi(() => {
    attempt += 1
    if (attempt === 1) {
      return { status: 503, body: { detail: { code: 'MIGRATION_REQUIRED', message: '数据库尚未初始化。' } } }
    }
    return { body: { items: [hit('note-1')], total: 1, limit: 10, offset: 0, mode: 'fts' } }
  })
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间减半' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))

  const error = await screen.findByTestId('note-search-error')
  expect(error).toHaveTextContent('数据库尚未初始化')
  expect(screen.queryByTestId('note-search-empty')).toBeNull()

  fireEvent.click(screen.getByTestId('note-search-retry'))
  expect(await screen.findByTestId('note-search-results')).toBeInTheDocument()
})

it('分页按钮按 offset 前进后退，并保留查询词', async () => {
  const calls = stubApi((url) => {
    const offset = Number(url.searchParams.get('offset') ?? '0')
    return {
      body: {
        items: [hit(offset === 0 ? 'note-1' : 'note-3')],
        total: 3,
        limit: 1,
        offset,
        mode: 'fts',
      },
    }
  })
  render(<NoteSearch pageSize={1} />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))
  await screen.findByTestId('note-search-results')

  expect(screen.getByTestId('note-search-prev')).toBeDisabled()
  expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–1 / 3')

  fireEvent.click(screen.getByTestId('note-search-next'))
  await waitFor(() => expect(screen.getByTestId('note-search-count')).toHaveTextContent('2–2 / 3'))
  expect(calls.at(-1)?.url.searchParams.get('offset')).toBe('1')
  expect(calls.at(-1)?.url.searchParams.get('q')).toBe('区间')

  fireEvent.click(screen.getByTestId('note-search-prev'))
  await waitFor(() => expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–1 / 3'))
  expect(calls.at(-1)?.url.searchParams.get('offset')).toBe('0')
})

it('点击结果把命中项交给宿主打开', async () => {
  stubApi(() => ({ body: { items: [hit('note-1')], total: 1, limit: 10, offset: 0, mode: 'fts' } }))
  const opened: string[] = []
  render(<NoteSearch onOpen={(item) => opened.push(`${item.id}@${item.revision}`)} />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间减半' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))
  fireEvent.click(await screen.findByTestId('note-search-hit-note-1'))

  expect(opened).toEqual(['note-1@2'])
})

it('空白查询回到未搜索状态，不发请求', async () => {
  const calls = stubApi(() => ({ body: { items: [], total: 0, limit: 10, offset: 0, mode: 'fts' } }))
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '   ' } })
  fireEvent.click(screen.getByTestId('note-search-submit'))

  expect(screen.getByTestId('note-search-idle')).toBeInTheDocument()
  expect(calls).toHaveLength(0)
})
