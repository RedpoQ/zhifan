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

/**
 * 链接标签是测试数据（`link.label`/`targetTitle` 都来自后端 payload），
 * 用 ASCII 标识，测试专用的 testid 就不会掺进中文。
 */
const TARGET_LABEL = 'target'
const DUP_LABEL = 'dup'
const FUTURE_LABEL = 'future'
const GONE_LABEL = 'gone'
const RENAMED_LABEL = 'old-title'

/** 后端给的 hint 文本（数据）：作为唯一来源用在 payload 与断言里。 */
const HINT_AMBIGUOUS = '有多篇同名笔记，链接未自动选择；请写明完整标题，或先查看候选。'
const HINT_UNRESOLVED = '还没有同名笔记；保存不会自动创建，链接保持未解析。'
const HINT_FUTURE = `保存时没有同名笔记；现在有 1 篇「${FUTURE_LABEL}」，重新保存这篇笔记后链接会指向它。`
const HINT_FUTURE_REDUCED = `保存时有多篇同名笔记（2 篇）；现在只剩 1 篇「${DUP_LABEL}」，重新保存这篇笔记后会解析到它。`
const HINT_DELETED = '目标笔记已删除，链接已断。'
const HINT_RENAMED = '目标已改名为「新标题」，链接仍然有效。'

function link(overrides: Record<string, unknown> = {}) {
  return {
    label: TARGET_LABEL,
    status: 'resolved',
    targetNoteId: 'note-target',
    targetTitle: TARGET_LABEL,
    targetRevision: 3,
    sourceRevision: 2,
    candidates: [],
    hint: '',
    ...overrides,
  }
}

/** 保留的文案（唯一来源）：两个空态关键句与迁移未完成的错误原文。 */
const COPY = {
  emptyLinks: '还没有 [[链接]]',
  emptyBacklinks: '还没有笔记链接到这里',
  migrationRequired: '数据库尚未初始化',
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
  expect(list).toHaveTextContent(TARGET_LABEL)
  // 状态是 `data-status`（后端契约里的枚举），不是徽标文案。
  expect(screen.getByTestId(`note-link-${TARGET_LABEL}`)).toHaveAttribute('data-status', 'resolved')

  fireEvent.click(screen.getByTestId(`note-link-open-${TARGET_LABEL}`))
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
            label: DUP_LABEL,
            status: 'ambiguous',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: HINT_AMBIGUOUS,
            candidates: [
              { id: 'note-dup-1', title: DUP_LABEL },
              { id: 'note-dup-2', title: DUP_LABEL },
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

  expect(await screen.findByTestId(`note-link-${DUP_LABEL}`)).toHaveAttribute('data-status', 'ambiguous')
  expect(screen.getByTestId(`note-link-hint-${DUP_LABEL}`)).toHaveTextContent(HINT_AMBIGUOUS)
  // 没有“打开目标”的入口：没有目标。
  expect(screen.queryByTestId(`note-link-open-${DUP_LABEL}`)).toBeNull()

  fireEvent.click(screen.getByTestId('note-link-candidate-note-dup-2'))
  expect(opened).toEqual(['note-dup-2'])
})

it('未解析链接只显示提示，不可跳转', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: FUTURE_LABEL,
            status: 'unresolved',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: HINT_UNRESOLVED,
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

  expect(await screen.findByTestId(`note-link-${FUTURE_LABEL}`)).toHaveAttribute('data-status', 'unresolved')
  expect(screen.getByTestId(`note-link-hint-${FUTURE_LABEL}`)).toHaveTextContent(HINT_UNRESOLVED)
  expect(screen.queryByTestId(`note-link-open-${FUTURE_LABEL}`)).toBeNull()
  expect(opened).toEqual([])
})

it('未解析链接在目标后来出现时列出“现在的同名笔记”，但仍保持未解析', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: FUTURE_LABEL,
            status: 'unresolved',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: HINT_FUTURE,
            candidates: [{ id: 'note-later', title: FUTURE_LABEL }],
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

  expect(await screen.findByTestId(`note-link-${FUTURE_LABEL}`)).toHaveAttribute('data-status', 'unresolved')
  const hint = screen.getByTestId(`note-link-hint-${FUTURE_LABEL}`)
  // 保存时的事实与当前事实都在同一条 hint 里；旧的“还没有同名笔记”版本不得出现。
  expect(hint).toHaveTextContent(HINT_FUTURE)
  expect(hint).not.toHaveTextContent(HINT_UNRESOLVED)
  // 仍然没有“目标”可点：状态冻结在保存时。
  expect(screen.queryByTestId(`note-link-open-${FUTURE_LABEL}`)).toBeNull()
  // 但可以打开“现在的同名笔记”看一眼。
  fireEvent.click(screen.getByTestId('note-link-candidate-note-later'))
  expect(opened).toEqual(['note-later'])
})

it('重名候选减少时提示与候选数量一致', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: DUP_LABEL,
            status: 'ambiguous',
            targetNoteId: null,
            targetTitle: null,
            targetRevision: null,
            hint: HINT_FUTURE_REDUCED,
            candidates: [{ id: 'note-only-left', title: DUP_LABEL }],
          }),
        ],
        total: 1,
        revision: 1,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  render(<NoteLinks noteId={NOTE_ID} />)

  const hint = await screen.findByTestId(`note-link-hint-${DUP_LABEL}`)
  expect(hint).toHaveTextContent(HINT_FUTURE_REDUCED)
  // 候选已经不是“多篇”了，重名态那条 hint 不得混进来。
  expect(hint).not.toHaveTextContent(HINT_AMBIGUOUS)
  expect(screen.getAllByTestId(/note-link-candidate-/)).toHaveLength(1)
})

it('目标已删除时显示断链提示，且不提供跳转', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: GONE_LABEL,
            status: 'deleted',
            targetNoteId: 'note-gone',
            targetTitle: GONE_LABEL,
            hint: HINT_DELETED,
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

  expect(await screen.findByTestId(`note-link-${GONE_LABEL}`)).toHaveAttribute('data-status', 'deleted')
  expect(screen.getByTestId(`note-link-hint-${GONE_LABEL}`)).toHaveTextContent(HINT_DELETED)
  // 断链保留目标 id 用于诊断，但不把用户送进一篇已删除笔记。
  expect(screen.queryByTestId(`note-link-open-${GONE_LABEL}`)).toBeNull()
  expect(opened).toEqual([])
})

it('改名后的链接仍然可打开，并给出改名提示', async () => {
  stubApi(
    {
      body: {
        items: [
          link({
            label: RENAMED_LABEL,
            targetTitle: 'new-title',
            targetRevision: 7,
            hint: HINT_RENAMED,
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

  expect(await screen.findByTestId(`note-link-hint-${RENAMED_LABEL}`)).toHaveTextContent(HINT_RENAMED)
  fireEvent.click(screen.getByTestId(`note-link-open-${RENAMED_LABEL}`))
  expect(opened).toEqual(['note-target@7'])
})

it('没有链接时给出两个空状态，而不是空白', async () => {
  stubApi(
    { body: { items: [], total: 0, revision: 1 } },
    { body: EMPTY_BACKLINKS },
  )
  render(<NoteLinks noteId={NOTE_ID} />)

  expect(await screen.findByTestId('note-links-empty')).toHaveTextContent(COPY.emptyLinks)
  expect(screen.getByTestId('note-backlinks-empty')).toHaveTextContent(COPY.emptyBacklinks)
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
  expect(error).toHaveTextContent(COPY.migrationRequired)
  expect(screen.queryByTestId('note-links-empty')).toBeNull()

  fireEvent.click(error.querySelector('button') as HTMLElement)
  await waitFor(async () => expect(await screen.findByTestId('note-links-list')).toBeInTheDocument())
})

it('快速切换 noteId 时立刻进入加载态，不闪现前一条笔记的链接且忽略过期回包', async () => {
  const resolvers: Record<string, (value: unknown) => void> = {}
  const fetchMock = vi.fn(
    (input: RequestInfo | URL) =>
      new Promise<Response>((resolve) => {
        const path = new URL(String(input)).pathname
        resolvers[path] = (body) =>
          resolve(
            new Response(JSON.stringify(body), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          )
      }),
  )
  vi.stubGlobal('fetch', fetchMock)

  const { rerender } = render(<NoteLinks noteId="note-a" />)
  expect(screen.getByTestId('note-links-loading')).toBeInTheDocument()

  // note-a 先就绪
  resolvers['/api/notes/note-a/links']?.({
    items: [link({ label: 'alpha-only', targetNoteId: 'note-alpha' })],
    total: 1,
    revision: 1,
  })
  resolvers['/api/notes/note-a/backlinks']?.(EMPTY_BACKLINKS)
  expect(await screen.findByTestId('note-link-alpha-only')).toBeInTheDocument()

  // 切到 note-b：必须立刻清空 note-a 的旧链接并显示 loading；随后慢到的 note-a 第二次也不得污染 note-b
  rerender(<NoteLinks noteId="note-b" />)
  expect(screen.getByTestId('note-links-loading')).toBeInTheDocument()
  expect(screen.queryByTestId('note-link-alpha-only')).not.toBeInTheDocument()

  // 再切到 note-c，故意让 note-b 响应晚于 note-c 到达
  rerender(<NoteLinks noteId="note-c" />)
  expect(screen.getByTestId('note-links-loading')).toBeInTheDocument()

  resolvers['/api/notes/note-c/links']?.({
    items: [link({ label: 'charlie-target', targetNoteId: 'note-charlie' })],
    total: 1,
    revision: 1,
  })
  resolvers['/api/notes/note-c/backlinks']?.(EMPTY_BACKLINKS)
  expect(await screen.findByTestId('note-link-charlie-target')).toBeInTheDocument()

  // 迟到的 note-b 回包不能顶掉 note-c
  resolvers['/api/notes/note-b/links']?.({
    items: [link({ label: 'beta-stale', targetNoteId: 'note-beta' })],
    total: 1,
    revision: 1,
  })
  resolvers['/api/notes/note-b/backlinks']?.(EMPTY_BACKLINKS)

  await Promise.resolve()
  expect(screen.getByTestId('note-links')).toHaveAttribute('data-note-id', 'note-c')
  expect(screen.getByTestId('note-link-charlie-target')).toBeInTheDocument()
  expect(screen.queryByTestId('note-link-beta-stale')).not.toBeInTheDocument()
})

it('refreshKey 变化时自动重新读取出链与反链', async () => {
  let revision = 1
  stubApi(
    {
      body: {
        items: [],
        total: 0,
        revision: 1,
      },
    },
    { body: EMPTY_BACKLINKS },
  )
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input)).pathname
      if (path.endsWith('/backlinks')) {
        return new Response(JSON.stringify(EMPTY_BACKLINKS), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      const items =
        revision >= 2
          ? [link({ label: 'refreshed-target', targetNoteId: 'note-2', targetRevision: 5 })]
          : []
      return new Response(JSON.stringify({ items, total: items.length, revision }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )

  const { rerender } = render(<NoteLinks noteId={NOTE_ID} refreshKey="1:0" />)
  expect(await screen.findByTestId('note-links-empty')).toBeInTheDocument()

  revision = 2
  rerender(<NoteLinks noteId={NOTE_ID} refreshKey="2:0" />)
  expect(await screen.findByTestId('note-link-refreshed-target')).toBeInTheDocument()
})
