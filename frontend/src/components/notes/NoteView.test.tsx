/**
 * NoteView：读取、编辑、保存、冲突与恢复。
 *
 * 这里替换 `fetch`（真实 transport 仍生效），所以请求路径、方法与 JSON body 都是
 * 实际形状；不 mock `lib/clients/notes.ts`，避免「测试通过但协议不对」。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { createNoteViewAdapter, noteDraftStore, resetNoteViewBridge } from '@/lib/notes/editor-adapter'
import { viewStateKey, workspaceStore } from '@/lib/workspace/workspace-store'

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

function notePayload(overrides: Partial<typeof NOTE> = {}) {
  return { ...NOTE, ...overrides }
}

function renderNote(tabId = 'tab_1', paneId = 'pane_1') {
  return render(
    <NoteView
      content={{ kind: 'note', id: NOTE.id, revision: NOTE.revision }}
      paneId={paneId}
      tabId={tabId}
      active
    />,
  )
}

beforeEach(() => {
  resetNoteViewBridge()
  noteDraftStore.clear({ kind: 'note', id: NOTE.id, revision: NOTE.revision })
  workspaceStore.reset()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('读取', () => {
  it('显示保存的正文，加载中与失败都是显式状态', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    renderNote()

    expect(screen.getByText('正在读取…')).toBeInTheDocument()
    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    expect(screen.getByTestId('note-title')).toHaveTextContent('二分查找笔记')
    expect(editor.value).toBe(NOTE.bodyMarkdown)
    expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 1')
    expect(screen.getByTestId('note-save')).toBeDisabled()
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
    renderNote()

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
    renderNote()

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    fireEvent.input(editor, { target: { value: '改过的正文' } })

    expect(screen.getByTestId('note-status')).toHaveTextContent('有未保存的修改')
    expect(noteDraftStore.isDirty({ kind: 'note', id: NOTE.id, revision: 1 })).toBe(true)

    fireEvent.click(screen.getByTestId('note-save'))

    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('已保存为 revision 2'))
    const put = calls.find((call) => call.method === 'PUT')
    expect(put?.url).toBe('http://127.0.0.1:8010/notes/note-1')
    expect(put?.body).toMatchObject({ expectedRevision: 1, bodyMarkdown: '改过的正文' })
    expect(typeof (put?.body as { idempotencyKey: string }).idempotencyKey).toBe('string')
    expect((put?.body as { idempotencyKey: string }).idempotencyKey.length).toBeGreaterThan(0)
    expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 2')
    expect(noteDraftStore.isDirty({ kind: 'note', id: NOTE.id, revision: 1 })).toBe(false)
  })

  it('冲突保留本地草稿，读取最新版本后可以再次保存', async () => {
    let latest = 5
    const calls = stubApi({
      get: () => ({ body: notePayload({ revision: latest, bodyMarkdown: latest === 5 ? '别人的版本' : '别人的版本' }) }),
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
    // 首次读取返回旧版本，模拟「打开时别人已经改过」。
    latest = 1
    const { rerender } = renderNote()

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    fireEvent.input(editor, { target: { value: '我的草稿' } })
    latest = 5
    fireEvent.click(screen.getByTestId('note-save'))

    const conflict = await screen.findByTestId('note-conflict')
    expect(conflict).toHaveTextContent('服务端 revision 5')
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe('我的草稿')
    // 冲突不触发自动重写：只发了一次 PUT。
    expect(calls.filter((call) => call.method === 'PUT')).toHaveLength(1)

    fireEvent.click(screen.getByTestId('note-reload'))
    await waitFor(() => expect(screen.getByTestId('note-meta')).toHaveTextContent('revision 5'))
    // 重新读取后草稿仍在，没有被服务端文本静默覆盖。
    expect((screen.getByTestId('note-editor') as HTMLTextAreaElement).value).toBe('我的草稿')

    fireEvent.click(screen.getByTestId('note-save'))
    await waitFor(() => expect(screen.getByTestId('note-status')).toHaveTextContent('已保存为 revision 6'))
    const puts = calls.filter((call) => call.method === 'PUT')
    expect(puts).toHaveLength(2)
    expect(puts[1]?.body).toMatchObject({ expectedRevision: 5, bodyMarkdown: '我的草稿' })

    rerender(
      <NoteView
        content={{ kind: 'note', id: NOTE.id, revision: 1 }}
        paneId="pane_1"
        tabId="tab_1"
        active
      />,
    )
  })

  it('放弃本地草稿回到服务端正文', async () => {
    stubApi({
      get: () => ({ body: notePayload() }),
      put: () => ({ status: 409, body: { detail: { code: 'REVISION_CONFLICT', message: '冲突', details: { currentRevision: 2 } } } }),
    })
    renderNote()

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
    renderNote('tab_1', 'pane_1')
    renderNote('tab_2', 'pane_2')

    await waitFor(() => expect(screen.getAllByTestId('note-editor')).toHaveLength(2))
    const editors = screen.getAllByTestId('note-editor') as HTMLTextAreaElement[]

    fireEvent.input(editors[0], { target: { value: '在一个 pane 里输入' } })

    await waitFor(() => expect((editors[1] as HTMLTextAreaElement).value).toBe('在一个 pane 里输入'))
    // 两个 view 各自有编辑器实例，但草稿是同一份。
    expect(
      noteDraftStore.getText({ kind: 'note', id: NOTE.id, revision: NOTE.revision }),
    ).toBe('在一个 pane 里输入')
  })

  it('恢复已保存的选区与滚动位置', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    workspaceStore.setViewState(viewStateKey('pane_1', 'tab_1'), {
      selectionStart: 3,
      selectionEnd: 7,
      scrollTop: 12,
    })

    renderNote()

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    await waitFor(() => expect(editor.selectionStart).toBe(3))
    expect(editor.selectionEnd).toBe(7)
    expect(editor.scrollTop).toBe(12)
  })

  it('卸载后宿主的 serializeState 仍能拿到最后的选区', async () => {
    stubApi({ get: () => ({ body: notePayload() }) })
    const { unmount } = renderNote()

    const editor = (await screen.findByTestId('note-editor')) as HTMLTextAreaElement
    editor.setSelectionRange(2, 5)
    editor.scrollTop = 9
    unmount()

    // 宿主（PaneView）的 cleanup 在子组件之后运行，adapter 必须仍能序列化新鲜状态。
    const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
    expect(adapter.serializeState()).toEqual({ selectionStart: 2, selectionEnd: 5, scrollTop: 9 })
  })
})
