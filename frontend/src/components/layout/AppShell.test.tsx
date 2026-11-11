import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { createMemoryRouter, Link, MemoryRouter, Outlet, Route, RouterProvider, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { saveCurrentDocumentId, saveCurrentLearningUnit } from '@/lib/document-session'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function PageStub() {
  return (
    <>
      <h1>页面正文</h1>
      <header>工作台自有标题</header>
      <footer className="fixed">工作台自有操作</footer>
      <Link to="/learning">回到工作区</Link>
    </>
  )
}

function renderShell(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route element={<AppShell />}><Route path="*" element={<PageStub />} /></Route></Routes></MemoryRouter>)
}

const PRIMARY_LINKS = [
  ['概览', '/'],
  ['笔记', '/notes'],
  ['目标', '/goals'],
  ['复习', '/review'],
] as const

function expectPrimaryNav(nav: HTMLElement) {
  const links = within(nav)
  expect(links.getAllByRole('link')).toHaveLength(PRIMARY_LINKS.length)
  for (const [label, href] of PRIMARY_LINKS) {
    expect(links.getByRole('link', { name: label })).toHaveAttribute('href', href)
  }
  // 设置是全局低频入口，固定底部，不属于一级导航。
  expect(links.queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
  // 冻结 IA：没有第五个“学习/内容库/OpenUI”入口。
  expect(links.queryByRole('link', { name: '学习' })).not.toBeInTheDocument()
  expect(nav.querySelector('a[href="/learning"]')).toBeNull()
}

function expectSettingsInFooter(sidebar: HTMLElement) {
  const footer = sidebar.querySelector('footer')!
  expect(within(footer).getByRole('link', { name: '设置' })).toHaveAttribute('href', '/settings')
  expect(footer).toHaveTextContent('v-test')
}

beforeEach(() => {
  localStorage.clear()
  workspaceStore.reset()
  resetChromeLayout()
  resetRememberedSection()
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open') } })
})

describe('AppShell four-item navigation', () => {
  it('renders exactly the four primary entries from the manifest with settings in the bottom region', () => {
    const { container } = renderShell('/')
    const desktop = screen.getByRole('navigation', { name: '主导航' })
    expectPrimaryNav(desktop)
    expectSettingsInFooter(container.querySelector('aside.shell-sidebar') as HTMLElement)
  })

  it('collapses the desktop rail without losing labels, hrefs or the settings entry', () => {
    saveCurrentDocumentId('stale-storage-doc')
    saveCurrentLearningUnit('doc-url', 'unit-1')
    const { container } = renderShell('/learning')

    fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')
    // 折叠后侧栏就是图标栏宽度（split tree 比例 0，只能落在最小宽度上）。
    expect(container.querySelector('.app-shell')).toHaveStyle('--shell-sidebar-width: 48px')
    const desktop = screen.getByRole('navigation', { name: '主导航' })
    expectPrimaryNav(desktop)
    for (const [label] of PRIMARY_LINKS) {
      expect(within(desktop).getByRole('link', { name: label })).toHaveAttribute('title', label)
    }

    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('mirrors the same four entries inside the native mobile dialog', () => {
    renderShell('/goals')
    fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
    const dialog = screen.getByRole('dialog', { name: '导航' })
    expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
    const mobileNav = within(dialog).getByRole('navigation', { name: '窄屏主导航' })
    expectPrimaryNav(mobileNav)
    const settings = within(dialog).getByRole('link', { name: '设置' })
    expect(settings).toHaveAttribute('href', '/settings')
    expect(mobileNav.contains(settings)).toBe(false)

    settings.focus()
    fireEvent.keyDown(settings, { key: 'Tab' })
    expect(within(dialog).getByRole('button', { name: '关闭导航' })).toHaveFocus()
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭导航' }))
    expect(screen.getByRole('button', { name: '打开导航' })).toHaveFocus()
  })

  it.each([
    ['/', '概览'],
    ['/goals', '目标'],
    ['/review', '复习'],
    ['/notes', '笔记'],
    ['/settings', '设置'],
    // 旧复习队列显式归属“复习”。
    ['/weakness', '复习'],
    ['/weakness/document/doc-1', '复习'],
    // 中央工作区与资料/阅读/回忆/兼容工作台不归属任何一级分区：
    // 冷启动没有 sticky 记忆时回落到“概览”，而不是被硬说成某个分区。
    ['/learning', '概览'],
    ['/upload', '概览'],
    ['/analysis/doc-1', '概览'],
    ['/read/doc-1/unit-1', '概览'],
    ['/reading/doc-1/unit-1', '概览'],
    ['/recall/doc-1/unit-1', '概览'],
    ['/study/doc-1', '概览'],
    ['/history/doc-1/attempt-1', '概览'],
  ])('marks %s as active under %s', (path, label) => {
    saveCurrentDocumentId('doc-1')
    const { container } = renderShell(path)
    const mainNav = screen.getByRole('navigation', { name: '主导航' })
    // 窄屏抽屉的同一份导航也在 DOM 中，所以只在当前视口的主导航内断言。
    const current = mainNav.querySelectorAll('a[aria-current="page"]')
    if (label === '设置') {
      expect(current).toHaveLength(0)
      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      expect(within(sidebar.querySelector('footer') as HTMLElement).getByRole('link', { name: '设置' })).toHaveAttribute('aria-current', 'page')
      return
    }
    expect(current).toHaveLength(1)
    expect(current[0]?.textContent).toContain(label)
  })

  it('keeps the workbench header/footer and hides the global top bar on /study', () => {
    const { container } = renderShell('/study/doc-url')
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-study', 'true')
    expect(screen.getByText('工作台自有标题')).toBeInTheDocument()
    expect(screen.getByText('工作台自有操作')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '返回启动器' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '打开导航' })).toBeInTheDocument()
    // 兼容工作台没有内容顶栏，所以 Agent 入口留在右侧窄栏，而不是盖住页面自己的进度条。
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(screen.getByRole('button', { name: '打开 Agent' })).toBeInTheDocument()
  })

  it('keeps the legacy review queue reachable without a second first-level entry', () => {
    renderShell('/weakness/document/doc-url')
    const nav = screen.getByRole('navigation', { name: '主导航' })
    expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
    // 旧复习队列仍在（页面正文渲染出来了），但顶栏不再重复页面名（UX 审计 V4）：
    // 页面名的唯一所有者是内容里的 `PageHeader`。
    expect(screen.getByRole('heading', { level: 1, name: '页面正文' })).toBeInTheDocument()
    expect(screen.queryByText('旧复习队列')).not.toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: '复习' })).toHaveAttribute('aria-current', 'page')
  })
})

describe('AppShell sticky navigation for paths outside the four sections', () => {
  it('keeps highlighting the last visited primary section on workspace and legacy routes', async () => {
    const router = createMemoryRouter([
      {
        element: <AppShell />,
        children: [{ path: '/', element: <><Outlet /><Link to="/learning">回到工作区</Link></> }, { path: '*', element: <p>正文</p> }],
      },
    ], { initialEntries: ['/review'] })
    render(<RouterProvider router={router} />)

    const activeLabel = () => screen.getByRole('navigation', { name: '主导航' }).querySelector('a[aria-current="page"]')?.textContent
    expect(activeLabel()).toBe('复习')

    // 中央工作区不归属任何一级分区：高亮保持上一次真实访问的“复习”。
    await act(async () => { await router.navigate('/learning') })
    expect(activeLabel()).toBe('复习')

    // 旧资料路由同理。
    await act(async () => { await router.navigate('/analysis/doc-1') })
    expect(activeLabel()).toBe('复习')

    // 真正访问另一个一级分区后才改变 sticky 记忆。
    await act(async () => { await router.navigate('/notes') })
    expect(activeLabel()).toBe('笔记')

    await act(async () => { await router.navigate('/upload') })
    expect(activeLabel()).toBe('笔记')
  })

  it('falls back to the overview section on a cold start in the workspace', () => {
    renderShell('/learning')
    expect(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '概览' })).toHaveAttribute('aria-current', 'page')
  })
})

/**
 * jsdom 不实现真实滚动：用可追踪的 `scrollTop` 顶掉原型上的 getter/setter，
 * 这样断言的是「谁被复位」，而不是恒等于 0 的空判断。
 */
function trackScrollTop(element: HTMLElement) {
  let value = 0
  Object.defineProperty(element, 'scrollTop', {
    configurable: true,
    get: () => value,
    set: (next: number) => {
      value = next
    },
  })
  return {
    get: () => value,
    set: (next: number) => {
      element.scrollTop = next
    },
  }
}

describe('AppShell central scroll ownership', () => {
  it('makes the central column the only page scroller and stops the shell from growing the document', () => {
    const { container } = renderShell('/goals')
    const main = container.querySelector('main#main-content') as HTMLElement
    expect(main).not.toBeNull()
    // 唯一滚动所有者：中央列自己滚动，而不是让整页文档滚动。
    expect(main).toHaveClass('overflow-y-auto')
    expect(main).toHaveClass('flex-1')
    expect(main).toHaveClass('min-h-0')

    const shell = container.querySelector('.app-shell') as HTMLElement
    expect(shell.className).not.toMatch(/min-h-screen/)
    expect(shell).toHaveClass('overflow-hidden')
    // 页面与工作区不再自己撑 100dvh：高度由外壳的定长高度分配。
    expect(container.innerHTML).not.toMatch(/100dvh/)
  })

  it('resets the central scroll position on route change and never touches the document scroll', () => {
    const { container } = renderShell('/goals')
    const main = container.querySelector('main#main-content') as HTMLElement
    const scroll = trackScrollTop(main)
    const documentScroll = vi.spyOn(window, 'scrollTo')
    scroll.set(640)
    expect(scroll.get()).toBe(640)

    fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '概览' }))

    expect(scroll.get()).toBe(0)
    expect(documentScroll).not.toHaveBeenCalled()
    documentScroll.mockRestore()
  })
})

describe('AppShell workspace persistence', () => {
  it('keeps the workspace mounted but hidden outside /learning, and restores the same tab when returning', () => {
    const { container } = renderShell('/learning')
    const shell = container.querySelector('[data-testid="workspace-shell"]') as HTMLElement
    expect(shell).not.toBeNull()
    expect(shell).not.toHaveAttribute('hidden')

    // Open a tab, then leave the workspace navigation.
    workspaceStore.openTab({ kind: 'note', id: 'note_keep', revision: 3 })
    const tabId = workspaceStore.getSnapshot().layout.panes.pane_1!.tabs[0]!.tabId

    // 一级导航里不再有“学习”入口，但 /learning 仍可达（测试页面里的链接等同于深链接/返回）。
    fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '笔记' }))
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    // Store state lives outside the route: pane + tab survive the navigation.
    expect(workspaceStore.getSnapshot().layout.panes.pane_1!.activeTabId).toBe(tabId)

    fireEvent.click(screen.getByRole('link', { name: '回到工作区' }))
    expect(screen.getByTestId('workspace-shell')).not.toHaveAttribute('hidden')
    const pane = workspaceStore.getSnapshot().layout.panes.pane_1!
    expect(pane.tabs.map((tab) => tab.tabId)).toContain(tabId)
    expect(pane.tabs[0]!.content).toEqual({ kind: 'note', id: 'note_keep', revision: 3 })
  })

  it('shows executable empty-state entries while the workspace has no content', () => {
    renderShell('/learning')
    const entry = screen.getByRole('region', { name: '学习入口' })
    expect(within(entry).getByRole('link', { name: '导入资料' })).toHaveAttribute('href', '/upload')
    expect(within(entry).getByRole('link', { name: '打开笔记' })).toHaveAttribute('href', '/notes')
  })
})
