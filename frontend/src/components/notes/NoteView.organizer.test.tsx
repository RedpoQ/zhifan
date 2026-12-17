/**
 * 笔记详情页挂上组织面板（W4-03 的挂载点）。
 *
 * 断言三件事：
 * - 宿主只给位置与 `noteId`：面板自己取文件夹/标签/目标，`NoteView` 不代它读；
 * - 「未整理」是 `folderId = null` 的查询视图，下拉里只有空值那一项，**没有**一个
 *   叫“未整理”的隐形文件夹；
 * - 组织写入不带 `expectedRevision`（改的是关系，不是正文），写完之后列表页那条
 *   读取路径（同一个 `lib/clients/notes.ts::listNotes`）读到的是同一份后端状态。
 *
 * `fetch` 用替身，真实 client 与 transport 不变，所以请求路径、方法与 body 都是实际
 * 形状；替身里维护一个最小的内存后端，写入结果由后续读取看到了，才算“一致”。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NoteView } from './NoteView'
import { listNotes } from '@/lib/clients/notes'
import { createNoteViewAdapter, noteDraftStore } from '@/lib/notes/editor-adapter'
import type { ContentRef } from '@/lib/workspace/content-ref'

type Call = { method: string; path: string; body: unknown }

const NOTE = {
  id: 'note-1',
  title: '二分查找笔记',
  bodyMarkdown: '# 二分查找\n\n每次把区间减半。',
  revision: 1,
  createdAt: '2026-11-15T08:00:00+00:00',
  updatedAt: '2026-11-15T08:00:00+00:00',
  deletedAt: null,
  folderId: null as string | null,
  tags: [] as { id: string; name: string }[],
  goalIds: [] as string[],
}

const FOLDER = {
  id: 'folder-algo',
  name: '算法',
  parentId: null,
  createdAt: 't',
  updatedAt: 't',
  deletedAt: null,
  noteCount: 1,
}

const REF: ContentRef = { kind: 'note', id: NOTE.id, revision: NOTE.revision }

/** 只实现本用例用到的路径。/api/notes 列表与详情读的是同一份内存状态。 */
function stubNotesBackend(): Call[] {
  const calls: Call[] = []
  const reply = (payload: unknown) =>
    new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  const noteNow = () => ({ ...NOTE, folderId: NOTE.folderId })

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input))
      const method = (init?.method ?? 'GET').toUpperCase()
      const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
      calls.push({ method, path: `${url.pathname}${url.search}`, body })

      if (url.pathname.endsWith('/api/notes/folders')) {
        return reply({ items: [FOLDER], unfiledCount: NOTE.folderId ? 0 : 1 })
      }
      if (url.pathname.endsWith('/api/notes/tags')) return reply({ items: [] })
      if (url.pathname.endsWith('/api/goals')) return reply({ goals: [], total: 0 })
      if (url.pathname.endsWith('/links')) return reply({ items: [], total: 0, revision: 1 })
      if (url.pathname.endsWith('/backlinks')) return reply({ items: [], total: 0 })
      if (url.pathname.endsWith(`/api/notes/${NOTE.id}/folder`)) {
        NOTE.folderId = (body as { folderId: string | null }).folderId
        return reply(noteNow())
      }
      if (url.pathname.endsWith(`/api/notes/${NOTE.id}`)) return reply(noteNow())
      if (url.pathname.endsWith('/api/notes')) {
        return reply({ items: [noteNow()], total: 1, limit: 50, offset: 0 })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  return calls
}

async function renderNote() {
  const adapter = createNoteViewAdapter({ paneId: 'pane_1', tabId: 'tab_1' })
  await adapter.load(REF)
  render(<NoteView content={REF} paneId="pane_1" tabId="tab_1" active adapter={adapter} />)
  await screen.findByTestId('note-editor')
}

beforeEach(() => {
  NOTE.folderId = null
  noteDraftStore.clear(REF)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('笔记详情页的组织面板', () => {
  it('按 noteId 自己取数，未整理只表现为空 folderId', async () => {
    stubNotesBackend()
    await renderNote()

    const organizer = await screen.findByTestId('note-organizer')
    expect(organizer).toHaveAttribute('data-note-id', NOTE.id)

    const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
    // 第一项是「未整理」的查询视图（空值），其后只有后端真实返回的文件夹。
    expect([...select.options].map((option) => option.value)).toEqual(['', FOLDER.id])
  })

  it('组织写入不带 expectedRevision，写完后列表读到同一份状态', async () => {
    const calls = stubNotesBackend()
    await renderNote()

    const select = (await screen.findByTestId('note-folder-select')) as HTMLSelectElement
    fireEvent.change(select, { target: { value: FOLDER.id } })

    await waitFor(() =>
      expect(screen.getByTestId('note-organizer-status')).toHaveAttribute('data-state', 'saved'),
    )
    const move = calls.find((call) => call.path.endsWith(`/api/notes/${NOTE.id}/folder`))
    expect(move?.method).toBe('PUT')
    // 组织操作只送 folderId：改关系不改正文，所以没有 expectedRevision。
    expect(move?.body).toEqual({ folderId: FOLDER.id })

    // 正文与 revision 未变：组织面板不碰编辑器那一侧，也不再向学习者展示工程注释。
    expect(screen.getByTestId('note-view')).toHaveAttribute('data-note-revision', '1')
    expect(screen.getByTestId('note-organizer')).not.toHaveTextContent('查询视图')
    expect(screen.getByTestId('note-organizer')).not.toHaveTextContent('revision')

    // 列表页用的就是这一条读取路径，读到的是刚写进去的状态。
    const listed = await listNotes({ limit: 50 })
    expect(listed.items[0]?.folderId).toBe(FOLDER.id)
  })
})
