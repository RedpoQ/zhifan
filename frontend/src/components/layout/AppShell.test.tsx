import { fireEvent, render, screen, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { commandPaletteShortcutLabel } from '@/lib/chrome/shell-layout'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { saveCurrentDocumentId, saveCurrentLearningUnit } from '@/lib/document-session'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function PageStub() {
  return (
    <>
      <h1>页面正文</h1>
      <header data-testid="page-header">工作台自有标题</header>
      <footer data-testid="page-footer" className="fixed">工作台自有操作</footer>
      <Link to="/learning">回到工作区</Link>
    </>
  )
}

function renderShell(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route element={<AppShell />}><Route path="*" element={<PageStub />} /></Route></Routes></MemoryRouter>)
}

const PRIMARY_LINKS = [
  ['开始新学习', '/'],
] as const

/**
 * 主（桌面）导航：它是外壳侧栏里的那个 `nav`，窄屏抽屉里同一个导航是另一份。
 * 按结构定位，不靠 `aria-label` 的措辞。
 */
function primaryNav(): HTMLElement {
  const nav = document.querySelector('aside.shell-sidebar nav')
  if (!(nav instanceof HTMLElement)) throw new Error('primary nav not rendered')
  return nav
}

/** 导航抽屉的触发器（`aria-controls` 是它的结构身份）。 */
function navTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="navigation-dialog"]')
  if (!button) throw new Error('navigation trigger not rendered')
  return button
}

/** Agent 的恢复入口（同一个 `aria-controls`）。 */
function agentTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')
  if (!button) throw new Error('agent trigger not rendered')
  return button
}

/** 导航里指向某个路径的链接；断言导航 IA 用 href，不用文案。 */
function navLink(nav: HTMLElement, href: string): HTMLAnchorElement {
  const link = nav.querySelector<HTMLAnchorElement>(`a[href="${href}"]`)
  if (!link) throw new Error(`nav link ${href} not rendered`)
  return link
}

/** 工作区空态：它有自己的 region 名字（无障碍名，保留）。 */
const WORKSPACE_ENTRY = '学习入口'


function expectPrimaryNav(nav: HTMLElement) {
  const links = within(nav)
  expect(links.getAllByRole('link')).toHaveLength(PRIMARY_LINKS.length)
  for (const [label, href] of PRIMARY_LINKS) {
    expect(links.getByRole('link', { name: label })).toHaveAttribute('href', href)
  }
  // 设置是全局低频入口，固定底部，不属于一级导航（按 href 判，不按文案判）。
  expect(links.queryByRole('link', { name: /^settings$/i })).not.toBeInTheDocument()
  expect(nav.querySelector('a[href="/settings"]')).toBeNull()
  // 冻结 IA：没有第五个“学习/内容库/OpenUI”入口。
  const hrefs = links.getAllByRole('link').map((link) => link.getAttribute('href'))
  expect(hrefs).not.toContain('/learning')
  expect(nav.querySelector('a[href="/learning"]')).toBeNull()
}

function expectSettingsInFooter(sidebar: HTMLElement) {
  const footer = sidebar.querySelector('footer')!
  expect(footer.querySelector('a[href="/settings"]')).not.toBeNull()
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
    const desktop = primaryNav()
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
    const desktop = primaryNav()
    expectPrimaryNav(desktop)
    // 折叠后每个一级入口的控件名仍保留（无障碍名来自同一份 manifest）。
    for (const [label, href] of PRIMARY_LINKS) {
      expect(navLink(desktop, href)).toHaveAttribute('title', label)
    }

    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('mirrors the same four entries inside the native mobile dialog', () => {
    renderShell('/goals')
    fireEvent.click(navTrigger())
    const dialog = screen.getByRole('dialog')
    const closeButton = within(dialog).getByRole('button', { name: /关闭/ })
    expect(closeButton).toHaveFocus()
    const mobileNav = within(dialog).getByRole('navigation')
    expectPrimaryNav(mobileNav)
    const settings = dialog.querySelector<HTMLAnchorElement>('a[href="/settings"]')
    expect(settings).not.toBeNull()
    expect(mobileNav.contains(settings)).toBe(false)

    settings!.focus()
    fireEvent.keyDown(settings!, { key: 'Tab' })
    expect(closeButton).toHaveFocus()
    fireEvent.click(closeButton)
    expect(navTrigger()).toHaveFocus()
  })

  it.each([
    ['/', '开始新学习'],
    ['/threads/t-1', '开始新学习'],
    ['/settings', '设置'],
    ['/learning', '开始新学习'],
    ['/upload', '开始新学习'],
    ['/notes', '开始新学习'],
    ['/analysis/doc-1', '开始新学习'],
    ['/read/doc-1/unit-1', '开始新学习'],
    ['/reading/doc-1/unit-1', '开始新学习'],
    ['/recall/doc-1/unit-1', '开始新学习'],
    ['/study/doc-1', '开始新学习'],
    ['/history/doc-1/attempt-1', '开始新学习'],
    ['/weakness', '开始新学习'],
  ])('marks %s as active under %s', (path, label) => {
    saveCurrentDocumentId('doc-1')
    const { container } = renderShell(path)
    if (label === '设置') {
      // S1：设置页不再挂学习侧栏，所以「当前在哪」由设置分类导航说（不是侧栏底部项）。
      // 学习侧栏的消失本身也是断言的一部分：设置页是同一个壳的另一种布局。
      expect(container.querySelector('aside.shell-sidebar')).toBeNull()
      const settingsNav = screen.getByRole('navigation', { name: '设置分类' })
      const current = settingsNav.querySelectorAll('a[aria-current="page"]')
      expect(current).toHaveLength(1)
      expect(current[0]).toHaveTextContent('通用')
      return
    }
    const mainNav = primaryNav()
    // 窄屏抽屉的同一份导航也在 DOM 中，所以只在当前视口的主导航内断言。
    const current = mainNav.querySelectorAll('a[aria-current="page"]')
    expect(current).toHaveLength(1)
    expect(current[0]?.textContent).toContain(label)
  })

  it('keeps the workbench header/footer and keeps the global top bar visible on /study', () => {
    const { container } = renderShell('/study/doc-url')
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-study', 'true')
    // 页面自己的头/脚用测试自带的定位 id 断言，不靠它们的标题文案。
    expect(screen.getByTestId('page-header')).toBeInTheDocument()
    expect(screen.getByTestId('page-footer')).toBeInTheDocument()
    // 兼容工作台保留全局顶栏以便键盘跳转（⌘K）。
    expect(screen.getByTestId('shell-topbar')).toBeInTheDocument()
    expect(navTrigger()).toBeInTheDocument()
    // Agent 入口留在右侧窄栏，而不是盖住页面自己的进度条。
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(agentTrigger()).toBeInTheDocument()
  })

  it('keeps the legacy review queue reachable without a second first-level entry', () => {
    renderShell('/weakness/document/doc-url')
    const nav = primaryNav()
    expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument()
    expect(within(screen.getByTestId('shell-topbar')).queryAllByRole('heading')).toHaveLength(0)
    expect(navLink(nav, '/')).toHaveAttribute('aria-current', 'page')
  })
})

describe('AppShell exposes AgentDock on thread workbench while keeping entry home clean', () => {
  it('omits global AgentDock on / while mounting it on /threads/:threadId and legacy routes', () => {
    const home = renderShell('/')
    expect(home.container.querySelector('#agent-dock')).toBeNull()
    home.unmount()

    const thread = renderShell('/threads/thread-1')
    expect(thread.container.querySelector('#agent-dock')).not.toBeNull()
    thread.unmount()

    const legacy = renderShell('/overview')
    expect(legacy.container.querySelector('#agent-dock')).not.toBeNull()
  })

  it('falls back to the primary study-thread entry on a cold start in the workspace', () => {
    renderShell('/learning')
    expect(navLink(primaryNav(), '/')).toHaveAttribute('aria-current', 'page')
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

    fireEvent.click(navLink(primaryNav(), '/'))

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

    // 切换到首页，工作区隐藏但状态保留。
    fireEvent.click(screen.getByRole('link', { name: '开始新学习' }))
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
    const entry = screen.getByRole('region', { name: WORKSPACE_ENTRY })
    expect(entry.querySelector('a[href="/upload"]')).not.toBeNull()
    expect(entry.querySelector('a[href="/notes"]')).not.toBeNull()
  })
})

describe('AppShell platform command palette shortcut (#162)', () => {
  it('formats ⌘K on Apple platforms and Ctrl+K on Linux/Windows', () => {
    expect(commandPaletteShortcutLabel('MacIntel')).toBe('⌘K')
    expect(commandPaletteShortcutLabel('Win32')).toBe('Ctrl+K')
    expect(commandPaletteShortcutLabel('Linux x86_64')).toBe('Ctrl+K')
  })

  it('renders the platform-specific shortcut inside the topbar trigger', () => {
    const originalPlatform = Object.getOwnPropertyDescriptor(Navigator.prototype, 'platform')
    Object.defineProperty(Navigator.prototype, 'platform', {
      configurable: true,
      get: () => 'Linux x86_64',
    })
    try {
      const linuxView = renderShell('/')
      expect(screen.getByTestId('command-palette-shortcut')).toHaveTextContent('Ctrl+K')
      linuxView.unmount()

      Object.defineProperty(Navigator.prototype, 'platform', {
        configurable: true,
        get: () => 'MacIntel',
      })
      renderShell('/')
      expect(screen.getByTestId('command-palette-shortcut')).toHaveTextContent('⌘K')
    } finally {
      if (originalPlatform) {
        Object.defineProperty(Navigator.prototype, 'platform', originalPlatform)
      }
    }
  })
})
