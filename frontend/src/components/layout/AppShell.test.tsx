import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { commandPaletteShortcutLabel, formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { resetChromeLayout, setAgentOpen } from '@/lib/chrome/layout-preferences'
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
  ['今天', '/'],
  ['资料', '/materials'],
  ['练习', '/practice'],
  ['笔记', '/notes'],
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
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440, writable: true })
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open') } })
})

describe('AppShell four-item navigation', () => {
  it('renders primary CTA above utility links and settings in the bottom region', () => {
    const { container } = renderShell('/')
    const desktop = primaryNav()
    expectPrimaryNav(desktop)
    expectSettingsInFooter(container.querySelector('aside.shell-sidebar') as HTMLElement)

    // 已选入口用浅色面板，实心主色留给内容区的首要行动。
    const primaryCta = navLink(desktop, '/')
    expect(primaryCta).toHaveClass('bg-[var(--panel-bg)]')
    expect(primaryCta).not.toHaveClass('bg-[var(--primary)]')
    expect(within(desktop).queryByTestId('sidebar-import-trigger')).not.toBeInTheDocument()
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
    // 折叠后每个一级入口和底部工具入口的控件名仍保留（无障碍名来自同一份 manifest）。
    for (const [label, href] of PRIMARY_LINKS) {
      expect(navLink(desktop, href)).toHaveAttribute('title', label)
    }
    expectSettingsInFooter(container.querySelector('aside.shell-sidebar') as HTMLElement)

    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('mirrors the same entries including utility nav inside the native mobile dialog', () => {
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
    ['/', '今天', 'primary'],
    ['/settings', '设置', 'settings'],
    ['/learning', '今天', 'primary'],
    ['/upload', '资料', 'primary'],
    ['/materials', '资料', 'primary'],
    ['/goals/g-1', '资料', 'primary'],
    ['/practice', '练习', 'primary'],
    ['/notes', '笔记', 'primary'],
    ['/analysis/doc-1', '资料', 'primary'],
    ['/read/doc-1/unit-1', '资料', 'primary'],
    ['/reading/doc-1/unit-1', '资料', 'primary'],
    ['/recall/doc-1/unit-1', '练习', 'primary'],
    ['/study/doc-1', '练习', 'primary'],
    ['/history/doc-1/attempt-1', '练习', 'primary'],
    ['/weakness', '练习', 'primary'],
  ] as const)('marks %s as active under %s', (path, label, kind) => {
    saveCurrentDocumentId('doc-1')
    const { container } = renderShell(path)
    if (kind === 'settings') {
      // S1：设置页不再挂学习侧栏，所以「当前在哪」由设置分类导航说（不是侧栏底部项）。
      // 学习侧栏的消失本身也是断言的一部分：设置页是同一个壳的另一种布局。
      expect(container.querySelector('aside.shell-sidebar')).toBeNull()
      const settingsNav = screen.getByRole('navigation', { name: '设置分类' })
      const current = settingsNav.querySelectorAll('a[aria-current="page"]')
      expect(current).toHaveLength(1)
      expect(current[0]).toHaveTextContent('通用')
      return
    }
    const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
    const mainNav = primaryNav()
    const currentInSidebar = sidebar.querySelectorAll('a[aria-current="page"]')
    expect(currentInSidebar).toHaveLength(1)
    expect(currentInSidebar[0]?.textContent).toContain(label)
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
    expect(navLink(nav, '/practice')).toHaveAttribute('aria-current', 'page')
  })
})

describe('AppShell coach access', () => {
  it.each(['/', '/threads', '/threads/thread-1', '/analysis'])('opens and closes the coach on %s', (path) => {
    renderShell(path)
    expect(agentTrigger()).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(agentTrigger())
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: '关闭教练' }))
    expect(screen.queryByRole('button', { name: '关闭教练' })).toBeNull()
    expect(agentTrigger()).toHaveFocus()
  })

  it('opens the coach from quick jump and closes it by shortcut on the home page', () => {
    renderShell('/')
    fireEvent.click(screen.getByRole('button', { name: '快速跳转' }))
    fireEvent.click(screen.getByRole('option', { name: /打开教练/ }))
    expect(screen.getByRole('complementary', { name: 'Agent' })).toBeVisible()

    fireEvent.keyDown(window, { key: '\\', code: 'Backslash', ctrlKey: true })
    expect(screen.queryByRole('button', { name: '关闭教练' })).toBeNull()
  })

  it('omits the coach command in settings', () => {
    renderShell('/settings')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const palette = screen.getByRole('dialog')
    expect(within(palette).queryByRole('option', { name: /(打开|收起)教练/ })).toBeNull()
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
    fireEvent.click(screen.getByRole('link', { name: '今天' }))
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

describe('Narrow viewport (<768px) AgentDock overlay & backdrop', () => {
  it('auto-closes Agent when resizing from desktop to 390px without blocking the page', () => {
    const { container } = renderShell('/threads/thread-1')
    fireEvent.click(agentTrigger())
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'open')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()

    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390, writable: true })
      window.dispatchEvent(new Event('resize'))
    })

    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()
  })

  it('auto-closes pre-existing agentOpen preference on initial narrow mount', () => {
    act(() => setAgentOpen(true))
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390, writable: true })

    const { container } = renderShell('/threads/thread-1')

    expect(container.querySelector('.app-shell')).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()
  })

  it('opens with a backdrop at 390px and closes via backdrop click, close button, or Escape', () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390, writable: true })
    const { container } = renderShell('/threads/thread-1')

    fireEvent.click(agentTrigger())
    const shell = container.querySelector('.app-shell') as HTMLElement
    expect(shell).toHaveAttribute('data-agent', 'open')
    expect(shell.style.getPropertyValue('--shell-agent-width')).toBe('342px')

    const backdrop = screen.getByTestId('agent-dock-backdrop')
    expect(backdrop).toBeInTheDocument()
    fireEvent.click(backdrop)

    expect(shell).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()
    expect(agentTrigger()).toHaveFocus()

    fireEvent.click(agentTrigger())
    expect(screen.getByTestId('agent-dock-backdrop')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '关闭教练' }))
    expect(shell).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()

    fireEvent.click(agentTrigger())
    expect(screen.getByTestId('agent-dock-backdrop')).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(shell).toHaveAttribute('data-agent', 'closed')
    expect(screen.queryByTestId('agent-dock-backdrop')).toBeNull()
  })
})

describe('Batch 2 Desktop Shell shortcuts, half-screen, blur & unified Icon', () => {
  it('formats platform-aware desktop shortcuts for Apple vs Windows/Linux', () => {
    expect(formatPlatformShortcut('B', 'MacIntel')).toBe('⌘B')
    expect(formatPlatformShortcut('\\', 'MacIntel')).toBe('⌘\\')
    expect(formatPlatformShortcut(',', 'MacIntel')).toBe('⌘,')
    expect(formatPlatformShortcut('B', 'Win32')).toBe('Ctrl+B')
    expect(formatPlatformShortcut('\\', 'Linux x86_64')).toBe('Ctrl+\\')
    expect(formatPlatformShortcut(',', 'Linux x86_64')).toBe('Ctrl+,')
  })

  it('handles Ctrl+B sidebar, Ctrl+\\ coach, Ctrl+, settings, and layered Esc without hijacking inputs', () => {
    const { container } = renderShell('/threads/thread-1')
    const shell = container.querySelector('.app-shell') as HTMLElement

    // Ctrl+B toggles sidebar
    fireEvent.keyDown(window, { key: 'b', ctrlKey: true })
    expect(shell).toHaveAttribute('data-sidebar', 'collapsed')
    fireEvent.keyDown(window, { key: 'b', ctrlKey: true })
    expect(shell).toHaveAttribute('data-sidebar', 'expanded')

    // Ctrl+B inside input does not toggle sidebar
    const input = document.createElement('input')
    document.body.appendChild(input)
    fireEvent.keyDown(input, { key: 'b', ctrlKey: true })
    expect(shell).toHaveAttribute('data-sidebar', 'expanded')
    input.remove()

    // Ctrl+\ toggles coach panel
    fireEvent.keyDown(window, { key: '\\', ctrlKey: true })
    expect(shell).toHaveAttribute('data-agent', 'open')

    // Layered Esc: CommandPalette opens on Ctrl+K, Esc closes only palette (not coach)
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(screen.getByTestId('command-palette')).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('command-palette')).not.toBeInTheDocument()
    expect(shell).toHaveAttribute('data-agent', 'open')

    // Ctrl+\ closes coach
    fireEvent.keyDown(window, { key: '\\', ctrlKey: true })
    expect(shell).toHaveAttribute('data-agent', 'closed')

    // Ctrl+, navigates to settings
    fireEvent.keyDown(window, { key: ',', ctrlKey: true })
    expect(shell).toHaveAttribute('data-settings', 'true')
  })

  it('auto-collapses sidebar in 768–959px half-screen without mutating saved preferences', () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 840, writable: true })
    const { container } = renderShell('/threads/thread-1')
    const shell = container.querySelector('.app-shell') as HTMLElement

    expect(shell).toHaveAttribute('data-half-screen', 'true')
    expect(shell).toHaveAttribute('data-sidebar', 'collapsed')
    expect(shell).toHaveStyle('--shell-sidebar-width: 48px')
    expect(localStorage.getItem('zhifan.chrome.layout:v1')).toBeNull()

    // Widening back restores expanded 212px sidebar
    act(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200, writable: true })
      window.dispatchEvent(new Event('resize'))
    })
    expect(shell).not.toHaveAttribute('data-half-screen')
    expect(shell).toHaveAttribute('data-sidebar', 'expanded')
    expect(shell).toHaveStyle('--shell-sidebar-width: 212px')
  })

  it('does not highlight 今天 on /threads or /threads/:id and switches cleanly from /practice to /notes', () => {
    const first = renderShell('/threads')
    expect(primaryNav().querySelectorAll('a[aria-current="page"]')).toHaveLength(0)
    first.unmount()

    const second = renderShell('/threads/t-1')
    expect(primaryNav().querySelectorAll('a[aria-current="page"]')).toHaveLength(0)
    second.unmount()

    renderShell('/practice')
    const nav = primaryNav()
    expect(nav.querySelectorAll('a[aria-current="page"]')).toHaveLength(1)
    expect(nav.querySelector('a[aria-current="page"]')).toHaveAttribute('href', '/practice')

    fireEvent.click(within(nav).getByRole('link', { name: '笔记' }))
    expect(nav.querySelectorAll('a[aria-current="page"]')).toHaveLength(1)
    expect(nav.querySelector('a[aria-current="page"]')).toHaveAttribute('href', '/notes')
  })

  it('auto-collapses sidebar at 1280px when Agent opens and restores it when Agent closes', () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280, writable: true })
    const { container } = renderShell('/threads/thread-1')
    const shell = container.querySelector('.app-shell') as HTMLElement

    expect(shell).toHaveAttribute('data-sidebar', 'expanded')
    expect(shell).toHaveAttribute('data-agent', 'closed')

    fireEvent.click(agentTrigger())
    expect(shell).toHaveAttribute('data-agent', 'open')
    expect(shell).toHaveAttribute('data-sidebar', 'collapsed')
    expect(shell).toHaveStyle('--shell-sidebar-width: 48px')

    // Closing Agent via keyboard shortcut restores expanded sidebar without mutating preference
    fireEvent.keyDown(window, { key: '\\', ctrlKey: true })
    expect(shell).toHaveAttribute('data-agent', 'closed')
    expect(shell).toHaveAttribute('data-sidebar', 'expanded')
    expect(shell).toHaveStyle('--shell-sidebar-width: 212px')
  })

  it('tracks window blur/focus via data-window-focused and uses 18px/1.5px unified <Icon /> in shell chrome', () => {
    const { container } = renderShell('/threads/thread-1')
    const shell = container.querySelector('.app-shell') as HTMLElement

    act(() => {
      window.dispatchEvent(new Event('blur'))
    })
    expect(shell).toHaveAttribute('data-window-focused', 'false')

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(shell).toHaveAttribute('data-window-focused', 'true')

    const sidebarToggleSvg = screen.getByRole('button', { name: '收起侧栏' }).querySelector('svg')
    expect(sidebarToggleSvg).toHaveAttribute('width', '18')
    expect(sidebarToggleSvg).toHaveAttribute('height', '18')
    expect(sidebarToggleSvg).toHaveAttribute('stroke-width', '1.5')
  })
})
