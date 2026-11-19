import type { ReactNode } from 'react'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { TopNav } from '@/components/layout/TopNav'
import { pageTitleForPath } from '@/lib/routes'
import { APP_DISPLAY_VERSION } from '@/lib/version'

vi.mock('@/lib/version', () => ({
  APP_DISPLAY_VERSION: 'v-test',
}))

function renderTopNav(pathname: string, actions?: ReactNode) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <TopNav actions={actions} />
    </MemoryRouter>,
  )
}

/** 顶栏自身的文本：移动端抽屉里的侧栏副本不算顶栏内容。 */
function barText(banner: HTMLElement) {
  return Array.from(banner.children)
    .filter((child) => !child.querySelector('dialog'))
    .map((child) => child.textContent)
    .join('')
}

describe('TopNav', () => {
  it('does not repeat the page name that the content header already shows', () => {
    // UX 审计 V4：页面名的唯一所有者是 `PageHeader` 的 h1。顶栏再写一遍
    // `pageTitleForPath` 的结果，就是 `/review` 的字面重复与 `/goals` 的近义重复。
    for (const pathname of ['/review', '/goals', '/notes', '/settings', '/analysis/doc-1']) {
      const { unmount } = renderTopNav(pathname)
      const banner = screen.getByRole('banner')
      expect(barText(banner)).not.toContain(pageTitleForPath(pathname))
      expect(banner.querySelector('[data-testid="shell-topbar-title"]')).toBeNull()
      unmount()
    }
  })

  it('keeps the version out of the top bar (it lives in the sidebar footer)', () => {
    renderTopNav('/settings')

    const contents = barText(screen.getByRole('banner'))
    expect(contents).not.toContain(APP_DISPLAY_VERSION)
    // 顶栏里没有任何说明性文字（版本、平台标识、页面名都不在这里）。
    expect(contents).toBe('')
  })

  it('still offers no fake search control', () => {
    renderTopNav('/analysis/doc-1')

    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('is a single compact layer with the same height as before', () => {
    const { container } = renderTopNav('/notes')

    const banner = screen.getByRole('banner')
    expect(container.querySelectorAll('header')).toHaveLength(1)
    expect(banner.className).toContain('md:h-9')
    // 中间只剩伸缩空间，用来把动作推到右端（高度与对齐不变）。
    expect(banner.querySelector(':scope > div.flex-1')).not.toBeNull()
  })

  it('renders shell actions at the right end of the same row', () => {
    renderTopNav('/notes', <button type="button">shell-action</button>)

    const banner = screen.getByRole('banner')
    const action = within(banner).getByRole('button', { name: 'shell-action' })
    expect(banner.lastElementChild).toContainElement(action)
  })

  it('no longer offers a launcher return action', () => {
    renderTopNav('/settings')

    // 顶栏只剩导航触发器一个按钮，且没有任何文字 → 旧启动器入口没有位置回来。
    const banner = screen.getByRole('banner')
    expect(within(banner).queryAllByRole('button')).toHaveLength(1)
    // 顶栏自身没有任何文本（启动器入口、版本、说明都不在这里）。
    expect(barText(banner)).toBe('')
  })

  it('stays hidden on the study workbench', () => {
    const { container } = renderTopNav('/study/doc-1')

    expect(container).toBeEmptyDOMElement()
  })
})
