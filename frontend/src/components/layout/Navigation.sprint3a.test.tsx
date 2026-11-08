import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { PRIMARY_NAV, SETTINGS_NAV, pageTitleForPath } from '@/lib/routes'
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

describe('Four-item navigation manifest', () => {
  it('declares exactly the four frozen primary entries and settings as the only navigation owners', () => {
    expect(PRIMARY_NAV.map((item) => item.label)).toEqual(['概览', '目标', '复习', '笔记'])
    expect(PRIMARY_NAV.map((item) => item.to)).toEqual(['/', '/goals', '/review', '/notes'])
    // 冻结 IA：不再有“学习/内容库/OpenUI”一级入口。
    expect(PRIMARY_NAV.map((item) => item.id)).not.toContain('learning')
    expect(SETTINGS_NAV.label).toBe('设置')
    expect(SETTINGS_NAV.to).toBe('/settings')
    // Icon and label come from the same manifest entry.
    for (const item of PRIMARY_NAV) expect(item.icon).toBeTruthy()
  })

  it('keeps route titles aligned with the new information architecture', () => {
    expect(pageTitleForPath('/')).toBe('概览')
    expect(pageTitleForPath('/goals')).toBe('目标')
    expect(pageTitleForPath('/learning')).toBe('工作区')
    expect(pageTitleForPath('/notes')).toBe('笔记')
    expect(pageTitleForPath('/review')).toBe('复习')
    expect(pageTitleForPath('/upload')).toBe('资料中心')
    expect(pageTitleForPath('/analysis/doc-1')).toBe('学习地图')
    expect(pageTitleForPath('/weakness/document/doc-1')).toBe('旧复习队列')
  })

  describe('Desktop expanded: Brand row and toggle composition', () => {
    it('places compact collapse toggle IN the brand row container rather than a separate full row', () => {
      const { container } = renderShell('/')
      const sidebar = container.querySelector('aside.shell-sidebar')
      expect(sidebar).toBeInTheDocument()

      const brandRow = sidebar?.firstElementChild as HTMLElement | null
      expect(brandRow).not.toBeNull()

      const collapseBtn = within(brandRow!).getByRole('button', { name: '收起侧栏' })
      expect(brandRow?.contains(collapseBtn)).toBe(true)

      const standaloneToggleRow = sidebar?.querySelector(':scope > button.mx-3.mb-3')
      expect(standaloneToggleRow).toBeNull()
    })
  })

  describe('Desktop expanded: Main navigation composition', () => {
    it('renders exactly the four manifest entries, without a "learning" entry, document context or legacy queue links', () => {
      renderShell('/')
      const nav = screen.getByRole('navigation', { name: '主导航' })
      const links = within(nav).getAllByRole('link')

      expect(links).toHaveLength(4)
      expect(within(nav).getByRole('link', { name: '概览' })).toHaveAttribute('href', '/')
      expect(within(nav).queryByRole('link', { name: '学习' })).not.toBeInTheDocument()
      expect(nav.querySelector('a[href="/learning"]')).toBeNull()

      // 旧路由与旧复习队列不占用一级导航位置。
      expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
      expect(nav.querySelector('a[href^="/analysis"]')).toBeNull()
      expect(within(nav).queryByRole('link', { name: '设置' })).not.toBeInTheDocument()
    })
  })

  describe('Settings separate bottom region', () => {
    it('separates Settings into a bottom region outside main navigation with APP_DISPLAY_VERSION', () => {
      const { container } = renderShell('/')
      const nav = screen.getByRole('navigation', { name: '主导航' })
      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement

      const settingsLink = within(sidebar).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('href', '/settings')
      expect(nav.contains(settingsLink)).toBe(false)

      const bottomRegion = settingsLink.closest('div, footer')
      expect(bottomRegion).not.toBeNull()
      expect(sidebar.textContent).toContain(APP_DISPLAY_VERSION)
    })
  })

  describe('Collapsed narrow rail', () => {
    it('provides accessible titled icons, separated expand control, and bottom settings when collapsed', () => {
      const { container } = renderShell('/notes')

      fireEvent.click(screen.getByRole('button', { name: '收起侧栏' }))
      expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'collapsed')

      const expandBtn = screen.getByRole('button', { name: '展开侧栏' })
      expect(expandBtn).toHaveAttribute('aria-expanded', 'false')

      const nav = screen.getByRole('navigation', { name: '主导航' })
      for (const item of PRIMARY_NAV) {
        expect(within(nav).getByRole('link', { name: item.label })).toHaveAttribute('title', item.label)
      }

      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      const settingsLink = within(sidebar).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('title', '设置')
      expect(nav.contains(settingsLink)).toBe(false)

      fireEvent.click(expandBtn)
      expect(container.querySelector('.app-shell')).toHaveAttribute('data-sidebar', 'expanded')
    })
  })

  describe('Legacy route preservation', () => {
    it('keeps every legacy entry point registered in createAppRoutes', () => {
      const routes = createAppRoutes()
      const shellRoute = routes.find((route) => route.path === '/')
      const childPaths = shellRoute?.children?.map((child) => child.path) ?? []

      for (const path of [
        'upload',
        'analysis/:documentId',
        'read/:documentId/:unitId',
        'reading/:documentId/:unitId',
        'recall/:documentId/:unitId',
        'history/:documentId',
        'study/:documentId',
        'weakness',
        'weakness/document/:documentId',
        'weakness/detail/:id',
      ]) {
        expect(childPaths).toContain(path)
      }
    })

    it('does not put a legacy review system into the first level of either viewport', () => {
      const { container } = renderShell('/weakness')
      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      expect(sidebar.querySelector('a[href^="/weakness"]')).toBeNull()

      fireEvent.click(screen.getByRole('button', { name: '打开导航' }))
      const mobileNav = screen.getByRole('navigation', { name: '窄屏主导航' })
      expect(mobileNav.querySelector('a[href^="/weakness"]')).toBeNull()
      // 旧复习队列仍然点亮“复习”分区。
      expect(within(mobileNav).getByRole('link', { name: '复习' })).toHaveAttribute('aria-current', 'page')
    })
  })

  describe('Mobile navigation semantics and focus containment', () => {
    it('mirrors desktop IA inside the native dialog with focus containment and close actions', () => {
      renderShell('/notes')

      const trigger = screen.getByRole('button', { name: '打开导航' })
      expect(trigger).toHaveAttribute('aria-haspopup', 'dialog')
      expect(trigger).toHaveAttribute('aria-controls', 'navigation-dialog')

      fireEvent.click(trigger)
      const dialog = screen.getByRole('dialog', { name: '导航' })
      const closeBtn = within(dialog).getByRole('button', { name: '关闭导航' })
      expect(closeBtn).toHaveFocus()

      const mobileNav = within(dialog).getByRole('navigation', { name: '窄屏主导航' })
      expect(within(mobileNav).getAllByRole('link')).toHaveLength(4)

      const settingsLink = within(dialog).getByRole('link', { name: '设置' })
      expect(settingsLink).toHaveAttribute('href', '/settings')
      expect(mobileNav.contains(settingsLink)).toBe(false)

      settingsLink.focus()
      fireEvent.keyDown(settingsLink, { key: 'Tab' })
      expect(closeBtn).toHaveFocus()
      fireEvent.keyDown(closeBtn, { key: 'Tab', shiftKey: true })
      expect(settingsLink).toHaveFocus()

      fireEvent.click(closeBtn)
      expect(dialog).not.toHaveAttribute('open')
      expect(trigger).toHaveFocus()

      fireEvent.click(trigger)
      fireEvent.click(within(dialog).getByRole('link', { name: '概览' }))
      expect(dialog).not.toHaveAttribute('open')
    })
  })
})
