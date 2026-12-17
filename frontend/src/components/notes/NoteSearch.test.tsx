/**
 * NoteSearch：全文搜索的三种状态与分页。
 *
 * 数据走真实 client + transport（`fetch` 用替身），因此查询参数是实际形状。
 * 重点断言：空结果不是错误、请求失败不被伪装成“没有匹配”、短查询明确说明走了子串路径。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { NoteSearch } from './NoteSearch'

/** 查询词与命中标题是数据（进 URL、进结果行），不是界面文案。 */
const QUERY = '区间减半'
const SHORT_QUERY = '区间'
const MISSING_QUERY = '完全不存在的词'
const HIT_TITLE = '二分查找'

/** 保留的文案（唯一来源）：模式提示、空态关键句、错误原文。 */
const COPY = {
  minChars: '至少三个字符',
  migrationRequired: '数据库尚未初始化',
}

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
  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: QUERY } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)

  const results = await screen.findByTestId('note-search-results')
  expect(results).toHaveTextContent(HIT_TITLE)
  expect(results).toHaveTextContent(QUERY)
  expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–2 / 2')

  const call = calls[0]
  expect(call.url.pathname).toBe('/api/notes/search')
  expect(call.url.searchParams.get('q')).toBe(QUERY)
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

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: SHORT_QUERY } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)

  expect(await screen.findByTestId('note-search-mode')).toHaveTextContent(COPY.minChars)
})

it('没有匹配是空状态，不是错误', async () => {
  stubApi(() => ({ body: { items: [], total: 0, limit: 10, offset: 0, mode: 'fts' } }))
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: MISSING_QUERY } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)

  expect(await screen.findByTestId('note-search-empty')).toHaveTextContent(MISSING_QUERY)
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
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)

  const error = await screen.findByTestId('note-search-error')
  expect(error).toHaveTextContent(COPY.migrationRequired)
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

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: SHORT_QUERY } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)
  await screen.findByTestId('note-search-results')

  expect(screen.getByTestId('note-search-prev')).toBeDisabled()
  expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–1 / 3')

  fireEvent.click(screen.getByTestId('note-search-next'))
  await waitFor(() => expect(screen.getByTestId('note-search-count')).toHaveTextContent('2–2 / 3'))
  expect(calls.at(-1)?.url.searchParams.get('offset')).toBe('1')
  expect(calls.at(-1)?.url.searchParams.get('q')).toBe(SHORT_QUERY)

  fireEvent.click(screen.getByTestId('note-search-prev'))
  await waitFor(() => expect(screen.getByTestId('note-search-count')).toHaveTextContent('1–1 / 3'))
  expect(calls.at(-1)?.url.searchParams.get('offset')).toBe('0')
})

it('点击结果把命中项交给宿主打开', async () => {
  stubApi(() => ({ body: { items: [hit('note-1')], total: 1, limit: 10, offset: 0, mode: 'fts' } }))
  const opened: string[] = []
  render(<NoteSearch onOpen={(item) => opened.push(`${item.id}@${item.revision}`)} />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区间减半' } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)
  fireEvent.click(await screen.findByTestId('note-search-hit-note-1'))

  expect(opened).toEqual(['note-1@2'])
})

it('空白查询回到未搜索状态，不发请求', async () => {
  const calls = stubApi(() => ({ body: { items: [], total: 0, limit: 10, offset: 0, mode: 'fts' } }))
  render(<NoteSearch />)

  fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '   ' } })
  const submitBtn = screen.getByTestId('note-search-submit')
  expect(submitBtn.className).not.toContain('bg-[var(--primary)]')
  expect(submitBtn.className).toContain('border-[var(--border)]')
  fireEvent.click(submitBtn)

  expect(screen.getByTestId('note-search-idle')).toBeInTheDocument()
  expect(calls).toHaveLength(0)
})

it('输入关键词 200ms 后自动实时搜索，不必按回车，清空后回到初始态 (P2-3)', async () => {
  vi.useFakeTimers()
  try {
    const calls = stubApi(() => ({
      body: { items: [hit('note-1')], total: 1, limit: 10, offset: 0, mode: 'fts' },
    }))
    render(<NoteSearch />)

    fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '区' } })
    await vi.advanceTimersByTimeAsync(100)
    expect(calls).toHaveLength(0)

    fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: QUERY } })
    await vi.advanceTimersByTimeAsync(199)
    expect(calls).toHaveLength(0)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(calls).toHaveLength(1)
    expect(calls[0].url.searchParams.get('q')).toBe(QUERY)
    expect(screen.getByTestId('note-search-results')).toHaveTextContent(HIT_TITLE)

    fireEvent.change(screen.getByTestId('note-search-input'), { target: { value: '' } })
    expect(screen.getByTestId('note-search-idle')).toBeInTheDocument()
    expect(screen.queryByTestId('note-search-results')).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})
