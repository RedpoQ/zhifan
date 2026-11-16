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
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { createNoteViewEntry } from './index'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import { createViewRegistry } from '@/components/workspace-host/registry'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'
import type { ViewAdapter } from '@/lib/workspace/view-adapter'

type Call = { method: string; url: string; body: unknown }

type Reply = { status?: number; body: unknown }

type Routes = {
  get?: () => Reply
  put?: (call: Call) => Reply
}

function stubApi(routes: Routes): Call[] {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const url = String(input)
    const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
    calls.push({ method, url, body })

    let reply: Reply | undefined
    if (method === 'GET') reply = routes.get?.()
    if (method === 'PUT') reply = routes.put?.({ method, url, body })
    if (!reply) reply = { status: 500, body: { detail: { code: 'UNEXPECTED', message: '未预期的请求' } } }

    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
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

beforeEach(() => {
  noteDraftStore.clear(REF)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('读取', () => {
  it('显示保存的正文，加载中与失败都是显式状态', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    renderNote(await hostView())

    expect(screen.getByText('正在读取…')).toBeInTheDocument()
    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    expect(screen.getByTestId('note-title')).toHaveTextContent('二分查找笔记')
    expect(editor.value).toBe(NOTE.bodyMarkdown)
    expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 1')
    expect(screen.getByTestId('note-save')).toBeDisabled()
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-adapter', 'note')
  })

  it('把加载到的标题报告给标签条（标题是标签条唯一该显示的名字）', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const reportTitle = vi.fn()
    renderNote(await hostView(), true, reportTitle)

    await screen.findByTestId('note-editor')
    await waitFor(() => expect(reportTitle).toHaveBeenCalledWith('二分查找笔记'))
  })

  it('把服务端 revision 登记到宿主 adapter 的上下文里', async () => {
    stubApi({ get: () => ({ body: notePayload({ revision: 7 }) }) })
    const adapter = await hostView()
    renderNote(adapter)

    await screen.findByTestId('note-editor')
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
    expect(alert).toHaveTextContent('笔记不存在或已删除')
    expect(screen.queryByTestId('note-editor')).not.toBeInTheDocument()

    fireEvent.click(screen.getByText('重试'))
    expect(await screen.findByTestId('note-editor')).toBeInTheDocument()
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

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    fireEvent.input(editor, { target: { value: '改过的正文' } })

    // 编辑器在 effect 里挂上监听：断言要等草稿真的写入（否则是时序碰运气）。
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('有未保存的修改'))
    expect(noteDraftStore.isDirty(REF)).toBe(true)
    expect(adapter.isDirty()).toBe(true)

    fireEvent.click(screen.getByTestId('note-save'))

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('已保存为 revision 2'))
    const put = calls.find((call) => call.method === 'PUT')
    expect(put?.url).toBe('http://127.0.0.1:8010/api/notes/note-1')
    expect(put?.body).toMatchObject({ expectedRevision: 1, bodyMarkdown: '改过的正文' })
    expect(typeof (put?.body as { idempotencyKey: string }).idempotencyKey).toBe('string')
    expect((put?.body as { idempotencyKey: string }).idempotencyKey.length).toBeGreaterThan(0)
    expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 2')
    expect(noteDraftStore.isDirty(REF)).toBe(false)
    expect(adapter.isDirty()).toBe(false)
    // 保存后上下文里的 revision 必须跟着走，否则下一次写入会拿旧版本去撞冲突。
    await waitFor(() => expect(adapter.readContext()?.expectedRevision).toBe(2))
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

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    fireEvent.input(editor, { target: { value: '我的草稿' } })
    latest = 5
    fireEvent.click(screen.getByTestId('note-save'))

    const conflict = await screen.findByTestId('note-conflict')
    expect(conflict).toHaveTextContent('服务端 revision 5')
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe('我的草稿')
    // 冲突不触发自动重写：只发了一次 PUT。
    expect(calls.filter((call) => call.method === 'PUT')).toHaveLength(1)
    // 冲突后保存按钮不可用：必须先读取最新版本或放弃草稿。
    expect(screen.getByTestId('note-save')).toBeDisabled()

    fireEvent.click(screen.getByTestId('note-reload'))
    await waitFor(() => expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 5'))
    // 重新读取后草稿仍在，没有被服务端文本静默覆盖。
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe('我的草稿')
    expect(adapter.readContext()?.expectedRevision).toBe(5)

    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('已保存为 revision 6'))
    const puts = calls.filter((call) => call.method === 'PUT')
    expect(puts).toHaveLength(2)
    expect(puts[1]?.body).toMatchObject({ expectedRevision: 5, bodyMarkdown: '我的草稿' })
  })

  it('放弃本地草稿回到服务端正文', async () => {
    stubApi({
      get: () => ({ body: notePayload() }),
      put: () => ({ status: 409, body: { detail: { code: 'REVISION_CONFLICT', message: '冲突', details: { currentRevision: 2 } } } }),
    })
    renderNote(await hostView())

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    fireEvent.input(editor, { target: { value: '本地草稿' } })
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

    await waitFor(() => expect(screen.getAllByTestId('note-editor')).toHaveLength(2))
    const editors = screen.getAllByTestId('note-editor') as HTMLTextAreaElement[]

    fireEvent.input(editors[0], { target: { value: '在一个 pane 里输入' } })

    await waitFor(() => expect(editors[1].value).toBe('在一个 pane 里输入'))
    // 两个 view 各自有编辑器实例与 adapter，但草稿是同一份。
    expect(noteDraftStore.getText(REF)).toBe('在一个 pane 里输入')
    expect(first.isDirty()).toBe(true)
    expect(second.isDirty()).toBe(true)
  })

  it('应用宿主 restoreState 进来的选区与滚动位置', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const adapter = await hostView(undefined, { selectionStart: 3, selectionEnd: 7, scrollTop: 12 })
    renderNote(adapter)

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    await waitFor(() => expect(editor.selectionStart).toBe(3))
    expect(editor.selectionEnd).toBe(7)
    expect(editor.scrollTop).toBe(12)
  })

  it('卸载后宿主的 serializeState 仍能拿到最后的选区', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const adapter = await hostView()
    const { unmount } = renderNote(adapter)

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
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

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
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

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-adapter', 'missing')
    fireEvent.input(editor, { target: { value: '本地可编辑' } })
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('有未保存的修改'))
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

    await screen.findByTestId('note-editor')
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
    expect(await screen.findByTestId('note-editor')).toBeInTheDocument()
  })
})
