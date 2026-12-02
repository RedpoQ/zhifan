/**
 * 顶部标签栏（切片 T1）：单分区时内容标签画进中央顶栏，＋ 打开资料/笔记。
 *
 * 这份用例只用**改前就存在**的入口：`AppShell`、`workspaceStore` 的
 * `openTab/closeTab/split/closePane`、`reportTabTitle`，以及真实路由与可见控件。
 * 断言的是可观察结果——`[role=tablist]` 在不在 `shell-topbar` 里、有没有第二条、
 * ＋ 选中的内容有没有进对分区，不是内部实现细节。
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetTabTitles, reportTabTitle } from '@/components/workspace-host/tab-titles'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function PageStub() {
  return (
    <>
      <h1>页面正文</h1>
      <Link to="/learning">回到工作区</Link>
    </>
  )
}

function renderShell(path = '/learning') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<PageStub />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

function topbar(): HTMLElement {
  return screen.getByTestId('shell-topbar')
}

/**
 * 内容标签条自己带 `aria-label="分区标签…"`（见 `TabStrip`）。
 *
 * 侧栏的「我的学习筛选」也是一条 `[role="tablist"]`，而且移动导航抽屉把它渲染在同一个
 * `header` 里（抽屉关闭时不可访问，但原始 DOM 查询仍能命中）。所以这里的断言一律
 * 用这个可访问名限定内容标签条，不用笼统的 `[role="tablist"]`——否则侧栏筛选会被
 * 算成「第二条标签条」。
 */
const CONTENT_TABLIST = '[role="tablist"][aria-label^="分区标签"]'
const CONTENT_TABLIST_NAME = /^分区标签/

function topbarTablist(): HTMLElement | null {
  return topbar().querySelector(CONTENT_TABLIST)
}

function contentTablists(): HTMLElement[] {
  return screen.getAllByRole('tablist', { name: CONTENT_TABLIST_NAME })
}

type Reply = { status?: number; body: unknown }

/** 只回答必要路径；其余返回 404，让视图自己走「加载失败」占位（不静默假装成功）。 */
function stubBackend(reply: (path: string) => Reply = () => ({ status: 404, body: { detail: 'not found' } })) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input))
      calls.push(url.pathname)
      const response = reply(url.pathname)
      return new Response(JSON.stringify(response.body), {
        status: response.status ?? 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
  return calls
}

function documentFixture(id: string, title: string) {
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

function unitFixture(documentId: string, id: string, title: string) {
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

function noteRecord(id: string, title: string) {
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

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal')
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close')

beforeEach(() => {
  resetChromeLayout()
  resetTabTitles()
  workspaceStore.reset()
  // 「打开内容」面板是原生 `<dialog>`：jsdom 不实现 showModal/close，按
  // `MobileNavigation.focus.test.tsx` 的模式只补这两个方法（真实模态行为由 ego 复验）。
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

describe('中央顶栏里的内容标签', () => {
  it('单分区：标签只有一条，且画在顶栏里，分区卡片不再重复', () => {
    renderShell('/learning')
    act(() => {
      workspaceStore.openTab({ kind: 'document', id: 'doc_top' })
    })

    const lists = contentTablists()
    expect(lists).toHaveLength(1)
    expect(topbar()).toContainElement(lists[0]!)

    // 分区卡片里没有第二条标签条。
    const pane = screen.getByTestId('workspace-pane-pane_1')
    expect(pane.querySelector(CONTENT_TABLIST)).toBeNull()

    // 标签与面板的 ARIA 关联没有因为换容器而断掉。
    const tab = within(topbar()).getByRole('tab')
    expect(tab).toHaveAttribute('aria-controls', 'pane_1-panel')
    expect(document.getElementById('pane_1-panel')).not.toBeNull()

    // 仍是紧凑一层，不是被标签撑高的第二行。
    expect(topbar().className).toContain('md:h-9')
  })

  it('多个标签不换行，改为横向滚动', () => {
    renderShell('/learning')
    act(() => {
      for (let index = 0; index < 6; index += 1) {
        workspaceStore.openTab({ kind: 'document', id: `doc_${index}` })
      }
    })

    const list = within(topbar()).getByRole('tablist')
    expect(list.className).toContain('overflow-x-auto')
    expect(list.className).not.toContain('flex-wrap')
    expect(within(list).getAllByRole('tab')).toHaveLength(6)
  })

  it('标题加载完成后顶栏标签用真实标题替换占位', () => {
    renderShell('/learning')
    act(() => {
      workspaceStore.openTab({ kind: 'note', id: 'note_title', revision: 2 })
    })

    const tab = () => within(topbar()).getByRole('tab')
    expect(tab()).toHaveAttribute('data-title-state', 'pending')

    act(() => {
      reportTabTitle({ kind: 'note', id: 'note_title' }, '二分查找笔记')
    })
    expect(tab()).toHaveTextContent('二分查找笔记')
    expect(tab()).toHaveAttribute('data-title-state', 'loaded')
  })

  it('关闭最后一个标签后顶栏只剩打开入口，不出现空标签行', () => {
    renderShell('/learning')
    let tabId = ''
    act(() => {
      tabId = workspaceStore.openTab({ kind: 'document', id: 'doc_only' })
    })

    act(() => {
      workspaceStore.closeTab(tabId)
    })

    expect(screen.queryAllByRole('tablist', { name: CONTENT_TABLIST_NAME })).toHaveLength(0)
    expect(topbarTablist()).toBeNull()
    expect(within(topbar()).getByRole('button', { name: '打开内容' })).toBeInTheDocument()
    // 空分区提示不搬到顶栏里重复说一遍。
    expect(within(topbar()).queryByText('空分区')).toBeNull()
    // 空工作区的可执行入口仍在内容区。
    expect(screen.getByRole('region', { name: '学习入口' })).toBeInTheDocument()
  })

  it('分屏后每个分区各有一条标签条、顶栏不重复；收回单分区后顶部标签恢复', () => {
    renderShell('/learning')
    let secondPane = ''
    act(() => {
      workspaceStore.openTab({ kind: 'document', id: 'doc_first' })
      secondPane = workspaceStore.split('pane_1', 'horizontal') ?? ''
      workspaceStore.openTab({ kind: 'document', id: 'doc_second' }, { paneId: secondPane })
    })

    expect(secondPane).not.toBe('')
    expect(topbarTablist()).toBeNull()
    const lists = contentTablists()
    expect(lists).toHaveLength(2)
    expect(screen.getByTestId('workspace-pane-pane_1').querySelectorAll(CONTENT_TABLIST)).toHaveLength(1)
    expect(
      screen.getByTestId(`workspace-pane-${secondPane}`).querySelectorAll(CONTENT_TABLIST),
    ).toHaveLength(1)

    act(() => {
      workspaceStore.closePane(secondPane)
    })

    const restored = contentTablists()
    expect(restored).toHaveLength(1)
    expect(topbar()).toContainElement(restored[0]!)
    expect(within(topbar()).getByRole('tab')).toHaveAttribute('data-content-id', 'doc_first')
  })

  it('离开工作区后顶栏不再画标签，回到工作区恢复同一条', () => {
    renderShell('/learning')
    act(() => {
      workspaceStore.openTab({ kind: 'document', id: 'doc_keep' })
    })
    expect(topbarTablist()).not.toBeNull()

    // 侧栏只剩一级入口「开始新学习」（b0cfd3e7 删掉了资料库/历史笔记两个工具入口），
    // 从这里点出去同样离开工作区。/notes 仍可从命令面板与页面内入口到达。
    fireEvent.click(document.querySelector('aside.shell-sidebar a[data-nav-id="threads"]') as HTMLElement)
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    expect(topbarTablist()).toBeNull()

    fireEvent.click(screen.getByRole('link', { name: '回到工作区' }))
    expect(screen.getByTestId('workspace-shell')).not.toHaveAttribute('hidden')
    expect(topbarTablist()).not.toBeNull()
    expect(within(topbar()).getByRole('tab')).toHaveAttribute('data-content-id', 'doc_keep')
  })

  it('顶栏的「打开内容」选中笔记后，标签出现在顶栏并激活这份笔记', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') return { body: { documents: [], total: 0 } }
      if (path === '/api/notes') {
        return {
          body: { items: [noteRecord('note_open', '区间减半')], total: 1, limit: 50, offset: 0 },
        }
      }
      if (path === '/api/notes/note_open') return { body: noteRecord('note_open', '区间减半') }
      return { status: 404, body: { detail: 'not found' } }
    })

    renderShell('/learning')
    const trigger = within(topbar()).getByRole('button', { name: '打开内容' })
    fireEvent.click(trigger)

    fireEvent.click(await screen.findByTestId('open-content-note-note_open'))

    const pane = workspaceStore.getSnapshot().layout.panes.pane_1!
    expect(pane.tabs.map((tab) => tab.content)).toEqual([
      { kind: 'note', id: 'note_open', revision: 3 },
    ])
    expect(screen.queryByTestId('open-content-dialog')).toBeNull()
    expect(within(topbar()).getByRole('tab')).toHaveAttribute('data-content-kind', 'note')
    expect(topbar()).toContainElement(screen.getByTestId(`workspace-tab-${pane.tabs[0]!.tabId}`))
  })

  it('＋ 选中学习单元后，顶栏标签显示所选单元名，而不是通用的「阅读」', async () => {
    stubBackend((path) => {
      if (path === '/api/documents') {
        return { body: { documents: [documentFixture('doc_7', '算法导论')], total: 1 } }
      }
      if (path === '/api/notes') return { body: { items: [], total: 0 } }
      if (path === '/api/documents/doc_7/learning-units') {
        return {
          body: { documentId: 'doc_7', units: [unitFixture('doc_7', 'unit_4', '二分查找')], total: 1 },
        }
      }
      return { status: 404, body: { detail: 'not found' } }
    })

    renderShell('/learning')
    fireEvent.click(within(topbar()).getByRole('button', { name: '打开内容' }))
    fireEvent.click(await screen.findByTestId('open-content-document-doc_7'))
    fireEvent.click(await screen.findByTestId('open-content-unit-unit_4'))

    const tab = within(topbar()).getByRole('tab')
    expect(tab).toHaveAttribute('data-content-kind', 'reading')
    // 选中时就已经知道这份单元叫什么：标签不该停在 kind 名 + pending 上。
    expect(tab).toHaveTextContent('二分查找')
    expect(tab).toHaveAttribute('data-title-state', 'loaded')
  })

  it('顶栏纵向滚轮映射为横向滚动：只在真的溢出、且这个方向还有空间时接管', () => {
    renderShell('/learning')
    act(() => {
      for (let index = 0; index < 9; index += 1) {
        workspaceStore.openTab({ kind: 'document', id: `doc_wheel_${index}` })
      }
    })

    const list = within(topbar()).getByRole('tablist')
    const geometry = { scrollLeft: 0, scrollWidth: 900, clientWidth: 300 }
    Object.defineProperty(list, 'scrollWidth', { configurable: true, get: () => geometry.scrollWidth })
    Object.defineProperty(list, 'clientWidth', { configurable: true, get: () => geometry.clientWidth })
    Object.defineProperty(list, 'scrollLeft', {
      configurable: true,
      get: () => geometry.scrollLeft,
      set: (value: number) => {
        geometry.scrollLeft = value
      },
    })

    // 纵向滚轮 → 横向位移，并 preventDefault（局部原生监听，非 passive）。
    const wheel = new WheelEvent('wheel', { deltaY: 120, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(wheel)).toBe(false)
    expect(geometry.scrollLeft).toBe(120)

    // Ctrl + 滚轮是缩放：不接管。
    const zoom = new WheelEvent('wheel', { deltaY: 120, ctrlKey: true, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(zoom)).toBe(true)
    expect(geometry.scrollLeft).toBe(120)

    // 横向手势（触控板横扫）：交给浏览器原生横向滚动。
    const swipe = new WheelEvent('wheel', { deltaX: 120, deltaY: 0, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(swipe)).toBe(true)
    expect(geometry.scrollLeft).toBe(120)

    // 已经滚到右边界：把滚动交回外层，不吞掉页面滚动。
    geometry.scrollLeft = 600
    const atEdge = new WheelEvent('wheel', { deltaY: 120, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(atEdge)).toBe(true)
    expect(geometry.scrollLeft).toBe(600)

    // 没有溢出：不劫持。
    geometry.scrollWidth = 300
    const noOverflow = new WheelEvent('wheel', { deltaY: 120, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(noOverflow)).toBe(true)
    expect(geometry.scrollLeft).toBe(600)
  })

  it('分屏分区的标签条不接管滚轮（滚轮映射只属于顶栏）', () => {
    renderShell('/learning')
    let secondPane = ''
    act(() => {
      workspaceStore.openTab({ kind: 'document', id: 'doc_pane_1' })
      secondPane = workspaceStore.split('pane_1', 'horizontal') ?? ''
      workspaceStore.openTab({ kind: 'document', id: 'doc_pane_2' }, { paneId: secondPane })
    })

    const list = screen
      .getByTestId('workspace-pane-pane_1')
      .querySelector<HTMLElement>('[role="tablist"]') as HTMLElement
    expect(list).not.toBeNull()
    Object.defineProperty(list, 'scrollWidth', { configurable: true, get: () => 900 })
    Object.defineProperty(list, 'clientWidth', { configurable: true, get: () => 300 })

    const wheel = new WheelEvent('wheel', { deltaY: 120, cancelable: true, bubbles: true })
    expect(list.dispatchEvent(wheel)).toBe(true)
  })

  it('半屏宽度（760px–1000px）收紧顶栏密度并省略「跳转」冗余文字', () => {
    const prevWidth = window.innerWidth
    try {
      window.innerWidth = 900
      renderShell('/learning')
      const bar = topbar()
      expect(bar).toHaveAttribute('data-compact', 'true')
      expect(within(bar).getByRole('button', { name: '快速跳转' })).toBeInTheDocument()
      expect(within(bar).queryByText('跳转')).not.toBeInTheDocument()
      expect(within(bar).getByTestId('command-palette-shortcut')).toBeInTheDocument()
    } finally {
      window.innerWidth = prevWidth
    }
  })
})
