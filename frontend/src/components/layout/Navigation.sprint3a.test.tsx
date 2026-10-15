import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { saveCurrentDocumentId } from '@/lib/document-session'
import { APP_DISPLAY_VERSION } from '@/lib/version'
import { createAppRoutes } from '@/routes/index'

vi.mock('@/lib/version', () => ({
  APP_VERSION: '0.1.2',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v0.1-alpha.2',
}))

beforeEach(() => {
  localStorage.clear()
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
      this.querySelector<HTMLButtonElement>('button')?.focus()
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    },
  })
})

function renderShell(initialPath = '/') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="*" element={<div data-testid="page-content">页面正文</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe('Sprint 3A Navigation & Sidebar Convergence Contract', () => {
  describe('Desktop expanded: Brand row and toggle composition', () => {
    it('places compact collapse toggle IN the brand row container rather than a separate full row', () => {
      const { container } = renderShell('/')
      const sidebar = container.querySelector('aside.shell-sidebar')
      expect(sidebar).toBeInTheDocument()

      // The brand header container (top row of desktop sidebar)
      const brandRow = sidebar?.firstElementChild as HTMLElement | null
      expect(brandRow).not.toBeNull()

      // Collapse toggle button must reside inside the brand row
      const collapseBtn = within(brandRow!).getByRole('button', { name: '收起侧栏' })
      expect(collapseBtn).toBeInTheDocument()
      expect(brandRow?.contains(collapseBtn)).toBe(true)

      // Contract check: toggle must not be a standalone element forming a separate full row
      const standaloneToggleRow = sidebar?.querySelector(':scope > button.mx-3.mb-3')
      expect(standaloneToggleRow).toBeNull()
    })
  })

  describe('Desktop expanded: Main navigation composition', () => {
    it('renders ONLY 资料中心 and 学习地图 in main navigation when no document context exists', () => {
      renderShell('/')
      const nav = screen.getByRole('navigation', { name: '主导航' })
      const links = within(nav).getAllByRole('link')

      // Main navigation contains ONLY 资料中心 and 学习地图
      expect(links).toHaveLength(2)
      expect(within(nav).getByRole('link', { name: '资料中心' })).toHaveAttribute('href', '/')
      expect(within(nav).getByRole('link', { name: '学习地图' })).toHaveAttribute('href', '/analysis')

      // Document history must NOT be present without document context
      expect(within(nav).queryByRole('link', { name: '本资料学习历史' })).not.toBeInTheDocument()
      expect(within(nav).queryByRole('link', { name: '本资料记录' })).not.toBeInTheDocument()

      // Legacy review must NOT be present in first-level sidebar navigation
      expect(within(nav).queryByRole('link', { name: /复习|薄弱点/ })).not.toBeInTheDocument()
      expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()

      // Settings must NOT be inside main nav; it is separated in bottom region
      expect(within(nav).queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
    })

    it('renders ONLY 资料中心, 学习地图, and 本资料学习历史 when valid document context exists', () => {
      saveCurrentDocumentId('doc-synthetic-B')
      renderShell('/analysis/doc-synthetic-B')

      const nav = screen.getByRole('navigation', { name: '主导航' })
      const links = within(nav).getAllByRole('link')

      // Main navigation contains EXACTLY 3 links
      expect(links).toHaveLength(3)
      expect(within(nav).getByRole('link', { name: '资料中心' })).toHaveAttribute('href', '/')
      expect(within(nav).getByRole('link', { name: '学习地图' })).toHaveAttribute('href', '/analysis/doc-synthetic-B')
      expect(within(nav).getByRole('link', { name: '本资料学习历史' })).toHaveAttribute('href', '/history/doc-synthetic-B')

      // Legacy review must NOT be in main navigation
      expect(within(nav).queryByRole('link', { name: /复习|薄弱点/ })).not.toBeInTheDocument()
      expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()

      // Settings must NOT be in main nav
      expect(within(nav).queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
    })
  })

  describe('Settings separate bottom region', () => {
    it('separates Settings into a bottom region outside main navigation with APP_DISPLAY_VERSION', () => {
      const { container } = renderShell('/')
      const nav = screen.getByRole('navigation', { name: '主导航' })
      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement

      // Settings link exists in sidebar
      const settingsLink = within(sidebar).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('href', '/settings')

      // Settings link must NOT be a child of main navigation
      expect(nav.contains(settingsLink)).toBe(false)

      // Fixed bottom region contains settings and APP_DISPLAY_VERSION
      const bottomRegion = settingsLink.closest('div, footer')
      expect(bottomRegion).not.toBeNull()
      expect(sidebar.textContent).toContain(APP_DISPLAY_VERSION)
    })
  })

  describe('Collapsed narrow rail', () => {
    it('provides accessible titled icons, separated expand control, and bottom settings when collapsed', () => {
      saveCurrentDocumentId('doc-synthetic-B')
      const { container } = renderShell('/analysis/doc-synthetic-B')

      // Collapse the sidebar
      const collapseBtn = screen.getByRole('button', { name: '收起侧栏' })
      fireEvent.click(collapseBtn)

      expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')

      // Expand toggle button is now accessible as 展开侧栏
      const expandBtn = screen.getByRole('button', { name: '展开侧栏' })
      expect(expandBtn).toBeInTheDocument()
      expect(expandBtn).toHaveAttribute('aria-expanded', 'false')

      const nav = screen.getByRole('navigation', { name: '主导航' })

      // Main nav items have titles matching their labels
      expect(within(nav).getByRole('link', { name: '资料中心' })).toHaveAttribute('title', '资料中心')
      expect(within(nav).getByRole('link', { name: '学习地图' })).toHaveAttribute('title', '学习地图')
      expect(within(nav).getByRole('link', { name: '本资料学习历史' })).toHaveAttribute('title', '本资料学习历史')

      // Settings is at bottom with accessible title
      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      const settingsLink = within(sidebar).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('title', '设置')
      expect(nav.contains(settingsLink)).toBe(false)

      // Restore expanded state
      fireEvent.click(expandBtn)
      expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    })
  })

  describe('No first-level weakness & Route preservation', () => {
    it('removes legacy review from sidebar first level in desktop and mobile views', () => {
      saveCurrentDocumentId('doc-synthetic-B')
      const { container } = renderShell('/analysis/doc-synthetic-B')

      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      expect(sidebar.querySelector('a[href^="/weakness"]')).toBeNull()
      expect(within(sidebar).queryByRole('link', { name: /复习/ })).not.toBeInTheDocument()

      // Also verify mobile drawer
      const mobileTrigger = screen.getByRole('button', { name: '打开导航' })
      fireEvent.click(mobileTrigger)
      const mobileNav = screen.getByRole('navigation', { name: '窄屏主导航' })
      expect(mobileNav.querySelector('a[href^="/weakness"]')).toBeNull()
      expect(within(mobileNav).queryByRole('link', { name: /复习/ })).not.toBeInTheDocument()
    })

    it('preserves underlying weakness and review routes in createAppRoutes for deep links', () => {
      const routes = createAppRoutes()
      const shellRoute = routes.find((r) => r.path === '/')
      const childPaths = shellRoute?.children?.map((c) => c.path) ?? []

      expect(childPaths).toContain('weakness')
      expect(childPaths).toContain('weakness/document/:documentId')
      expect(childPaths).toContain('weakness/detail/:id')
    })
  })

  describe('Mobile navigation semantics and focus containment', () => {
    it('mirrors desktop semantic IA inside native dialog with focus containment and close actions', () => {
      saveCurrentDocumentId('doc-synthetic-B')
      renderShell('/analysis/doc-synthetic-B')

      const trigger = screen.getByRole('button', { name: '打开导航' })
      expect(trigger).toHaveAttribute('aria-haspopup', 'dialog')
      expect(trigger).toHaveAttribute('aria-controls', 'navigation-dialog')

      // Open drawer dialog
      fireEvent.click(trigger)
      const dialog = screen.getByRole('dialog', { name: '导航' })
      expect(dialog).toBeInTheDocument()

      // Close button receives focus
      const closeBtn = within(dialog).getByRole('button', { name: '关闭导航' })
      expect(closeBtn).toHaveFocus()

      // Mobile nav has same IA: exactly 3 main nav links and bottom settings
      const mobileNav = within(dialog).getByRole('navigation', { name: '窄屏主导航' })
      const navLinks = within(mobileNav).getAllByRole('link')
      expect(navLinks).toHaveLength(3)
      expect(within(mobileNav).getByRole('link', { name: '资料中心' })).toHaveAttribute('href', '/')
      expect(within(mobileNav).getByRole('link', { name: '学习地图' })).toHaveAttribute('href', '/analysis/doc-synthetic-B')
      expect(within(mobileNav).getByRole('link', { name: '本资料学习历史' })).toHaveAttribute('href', '/history/doc-synthetic-B')

      // Settings exists outside main nav
      const settingsLink = within(dialog).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('href', '/settings')
      expect(mobileNav.contains(settingsLink)).toBe(false)

      // Focus containment: Tab from settings wraps back to close button
      settingsLink.focus()
      fireEvent.keyDown(settingsLink, { key: 'Tab' })
      expect(closeBtn).toHaveFocus()

      // Shift+Tab from close button wraps to settings
      fireEvent.keyDown(closeBtn, { key: 'Tab', shiftKey: true })
      expect(settingsLink).toHaveFocus()

      // Explicit close button click restores focus to trigger
      fireEvent.click(closeBtn)
      expect(dialog).not.toHaveAttribute('open')
      expect(trigger).toHaveFocus()

      // Reopen and test clicking a navigation link closes drawer
      fireEvent.click(trigger)
      const homeLink = within(dialog).getByRole('link', { name: '资料中心' })
      fireEvent.click(homeLink)
      expect(dialog).not.toHaveAttribute('open')
    })
  })

  describe('Active route indication semantics', () => {
    it.each([
      ['/', '资料中心'],
      ['/analysis/doc-synthetic-B', '学习地图'],
      ['/read/doc-synthetic-B/unit-01', '学习地图'],
      ['/recall/doc-synthetic-B/unit-01', '学习地图'],
      ['/history/doc-synthetic-B', '本资料学习历史'],
      ['/history/doc-synthetic-B/attempt-01', '本资料学习历史'],
      ['/settings', '设置'],
    ])('marks %s as active page for %s', (path, expectedLabel) => {
      saveCurrentDocumentId('doc-synthetic-B')
      const { container } = renderShell(path)
      const activeLink = container.querySelector('a[aria-current="page"]')
      expect(activeLink).not.toBeNull()
      expect(activeLink?.textContent).toContain(expectedLabel)
    })
  })
})
