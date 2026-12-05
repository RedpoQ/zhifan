/**
 * 「打开内容」（＋）选择面板：读真实 client + transport，`fetch` 用替身。
 *
 * 断言的是用户能看到与能做成的事：
 * - 三种状态分开（加载中 / 失败 / 空列表），失败不会被说成「没有内容」；
 * - 选中的内容进**这个标签条所属的分区**，不是碰巧的焦点分区；
 * - 资料是两步：先选资料、再选它自己的学习单元，打开的是 `reading` 引用；
 * - 取消（Escape / 关闭）不改动布局，焦点回到 ＋。
 * 副作用也检查：整个过程只有 GET，没有新建任何内容（不偷偷建笔记）。
 *
 * 模态外壳是原生 `<dialog>` + `showModal()`（与 `MobileNavigation` 同一模式）：
 * jsdom 不实现它，所以本文件按 `MobileNavigation.focus.test.tsx` 的做法在
 * `beforeEach` 里**局部**补 `showModal`/`close` 两个方法（只补方法本身，不模拟
 * top-layer/inert/Tab 遏制）。真实的模态行为由 ego 在浏览器里复验，不把这里的
 * 替身当原生证明；Escape 在浏览器里变成 `cancel` 事件，用例直接派发那一个事件。
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { OpenContentButton } from './OpenContentButton'
import type { DocumentListItem, LearningUnitResponse } from '@/lib/api-types'
import { createWorkspaceStore, type WorkspaceStore } from '@/lib/workspace/workspace-store'

type Reply = { status?: number; body: unknown }
type Call = { method: string; path: string; query: URLSearchParams }

function stubBackend(reply: (path: string, method: string, url: URL) => Reply): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input))
      const method = (init?.method ?? 'GET').toUpperCase()
      calls.push({ method, path: url.pathname, query: url.searchParams })
      const response = reply(url.pathname, method, url)
      return new Response(JSON.stringify(response.body), {
        status: response.status ?? 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
  return calls
}

function docItem(id: string, title: string): DocumentListItem {
  return {
    id,
    title,
    fileName: `${id}.md`,
    pageCount: 3,
    chunkCount: 9,
    status: 'ready',
    createdAt: '2026-11-13T00:00:00+00:00',
  }
}

function unitItem(documentId: string, id: string, title: string): LearningUnitResponse {
  return {
    id,
    documentId,
    title,
    summary: '',
    keyPoints: [],
    difficulties: [],
    sourceRefs: [],
    status: 'ready',
  }
}

function noteItem(id: string, title: string) {
  return {
    id,
    title,
    bodyMarkdown: '',
    revision: 3,
    createdAt: '2026-11-13T00:00:00+00:00',
    updatedAt: '2026-11-13T00:00:00+00:00',
    deletedAt: null,
    folderId: null,
  }
}

/** 两个分区的工作区：＋ 在 pane_2 上，而焦点仍在 pane_1。 */
function twoPaneStore(): WorkspaceStore {
  const store = createWorkspaceStore()
  store.split('pane_1', 'horizontal')
  store.focusPane('pane_1')
  return store
}

function renderPicker(store: WorkspaceStore, paneId = 'pane_2') {
  return render(<OpenContentButton paneId={paneId} store={store} />)
}

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal')
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close')

beforeEach(() => {
  // 只补原生方法本身（沿用 `MobileNavigation.focus.test.tsx` 的替身模式）。
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  for (const [key, descriptor] of [
    ['showModal', originalShowModal],
    ['close', originalClose],
  ] as const) {
    if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, key, descriptor)
    else delete (HTMLDialogElement.prototype as unknown as Record<string, unknown>)[key]
  }
})

/**
 * 浏览器把 Escape 变成 dialog 的 `cancel` 事件：这里派发浏览器会发的那一个事件
 * （jsdom 不实现「按键 → cancel」这一步，真实 Escape/Tab/inert 由 ego 复验）。
 */
function pressEscape(dialog: HTMLElement) {
  fireEvent(dialog, new Event('cancel', { cancelable: true }))
}

describe('打开内容（＋）', () => {
  it('读取中先说读取中，不把「还没回来」显示成「没有内容」', async () => {
    let release = () => {}
    const gate = new Promise<void>((resolve) => {
      release = () => resolve()
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        await gate
        const path = new URL(String(input)).pathname
        const body = path === '/api/documents' ? { documents: [], total: 0 } : { items: [], total: 0 }
        return new Response(JSON.stringify(body), { status: 200 })
      }),
    )

    renderPicker(twoPaneStore())
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))

    expect(screen.getByTestId('open-content-documents-loading')).toBeInTheDocument()
    expect(screen.getByTestId('open-content-notes-loading')).toBeInTheDocument()
    expect(screen.queryByTestId('open-content-documents-empty')).toBeNull()

    release()
    await waitFor(() => expect(screen.queryByTestId('open-content-documents-loading')).toBeNull())
    expect(screen.getByTestId('open-content-documents-empty')).toBeInTheDocument()
  })

  it('列出资料与笔记的真实名称，类型分开，资料标出下一步是选单元', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_1', '算法导论')], total: 1 } }
      if (path === '/api/notes') return { body: { items: [noteItem('note_1', '区间减半')], total: 1 } }
      return { status: 404, body: { detail: 'not found' } }
    })

    renderPicker(twoPaneStore())
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))

    const dialog = await screen.findByTestId('open-content-dialog')
    // 走的是原生 `showModal()`（`open` 由原生方法设置），不是自绘遮罩层。
    expect(dialog.tagName).toBe('DIALOG')
    expect(dialog).toHaveAttribute('open')
    expect(within(dialog).getByRole('heading', { name: '打开内容' })).toBeInTheDocument()
    const documentRow = within(dialog).getByTestId('open-content-document-doc_1')
    expect(documentRow).toHaveTextContent('算法导论')
    expect(documentRow).toHaveTextContent('选择单元')
    expect(within(dialog).getByTestId('open-content-note-note_1')).toHaveTextContent('区间减半')
    expect(within(dialog).getByRole('region', { name: '资料' })).toBeInTheDocument()
    expect(within(dialog).getByRole('region', { name: '笔记' })).toBeInTheDocument()
  })

  it('选笔记：开在这个分区（不是焦点分区），内容带 revision，面板关闭、焦点回到 ＋', async () => {
    const calls = stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') return { body: { items: [noteItem('note_9', '二分查找')], total: 1 } }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })
    fireEvent.click(trigger)
    fireEvent.click(await screen.findByTestId('open-content-note-note_9'))

    const layout = store.getSnapshot().layout
    expect(layout.panes.pane_2!.tabs.map((tab) => tab.content)).toEqual([
      { kind: 'note', id: 'note_9', revision: 3 },
    ])
    expect(layout.panes.pane_1!.tabs).toEqual([])
    expect(store.getSnapshot().focusedPaneId).toBe('pane_2')
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    await waitFor(() => expect(trigger).toHaveFocus())
    // 只读：整个流程没有写请求。
    expect(calls.every((call) => call.method === 'GET')).toBe(true)
  })

  it('资料是两步：先选资料，再选它自己的学习单元，打开 reading 引用', async () => {
    const calls = stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_7', '算法导论')], total: 1 } }
      if (path === '/api/notes') return { body: { items: [], total: 0 } }
      if (path === '/api/documents/doc_7/learning-units') {
        return { body: { documentId: 'doc_7', units: [unitItem('doc_7', 'unit_4', '二分查找')], total: 1 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))
    fireEvent.click(await screen.findByTestId('open-content-document-doc_7'))

    // 第二步只说这份资料，并且能返回上一级。
    expect(await screen.findByRole('heading', { name: '算法导论' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('open-content-unit-unit_4'))

    expect(store.getSnapshot().layout.panes.pane_2!.tabs.map((tab) => tab.content)).toEqual([
      { kind: 'reading', documentId: 'doc_7', unitId: 'unit_4' },
    ])
    expect(calls.some((call) => call.path === '/api/documents/doc_7/learning-units')).toBe(true)
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
  })

  it('返回上一级不打开任何东西', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_7', '算法导论')], total: 1 } }
      if (path === '/api/notes') return { body: { items: [noteItem('note_1', '区间减半')], total: 1 } }
      if (path === '/api/documents/doc_7/learning-units') {
        return { body: { documentId: 'doc_7', units: [unitItem('doc_7', 'unit_4', '二分查找')], total: 1 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))
    fireEvent.click(await screen.findByTestId('open-content-document-doc_7'))
    await screen.findByTestId('open-content-unit-unit_4')

    fireEvent.click(screen.getByRole('button', { name: '返回' }))

    expect(await screen.findByTestId('open-content-note-note_1')).toHaveTextContent('区间减半')
    expect(screen.getByTestId('open-content-documents')).toBeInTheDocument()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
  })

  it('空列表说明还没有内容，不是读取失败', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') return { body: { items: [], total: 0 } }
      return { status: 404, body: { detail: 'not found' } }
    })

    renderPicker(twoPaneStore())
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))

    const documentsEmpty = await screen.findByTestId('open-content-documents-empty')
    expect(documentsEmpty).toHaveTextContent('还没有资料')
    // 空态把用户指向「资料库」（`docs/UX_BASELINE.md` §用户可见术语）。
    expect(documentsEmpty).toHaveTextContent('先在资料库导入一份')
    expect(documentsEmpty).not.toHaveTextContent('资料中心')
    expect(screen.getByTestId('open-content-notes-empty')).toHaveTextContent('还没有笔记')
    expect(screen.queryByTestId('open-content-documents-error')).toBeNull()
  })

  it('一份列表失败只影响它自己：另一份照常列出，并且可以重试', async () => {
    let noteAttempt = 0
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_1', '算法导论')], total: 1 } }
      if (path === '/api/notes') {
        noteAttempt += 1
        if (noteAttempt === 1) return { status: 500, body: { detail: '笔记库不可用' } }
        return { body: { items: [noteItem('note_1', '区间减半')], total: 1 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    renderPicker(twoPaneStore())
    fireEvent.click(screen.getByRole('button', { name: '打开内容' }))

    const failure = await screen.findByTestId('open-content-notes-error')
    expect(failure).toHaveAttribute('role', 'alert')
    expect(failure).toHaveTextContent('笔记读取失败')
    expect(failure).toHaveTextContent('笔记库不可用')
    // 失败不被说成空。
    expect(screen.queryByTestId('open-content-notes-empty')).toBeNull()
    // 资料那一份不受影响。
    expect(screen.getByTestId('open-content-document-doc_1')).toBeInTheDocument()

    fireEvent.click(within(failure).getByRole('button', { name: '重试' }))
    expect(await screen.findByTestId('open-content-note-note_1')).toHaveTextContent('区间减半')
  })

  it('Escape 取消：不改动布局，焦点回到 ＋', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') return { body: { items: [noteItem('note_1', '区间减半')], total: 1 } }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })
    fireEvent.click(trigger)
    await screen.findByTestId('open-content-note-note_1')

    pressEscape(screen.getByTestId('open-content-dialog'))

    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('关闭按钮与点击遮罩都不打开内容', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') return { body: { items: [noteItem('note_1', '区间减半')], total: 1 } }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })

    fireEvent.click(trigger)
    await screen.findByTestId('open-content-note-note_1')
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    await waitFor(() => expect(trigger).toHaveFocus())

    fireEvent.click(trigger)
    const dialog = await screen.findByTestId('open-content-dialog')
    // 原生 modal 的遮罩点击落在 dialog 自己身上（`::backdrop` 不是元素）。
    fireEvent.click(dialog)
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
  })
})

describe('层级切换后的键盘可达性（焦点陷阱不能断）', () => {
  it('进入资料二级后焦点落在新层可用控件上，Escape 仍能取消并回到 ＋', async () => {
    const user = userEvent.setup()
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_7', '算法导论')], total: 1 } }
      if (path === '/api/notes') return { body: { items: [], total: 0 } }
      if (path === '/api/documents/doc_7/learning-units') {
        return { body: { documentId: 'doc_7', units: [unitItem('doc_7', 'unit_4', '二分查找')], total: 1 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })
    await user.click(trigger)

    // 真实 DOM 焦点：被点的那一行会卸载，焦点必须被交到新层里的可用控件。
    await user.click(await screen.findByTestId('open-content-document-doc_7'))
    await screen.findByTestId('open-content-unit-unit_4')
    const dialog = screen.getByTestId('open-content-dialog')
    expect(document.activeElement).not.toBe(document.body)
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
    expect(screen.getByRole('button', { name: '返回' })).toHaveFocus()

    // 关闭这件事仍然要真的经过 dialog 自己的原生路径（`cancel`）。
    pressEscape(dialog)
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('从二级返回一级后焦点回到原来那份资料上，Escape 仍可取消', async () => {
    const user = userEvent.setup()
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [docItem('doc_7', '算法导论')], total: 1 } }
      if (path === '/api/notes') return { body: { items: [], total: 0 } }
      if (path === '/api/documents/doc_7/learning-units') {
        return { body: { documentId: 'doc_7', units: [unitItem('doc_7', 'unit_4', '二分查找')], total: 1 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })
    await user.click(trigger)
    await user.click(await screen.findByTestId('open-content-document-doc_7'))
    await screen.findByTestId('open-content-unit-unit_4')

    await user.click(screen.getByRole('button', { name: '返回' }))

    const row = await screen.findByTestId('open-content-document-doc_7')
    expect(row).toHaveFocus()
    // 这一行仍然在 dialog 的 Tab 顺序里（往回一步就是头部的「关闭」）。整圈的
    // Tab 遏制是原生 modal 的行为，jsdom 不实现，由 ego 在浏览器里复验。
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: '关闭' })).toHaveFocus()

    pressEscape(screen.getByTestId('open-content-dialog'))
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
  })
})

describe('笔记超过一页：保留 total，显式加载更多', () => {
  function manyNotes(count: number) {
    return Array.from({ length: count }, (_, index) => noteItem(`note_${index + 1}`, `笔记 ${index + 1}`))
  }

  it('51 篇笔记：先给 50 条 + 总数，加载更多按 offset 续读并按 id 去重', async () => {
    const all = manyNotes(51)
    const calls = stubBackend((path, _method, url) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        const limit = Number(url.searchParams.get('limit') ?? '50')
        // 第二页故意重发第一条（与旧页重复），并把它重复一次（新页内部重复）：
        // 合并要按 id 去重两种都不能画两遍。
        const items =
          offset === 0 ? all.slice(0, limit) : [all[0]!, ...all.slice(offset, offset + limit), all[50]!]
        return { body: { items, total: all.length, limit, offset } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const user = userEvent.setup()
    renderPicker(twoPaneStore())
    await user.click(screen.getByRole('button', { name: '打开内容' }))

    const dialog = await screen.findByTestId('open-content-dialog')
    expect(within(dialog).getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(50)

    const more = await within(dialog).findByTestId('open-content-notes-more')
    expect(more).toHaveTextContent('50')
    expect(more).toHaveTextContent('51')
    await user.click(more)

    await waitFor(() =>
      expect(within(dialog).getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(51),
    )
    expect(within(dialog).queryByTestId('open-content-notes-more')).toBeNull()
    const pageCalls = calls.filter((call) => call.path === '/api/notes')
    expect(pageCalls).toHaveLength(2)
    expect(pageCalls[0]!.query.get('offset')).toBeNull()
    expect(pageCalls[1]!.query.get('offset')).toBe('50')
    expect(pageCalls[1]!.query.get('limit')).toBe('50')
  })

  it('加载更多失败：说失败并可重试，不把剩下的 1 条说成不存在', async () => {
    const all = manyNotes(51)
    let moreAttempt = 0
    stubBackend((path, _method, url) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        if (offset === 0) return { body: { items: all.slice(0, 50), total: all.length, limit: 50, offset: 0 } }
        moreAttempt += 1
        if (moreAttempt === 1) return { status: 500, body: { detail: '分页读取失败' } }
        return { body: { items: all.slice(50), total: all.length, limit: 50, offset: 50 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const user = userEvent.setup()
    renderPicker(twoPaneStore())
    await user.click(screen.getByRole('button', { name: '打开内容' }))
    await user.click(await screen.findByTestId('open-content-notes-more'))

    const failure = await screen.findByTestId('open-content-notes-more-error')
    expect(failure).toHaveAttribute('role', 'alert')
    expect(failure).toHaveTextContent('分页读取失败')
    // 已经读到的那一页还在，且入口仍可用（同一个按钮改成「重试」，焦点不丢）。
    expect(screen.getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(50)
    expect(screen.getByTestId('open-content-notes-more')).toHaveTextContent('重试')

    await user.click(screen.getByTestId('open-content-notes-more'))
    await waitFor(() => expect(screen.getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(51))
  })

  it('加载完最后一页（footer 消失）后焦点不丢：Escape 仍能关闭并回到 ＋', async () => {
    const all = manyNotes(51)
    stubBackend((path, _method, url) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        const items = offset === 0 ? all.slice(0, 50) : all.slice(offset)
        return { body: { items, total: all.length, limit: 50, offset } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const user = userEvent.setup()
    const store = twoPaneStore()
    renderPicker(store)
    const trigger = screen.getByRole('button', { name: '打开内容' })
    await user.click(trigger)
    await user.click(await screen.findByTestId('open-content-notes-more'))

    await waitFor(() =>
      expect(screen.getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(51),
    )
    // 全部读完了，footer 连同按钮一起消失：焦点必须交给 dialog 里还在的控件。
    expect(screen.queryByTestId('open-content-notes-more')).toBeNull()
    const dialog = screen.getByTestId('open-content-dialog')
    expect(document.activeElement).not.toBe(document.body)
    expect(dialog).toContainElement(document.activeElement as HTMLElement)

    // 焦点在 body 时就收不到这一步（cancel 派发在 dialog 上也不会冒泡到别处）。
    pressEscape(dialog)
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(store.getSnapshot().layout.panes.pane_2!.tabs).toEqual([])
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('取消时在途的分页请求不串到下一次打开', async () => {
    const all = manyNotes(51)
    let releaseMore = () => {}
    let moreGate = new Promise<void>((resolve) => {
      releaseMore = () => resolve()
    })
    stubBackend((path, _method, url) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') {
        const offset = Number(url.searchParams.get('offset') ?? '0')
        if (offset === 0) return { body: { items: all.slice(0, 50), total: all.length, limit: 50, offset: 0 } }
        return { status: 200, body: { items: all.slice(50), total: all.length, limit: 50, offset: 50 } }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    const user = userEvent.setup()
    renderPicker(twoPaneStore())
    const trigger = screen.getByRole('button', { name: '打开内容' })
    await user.click(trigger)
    await screen.findByTestId('open-content-notes-more')

    // 让第二次请求挂住，然后取消（Escape）并重新打开。
    const realFetch = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(String(input))
        if (url.pathname === '/api/notes' && url.searchParams.get('offset') === '50') {
          await moreGate
        }
        return realFetch(input as RequestInfo, init)
      }),
    )
    await user.click(screen.getByTestId('open-content-notes-more'))
    expect(screen.getByTestId('open-content-notes-more')).toHaveTextContent('正在加载更多')
    pressEscape(screen.getByTestId('open-content-dialog'))
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()

    await user.click(trigger)
    const dialog = await screen.findByTestId('open-content-dialog')
    expect(within(dialog).getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(50)
    expect(within(dialog).getByTestId('open-content-notes-more')).toBeInTheDocument()

    // 旧请求回来时，新一次打开不能被它改写。
    releaseMore()
    await waitFor(() => expect(within(dialog).getAllByTestId(/^open-content-note-note_\d+$/)).toHaveLength(50))
    moreGate = new Promise<void>(() => {})
    expect(within(dialog).getByTestId('open-content-notes-more')).toBeInTheDocument()
  })
})
