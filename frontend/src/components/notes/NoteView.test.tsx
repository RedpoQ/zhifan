/**
 * NoteView：读取、编辑、保存、冲突与恢复。
 *
 * 渲染器现在必须拿到宿主提供的 ViewAdapter（W3 `TabRendererProps.adapter`），
 * 所以这里按宿主的方式构造：一个 adapter per view，`restoreState` → `load` →
 * 渲染 → `serializeState`。断言的不只是界面文本，还有 adapter 上的
 * `readContext()` / `isDirty()`，避免「UI 过了但上下文没接上」。
 *
 * `fetch` 用真实 transport 之外的替身，因此请求路径、方法与 JSON body 都是实际形状；
 * 不 mock `lib/clients/notes.ts`。
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { createNoteViewEntry } from './index'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import { createViewRegistry } from '@/components/workspace-host/registry'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import type { ViewAdapter } from '@/lib/workspace/view-adapter'

type Call = { method: string; url: string; body: unknown }

type Reply = { status?: number; body: unknown }

type Routes = {
  get?: () => Reply
  put?: (call: Call) => Reply
  /** 组织面板（`NoteOrganizer`）与链接面板（`NoteLinks`）挂载后读取的数据；默认给空集合。 */
  folders?: () => Reply
  tags?: () => Reply
  goals?: () => Reply
  links?: () => Reply
  backlinks?: () => Reply
}

function stubApi(routes: Routes): Call[] {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const url = String(input)
    const path = new URL(url).pathname
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
    calls.push({ method, url, body })

    let reply: Reply | undefined
    if (path.endsWith('/api/notes/folders')) {
      reply = routes.folders?.() ?? { body: { items: [], unfiledCount: 0 } }
    } else if (path.endsWith('/api/notes/tags')) {
      reply = routes.tags?.() ?? { body: { items: [] } }
    } else if (path.endsWith('/api/goals')) {
      reply = routes.goals?.() ?? { body: { goals: [], total: 0 } }
    } else if (path.endsWith('/links')) {
      reply = routes.links?.() ?? { body: { items: [], total: 0, revision: 1 } }
    } else if (path.endsWith('/backlinks')) {
      reply = routes.backlinks?.() ?? { body: { items: [], total: 0 } }
    } else if (method === 'GET') {
      reply = routes.get?.()
    } else if (method === 'PUT') {
      reply = routes.put?.({ method, url, body })
    }
    if (!reply) reply = { status: 500, body: { detail: { code: 'UNEXPECTED', message: '未预期的请求' } } }

    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}


/**
 * 保留的文案 / 数据：
 * - 错误提示原文（笔记不存在）与加载状态句属于「用户可见的固定句式」；
 * - 其余是测试自己的草稿与正文（数据，不是界面文案）。
 * 状态断言一律读 `data-state`（`NoteView` 已按 view/save 状态挂上），不读状态句。
 */
const COPY = {
  missing: '笔记不存在或已删除',
  loading: '正在读取…',
}
const DRAFT = {
  edited: '改过的正文',
  mine: '我的草稿',
  local: '本地草稿',
  inPane: '在一个 pane 里输入',
  editable: '本地可编辑',
}

const NOTE = {
  id: 'note-1',
  title: '二分查找笔记',
  bodyMarkdown: '# 二分查找\n\n每次把区间减半。',
  revision: 1,
  createdAt: '2026-11-05T08:00:00+00:00',
  updatedAt: '2026-11-05T08:00:00+00:00',
  deletedAt: null,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

function notePayload(overrides: Partial<typeof NOTE> = {}) {
  return { ...NOTE, ...overrides }
}

/**
 * 按宿主的方式准备一个视图：创建 adapter、恢复状态、加载内容，然后交给渲染器。
 * 宿主 `PaneView` 也是先 `restoreState` 再 `load`。
 */
async function hostView(
  init = { paneId: 'pane_1', tabId: 'tab_1' },
  savedState?: unknown,
): Promise<ViewAdapter> {
  const adapter = createNoteViewAdapter(init)
  if (savedState !== undefined) adapter.restoreState(savedState)
  await adapter.load(REF)
  return adapter
}

function renderNote(
  adapter: ViewAdapter | null,
  active = true,
  reportTitle?: (title: string | null) => void,
) {
  return render(
    <NoteView
      content={REF}
      paneId="pane_1"
      tabId="tab_1"
      active={active}
      adapter={adapter}
      reportTitle={reportTitle}
    />,
  )
}

/**
 * 等编辑器真正可以输入。
 *
 * `findByTestId('note-editor')` 只保证 DOM 已提交：正文的 `onChange` 监听是在
 * `NoteView` 的 `useEffect` 里挂上的，effect 可能还没跑（实测约 1/40 的
 * `fireEvent.input` 会因此打进还没有监听的 textarea，草稿不 dirty，按钮 disabled，
 * 后面等元素就一直等不到）。就绪标记由组件在挂载监听后写上、卸载时移除，
 * 所以这里等的是「监听已挂上」这个事实，不是等时间过去。
 */
async function liveEditor(): Promise<HTMLTextAreaElement> {
  const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
  await waitFor(() => expect(editor).toHaveAttribute('data-editor-ready', 'true'))
  return editor
}

/** 多个 pane 时，每个编辑器都要等到监听挂上，再往里输入。 */
async function liveEditors(): Promise<HTMLTextAreaElement[]> {
  await waitFor(() => {
    const editors = screen.getAllByTestId('note-editor')
    expect(editors).toHaveLength(2)
    for (const editor of editors) expect(editor).toHaveAttribute('data-editor-ready', 'true')
  })
  return screen.getAllByTestId('note-editor') as HTMLTextAreaElement[]
}

beforeEach(() => {
  noteDraftStore.clear(REF)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('读取', () => {
  it('keeps a usable editor height and lets the whole note surface scroll', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    renderNote(await hostView())

    const editor = await liveEditor()
    const surface = screen.getByTestId('note-view')
    expect(surface.className.split(/\s+/)).toContain('min-h-full')
    expect(surface.className.split(/\s+/)).not.toContain('h-full')
    expect(editor.className.split(/\s+/)).toContain('min-h-64')
    expect(editor.className.split(/\s+/)).not.toContain('min-h-0')
  })

  it('显示保存的正文，加载中与失败都是显式状态', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    renderNote(await hostView())

    expect(screen.getByTestId('note-meta')).toHaveTextContent(COPY.loading)
    const editor = await liveEditor()
    expect(screen.getByTestId('note-title')).toHaveTextContent(NOTE.title)
    expect(editor.value).toBe(NOTE.bodyMarkdown)
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '1')
    expect(screen.getByTestId('note-meta')).not.toHaveTextContent('revision')
    expect(screen.getByTestId('note-meta')).not.toHaveTextContent('T08:')
    expect(screen.getByTestId('note-save')).toBeDisabled()
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-adapter', 'note')
  })

  it('把加载到的标题报告给标签条（标题是标签条唯一该显示的名字）', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const reportTitle = vi.fn()
    renderNote(await hostView(), true, reportTitle)

    await liveEditor()
    await waitFor(() => expect(reportTitle).toHaveBeenCalledWith(NOTE.title))
  })

  it('把服务端 revision 登记到宿主 adapter 的上下文里', async () => {
    stubApi({ get: () => ({ body: notePayload({ revision: 7 }) }) })
    const adapter = await hostView()
    renderNote(adapter)

    await liveEditor()
    await waitFor(() => expect(adapter.readContext()?.expectedRevision).toBe(7))
    expect(adapter.readContext()).toMatchObject({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: { kind: 'note', id: NOTE.id, revision: 7 },
    })
  })

  it('加载失败给出可重试的错误，不假装是空笔记', async () => {
    let attempt = 0
    stubApi({
      get: () => {
        attempt += 1
        if (attempt === 1) {
          return { status: 404, body: { detail: { code: 'RESOURCE_NOT_FOUND', message: '笔记不存在。' } } }
        }
        return { body: notePayload() }
      },
    })
    renderNote(await hostView())

    const alert = await screen.findByTestId('note-load-error')
    expect(alert).toHaveTextContent(COPY.missing)
    expect(screen.queryByTestId('note-editor')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(await liveEditor()).toBeInTheDocument()
  })
})

describe('编辑与保存', () => {
  it('输入产生共享草稿，保存时带上 expectedRevision 与幂等键', async () => {
    const calls = stubApi({
      get: () => ({ body: notePayload() }),
      put: ({ body }) => {
        const payload = body as { bodyMarkdown: string }
        return {
          body: {
            status: 'applied',
            resourceIds: [NOTE.id],
            revisions: { [NOTE.id]: 2 },
            note: notePayload({ bodyMarkdown: payload.bodyMarkdown, revision: 2 }),
          },
        }
      },
    })
    const adapter = await hostView()
    renderNote(adapter)

    const editor = await liveEditor()
    fireEvent.input(editor, { target: { value: DRAFT.edited } })

    // 编辑器在 effect 里挂上监听（`liveEditor` 已等到）：断言要等草稿真的写入。
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'dirty'))
    expect(noteDraftStore.isDirty(REF)).toBe(true)
    expect(adapter.isDirty()).toBe(true)

    fireEvent.click(screen.getByTestId('note-save'))

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'saved'))
    const put = calls.find((call) => call.method === 'PUT')
    expect(put?.url).toBe('http://127.0.0.1:8010/api/notes/note-1')
    expect(put?.body).toMatchObject({ expectedRevision: 1, bodyMarkdown: DRAFT.edited })
    expect(typeof (put?.body as { idempotencyKey: string }).idempotencyKey).toBe('string')
    expect((put?.body as { idempotencyKey: string }).idempotencyKey.length).toBeGreaterThan(0)
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '2')
    expect(screen.getByTestId('note-status')).toHaveTextContent('已保存')
    expect(screen.getByTestId('note-status')).not.toHaveTextContent('revision')
    expect(noteDraftStore.isDirty(REF)).toBe(false)
    expect(adapter.isDirty()).toBe(false)
    // 保存后上下文里的 revision 必须跟着走，否则下一次写入会拿旧版本去撞冲突。
    await waitFor(() => expect(adapter.readContext()?.expectedRevision).toBe(2))
  })

  it('writes two same-tick saves as one note revision', async () => {
    const calls = stubApi({
      get: () => ({ body: notePayload() }),
      put: () => ({ body: {
        status: 'applied',
        resourceIds: [NOTE.id],
        revisions: { [NOTE.id]: 2 },
        note: notePayload({ bodyMarkdown: DRAFT.edited, revision: 2 }),
      } }),
    })
    renderNote(await hostView())
    fireEvent.input(await liveEditor(), { target: { value: DRAFT.edited } })
    const save = screen.getByTestId('note-save')
    act(() => {
      fireEvent.click(save)
      fireEvent.click(save)
    })

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'saved'))
    const writes = calls.filter((call) => call.method === 'PUT')
    expect(writes).toHaveLength(1)
    expect(writes[0].body).toMatchObject({ idempotencyKey: expect.any(String) })
  })

  it('冲突保留本地草稿，读取最新版本后可以再次保存', async () => {
    let latest = 1
    const calls = stubApi({
      get: () => ({ body: notePayload({ revision: latest, bodyMarkdown: '别人的版本' }) }),
      put: ({ body }) => {
        const expected = (body as { expectedRevision: number }).expectedRevision
        if (expected !== latest) {
          return {
            status: 409,
            body: {
              detail: {
                code: 'REVISION_CONFLICT',
                message: '笔记已在别处更新，请保留本地草稿并重新读取。',
                details: { noteId: NOTE.id, currentRevision: latest },
              },
            },
          }
        }
        return {
          body: {
            status: 'applied',
            resourceIds: [NOTE.id],
            revisions: { [NOTE.id]: latest + 1 },
            note: notePayload({ bodyMarkdown: (body as { bodyMarkdown: string }).bodyMarkdown, revision: latest + 1 }),
          },
        }
      },
    })
    const adapter = await hostView()
    renderNote(adapter)

    const editor = await liveEditor()
    fireEvent.input(editor, { target: { value: DRAFT.mine } })
    latest = 5
    fireEvent.click(screen.getByTestId('note-save'))

    const conflict = await screen.findByTestId('note-conflict')
    // 冲突提示里的服务端 revision 是数据：断言数字本身。
    expect(conflict).toHaveTextContent('5')
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe(DRAFT.mine)
    // 冲突不触发自动重写：只发了一次 PUT。
    expect(calls.filter((call) => call.method === 'PUT')).toHaveLength(1)
    // 冲突后保存按钮不可用：必须先读取最新版本或放弃草稿。
    expect(screen.getByTestId('note-save')).toBeDisabled()

    fireEvent.click(screen.getByTestId('note-reload'))
    await waitFor(() =>
      expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '5'),
    )
    // 重新读取后草稿仍在，没有被服务端文本静默覆盖。
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe(DRAFT.mine)
    expect(adapter.readContext()?.expectedRevision).toBe(5)

    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'saved'))
    const puts = calls.filter((call) => call.method === 'PUT')
    expect(puts).toHaveLength(2)
    expect(puts[1]?.body).toMatchObject({ expectedRevision: 5, bodyMarkdown: DRAFT.mine })
  })

  it('放弃本地草稿回到服务端正文', async () => {
    stubApi({
      get: () => ({ body: notePayload() }),
      put: () => ({ status: 409, body: { detail: { code: 'REVISION_CONFLICT', message: '冲突', details: { currentRevision: 2 } } } }),
    })
    renderNote(await hostView())

    const editor = await liveEditor()
    fireEvent.input(editor, { target: { value: DRAFT.local } })
    fireEvent.click(screen.getByTestId('note-save'))
    await screen.findByTestId('note-conflict')

    fireEvent.click(screen.getByTestId('note-discard'))
    await waitFor(() =>
      expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe(NOTE.bodyMarkdown),
    )
    expect(screen.getByTestId('note-save')).toBeDisabled()
  })
})

describe('共享草稿与视图状态', () => {
  it('两个 pane 打开同一笔记共用正文草稿', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const first = await hostView({ paneId: 'pane_1', tabId: 'tab_1' })
    const second = await hostView({ paneId: 'pane_2', tabId: 'tab_2' })
    renderNote(first)
    renderNote(second)

    const editors = await liveEditors()

    fireEvent.input(editors[0], { target: { value: DRAFT.inPane } })

    await waitFor(() => expect(editors[1].value).toBe(DRAFT.inPane))
    // 两个 view 各自有编辑器实例与 adapter，但草稿是同一份。
    expect(noteDraftStore.getText(REF)).toBe(DRAFT.inPane)
    expect(first.isDirty()).toBe(true)
    expect(second.isDirty()).toBe(true)
  })

  it('应用宿主 restoreState 进来的选区与滚动位置', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const adapter = await hostView(undefined, { selectionStart: 3, selectionEnd: 7, scrollTop: 12 })
    renderNote(adapter)

    const editor = await liveEditor()
    await waitFor(() => expect(editor.selectionStart).toBe(3))
    expect(editor.selectionEnd).toBe(7)
    expect(editor.scrollTop).toBe(12)
  })

  it('卸载后宿主的 serializeState 仍能拿到最后的选区', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const adapter = await hostView()
    const { unmount } = renderNote(adapter)

    const editor = await liveEditor()
    editor.setSelectionRange(2, 5)
    editor.scrollTop = 9
    unmount()

    // 宿主（PaneView）的 cleanup 在子组件之后运行，adapter 必须仍能序列化新鲜状态。
    expect(adapter.serializeState()).toEqual({ selectionStart: 2, selectionEnd: 5, scrollTop: 9 })
  })

  it('重新读取后也能回到原来的选区', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const adapter = await hostView()
    renderNote(adapter)

    const editor = await liveEditor()
    editor.setSelectionRange(4, 6)
    editor.scrollTop = 3

    fireEvent.click(screen.getByTestId('note-reload'))
    const again = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    await waitFor(() => expect(again.selectionStart).toBe(4))
    expect(again.selectionEnd).toBe(6)
    expect(again.scrollTop).toBe(3)
  })

  it('没有笔记 adapter 时仍可编辑，但不假装接好了上下文', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    renderNote(null)

    const editor = await liveEditor()
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-adapter', 'missing')
    fireEvent.input(editor, { target: { value: DRAFT.editable } })
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveAttribute('data-state', 'dirty'))
  })

  it('传入非笔记的 ViewAdapter（mock）不崩溃，也不接管编辑器', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const context = vi.fn(() => ({
      paneId: 'pane_1',
      tabId: 'tab_1',
      resource: REF,
      expectedRevision: 99,
    }))
    const mock: ViewAdapter = {
      rendererKey: 'mock',
      load: async () => undefined,
      readContext: context,
      serializeState: () => ({ from: 'mock' }),
      restoreState: () => undefined,
      isDirty: () => false,
      release: () => undefined,
    }

    renderNote(mock)

    await liveEditor()
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-adapter', 'missing')
    // 渲染器不会把自己的编辑器塞给一个不是笔记 adapter 的实现。
    expect(mock.serializeState()).toEqual({ from: 'mock' })
    expect(context).not.toHaveBeenCalled()
  })
})

describe('注册项', () => {
  it('createNoteViewEntry 同时给出渲染器与 adapter 工厂（宿主依赖这两项）', async () => {
    const entry = createNoteViewEntry()
    expect(entry.rendererKey).toBe('note:textarea')
    expect(entry.renderer).toBe(NoteView)
    expect(typeof entry.createAdapter).toBe('function')

    const adapter = entry.createAdapter?.({ paneId: 'pane_1', tabId: 'tab_1' })
    expect(adapter).toBeDefined()
    if (!adapter) throw new Error('笔记注册项必须提供 createAdapter')

    // 走一遍真实的注册表 → 渲染器 → adapter 链路，确认 props 形状没有漂移。
    stubApi({ get: () => ({ body: notePayload() }) })
    const registry = createViewRegistry()
    registry.register('note', entry)
    await adapter.load(REF)

    const Renderer = registry.get('note')!.renderer
    const props: TabRendererProps = {
      content: REF,
      paneId: 'pane_1',
      tabId: 'tab_1',
      active: true,
      adapter,
    }
    render(<Renderer {...props} />)
    expect(await liveEditor()).toBeInTheDocument()
  })
})

describe('Wiki 链接与反链集成 (#358)', () => {
  beforeEach(() => {
    workspaceStore.reset()
  })

  it('保存含 [[目标笔记]] 的正文后自动刷新出链，并经工作区打开目标与反链（含 revision）', async () => {
    let savedLinks: unknown[] = []
    let currentRevision = 1
    stubApi({
      get: () => ({ body: notePayload({ revision: currentRevision }) }),
      put: ({ body }) => {
        const payload = body as { bodyMarkdown: string }
        currentRevision = 2
        savedLinks = [
          {
            label: '目标笔记B',
            status: 'resolved',
            targetNoteId: 'note-b',
            targetTitle: '目标笔记B',
            targetRevision: 6,
            sourceRevision: 2,
            candidates: [],
            hint: '',
          },
        ]
        return {
          body: {
            status: 'applied',
            resourceIds: [NOTE.id],
            revisions: { [NOTE.id]: 2 },
            note: notePayload({ bodyMarkdown: payload.bodyMarkdown, revision: 2 }),
          },
        }
      },
      links: () => ({ body: { items: savedLinks, total: savedLinks.length, revision: currentRevision } }),
      backlinks: () => ({
        body: {
          items: [
            {
              sourceNoteId: 'note-c',
              sourceTitle: '来源笔记C',
              sourceRevision: 4,
              label: '二分查找笔记',
              updatedAt: '2026-12-03T04:00:00+00:00',
            },
          ],
          total: 1,
        },
      }),
    })

    const adapter = await hostView()
    renderNote(adapter)

    const editor = await liveEditor()
    expect(await screen.findByTestId('note-links-empty')).toBeInTheDocument()
    expect(await screen.findByTestId('note-backlink-note-c')).toBeInTheDocument()

    fireEvent.input(editor, { target: { value: '补充对照：[[目标笔记B]]' } })
    await waitFor(() => expect(screen.getByTestId('note-save')).toBeEnabled())
    fireEvent.click(screen.getByTestId('note-save'))

    const openTarget = await screen.findByTestId('note-link-open-目标笔记B')
    fireEvent.click(openTarget)
    expect(
      Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((p) => p.tabs.map((t) => t.content)),
    ).toContainEqual({ kind: 'note', id: 'note-b', revision: 6 })

    fireEvent.click(screen.getByTestId('note-backlink-note-c'))
    expect(
      Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((p) => p.tabs.map((t) => t.content)),
    ).toContainEqual({ kind: 'note', id: 'note-c', revision: 4 })
  })

  it('在 NoteView 内保持重名候选、未解析、已删除与加载失败重试语义', async () => {
    let linksAttempts = 0
    stubApi({
      get: () => ({ body: notePayload() }),
      links: () => {
        linksAttempts += 1
        if (linksAttempts === 1) {
          return { status: 503, body: { detail: { code: 'MIGRATION_REQUIRED', message: '索引重建中' } } }
        }
        return {
          body: {
            items: [
              {
                label: '同名概念',
                status: 'ambiguous',
                targetNoteId: null,
                targetTitle: null,
                targetRevision: null,
                sourceRevision: 1,
                candidates: [
                  { id: 'cand-1', title: '同名概念' },
                  { id: 'cand-2', title: '同名概念' },
                ],
                hint: '有多篇同名笔记。',
              },
              {
                label: '尚未创建',
                status: 'unresolved',
                targetNoteId: null,
                targetTitle: null,
                targetRevision: null,
                sourceRevision: 1,
                candidates: [],
                hint: '未解析。',
              },
              {
                label: '已删笔记',
                status: 'deleted',
                targetNoteId: 'note-deleted',
                targetTitle: '已删笔记',
                targetRevision: null,
                sourceRevision: 1,
                candidates: [],
                hint: '目标笔记已删除。',
              },
            ],
            total: 3,
            revision: 1,
          },
        }
      },
      backlinks: () => ({ body: { items: [], total: 0 } }),
    })

    const adapter = await hostView()
    renderNote(adapter)

    const errorPanel = await screen.findByTestId('note-links-error')
    expect(errorPanel).toHaveTextContent('索引重建中')
    fireEvent.click(within(errorPanel).getByRole('button', { name: '重试' }))

    expect(await screen.findByTestId('note-link-同名概念')).toHaveAttribute('data-status', 'ambiguous')
    expect(screen.getByTestId('note-link-尚未创建')).toHaveAttribute('data-status', 'unresolved')
    expect(screen.getByTestId('note-link-已删笔记')).toHaveAttribute('data-status', 'deleted')
    expect(screen.queryByTestId('note-link-open-已删笔记')).toBeNull()

    fireEvent.click(screen.getByTestId('note-link-candidate-cand-2'))
    expect(
      Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((p) => p.tabs.map((t) => t.content)),
    ).toContainEqual({ kind: 'note', id: 'cand-2' })
  })
})
