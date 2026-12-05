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

/**
 * 冻结的 IA 标签与 `pageTitleForPath` 的输出属于 `lib/routes` 的数据合同
 * （不是某个组件的文案）：期望值在这里各写一次。
 */
const IA_LABELS = ['开始新学习', '目标'] as const
const IA_SETTINGS_LABEL = '设置'
const TITLES = {
  home: '今日学习台',
  studyThread: '学习工作台',
  workspace: '工作区',
  materials: '资料库',
  map: '学习地图',
  legacyQueue: '弱点',
} as const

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

describe('Simplified study-thread navigation manifest', () => {
  it('declares the study-thread trigger and the goals entry in PRIMARY_NAV, settings in footer', () => {
    expect(PRIMARY_NAV.map((item) => item.label)).toEqual(IA_LABELS)
    expect(PRIMARY_NAV.map((item) => item.to)).toEqual(['/', '/goals'])
    expect(PRIMARY_NAV.map((item) => item.id)).not.toContain('learning')
    expect(SETTINGS_NAV.label).toBe(IA_SETTINGS_LABEL)
    expect(SETTINGS_NAV.to).toBe('/settings')
    for (const item of PRIMARY_NAV) expect(item.icon).toBeTruthy()
  })

  it('keeps route titles aligned with the new information architecture', () => {
    expect(pageTitleForPath('/')).toBe(TITLES.home)
    expect(pageTitleForPath('/threads/t-1')).toBe(TITLES.studyThread)
    expect(pageTitleForPath('/learning')).toBe(TITLES.workspace)
    expect(pageTitleForPath('/notes')).toBe('笔记')
    expect(pageTitleForPath('/upload')).toBe(TITLES.materials)
    expect(pageTitleForPath('/analysis/doc-1')).toBe(TITLES.map)
    expect(pageTitleForPath('/weakness/document/doc-1')).toBe(TITLES.legacyQueue)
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
    it('renders the study-thread and goals entries in nav, keeping legacy routes and settings out', () => {
      renderShell('/')
      // 主（桌面）导航：外壳侧栏里的那个 nav；按结构定位，不靠 aria-label 措辞。
      const nav = document.querySelector('aside.shell-sidebar nav') as HTMLElement
      const links = within(nav).getAllByRole('link')

      expect(links).toHaveLength(2)
      expect(nav.querySelector('a[href="/"]')).not.toBeNull()
      // Issue #159：重定向到首页的旧路由不占导航位；目标保留并补回侧栏入口。
      expect(nav.querySelector('a[href="/goals"]')).not.toBeNull()
      expect(nav.querySelector('a[href="/overview"]')).toBeNull()
      expect(nav.querySelector('a[href="/review"]')).toBeNull()
      expect(nav.querySelector('a[href="/learning"]')).toBeNull()

      // 旧路由与旧复习队列不占用一级导航位置。
      expect(nav.querySelector('a[href^="/weakness"]')).toBeNull()
      expect(nav.querySelector('a[href^="/analysis"]')).toBeNull()
      expect(nav.querySelector('a[href="/settings"]')).toBeNull()
    })
  })

  describe('Settings separate bottom region', () => {
    it('separates Settings into a bottom region outside main navigation with APP_DISPLAY_VERSION', () => {
      const { container } = renderShell('/')
      // 主（桌面）导航：外壳侧栏里的那个 nav；按结构定位，不靠 aria-label 措辞。
      const nav = document.querySelector('aside.shell-sidebar nav') as HTMLElement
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

      // 主（桌面）导航：外壳侧栏里的那个 nav；按结构定位，不靠 aria-label 措辞。
      const nav = document.querySelector('aside.shell-sidebar nav') as HTMLElement
      for (const item of PRIMARY_NAV) {
        expect(within(nav).getByRole('link', { name: item.label })).toHaveAttribute('title', item.label)
      }

      const sidebar = container.querySelector('aside.shell-sidebar') as HTMLElement
      const settingsLink = within(sidebar).getByRole('link', { name: IA_SETTINGS_LABEL })
      expect(settingsLink).toHaveAttribute('title', IA_SETTINGS_LABEL)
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

      fireEvent.click(document.querySelector('button[aria-controls="navigation-dialog"]') as HTMLElement)
      const mobileNav = screen.getByRole('dialog').querySelector('nav') as HTMLElement
      expect(mobileNav.querySelector('a[href^="/weakness"]')).toBeNull()
      expect(mobileNav.querySelector('a[href="/"]')).toHaveAttribute('aria-current', 'page')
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
      expect(within(mobileNav).getAllByRole('link')).toHaveLength(2)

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
      fireEvent.click(within(dialog).getByRole('link', { name: '开始新学习' }))
      expect(dialog).not.toHaveAttribute('open')
    })
  })
})
