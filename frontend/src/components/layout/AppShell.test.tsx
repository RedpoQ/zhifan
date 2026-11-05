import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { saveCurrentDocumentId, saveCurrentLearningUnit } from '@/lib/document-session'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function renderShell(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route element={<AppShell />}><Route path="*" element={<><h1>页面正文</h1><header>工作台自有标题</header><footer className="fixed">工作台自有操作</footer></>} /></Route></Routes></MemoryRouter>)
}

const PRIMARY_LINKS = [
  ['概览', '/'],
  ['目标', '/goals'],
  ['学习', '/learning'],
  ['笔记', '/notes'],
  ['复习', '/review'],
] as const

function expectPrimaryNav(nav: HTMLElement) {
  const links = within(nav)
  expect(links.getAllByRole('link')).toHaveLength(PRIMARY_LINKS.length)
  for (const [label, href] of PRIMARY_LINKS) {
    expect(links.getByRole('link', { name: label })).toHaveAttribute('href', href)
  }
  // 设置是全局低频入口，固定底部，不属于五个一级导航。
  expect(links.queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
}

function expectSettingsInFooter(sidebar: HTMLElement) {
  const footer = sidebar.querySelector('footer')!
  expect(within(footer).getByRole('link', { name: '设置' })).toHaveAttribute('href', '/settings')
  expect(footer).toHaveTextContent('v-test')
}

beforeEach(() => {
  localStorage.clear()
  workspaceStore.reset()
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
    this.querySelector<HTMLButtonElement>('button')?.focus()
  } })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute('open') } })
})

describe('AppShell five-item navigation', () => {
  it('renders exactly the five primary entries from the manifest with settings in the bottom region', () => {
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
    expect(container.querySelector('.app-shell')).toHaveStyle('--shell-sidebar-width: 5rem')
    const desktop = screen.getByRole('navigation', { name: '主导航' })
    expectPrimaryNav(desktop)
    expect(within(desktop).getByRole('link', { name: '概览' })).toHaveAttribute('title', '概览')

    fireEvent.click(screen.getByRole('button', { name: '展开侧栏' }))
    expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
  })

  it('mirrors the same five entries inside the native mobile dialog', () => {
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
    ['/learning', '学习'],
    ['/notes', '笔记'],
    ['/review', '复习'],
    ['/settings', '设置'],
    // 旧路由继续点亮对应分区，而不是自成第六个导航。
    ['/upload', '学习'],
    ['/analysis/doc-1', '学习'],
    ['/read/doc-1/unit-1', '学习'],
    ['/reading/doc-1/unit-1', '学习'],
    ['/recall/doc-1/unit-1', '学习'],
    ['/study/doc-1', '学习'],
    ['/history/doc-1/attempt-1', '学习'],
    ['/weakness', '复习'],
    ['/weakness/document/doc-1', '复习'],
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
  })

  it('keeps the legacy review queue reachable without a second first-level entry', () => {
    renderShell('/weakness/document/doc-url')
    const nav = screen.getByRole('navigation', { name: '主导航' })
    expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
    expect(screen.getByText('旧复习队列')).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: '复习' })).toHaveAttribute('aria-current', 'page')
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

    fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '笔记' }))
    expect(screen.getByTestId('workspace-shell')).toHaveAttribute('hidden')
    // Store state lives outside the route: pane + tab survive the navigation.
    expect(workspaceStore.getSnapshot().layout.panes.pane_1!.activeTabId).toBe(tabId)

    fireEvent.click(within(screen.getByRole('navigation', { name: '主导航' })).getByRole('link', { name: '学习' }))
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
