import type { ReactNode } from 'react'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { TopNav } from '@/components/layout/TopNav'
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

describe('TopNav truthfulness', () => {
  it('shows route context without a fake search control', () => {
    renderTopNav('/analysis/doc-1')

    expect(within(screen.getByRole('banner')).getByText('学习地图', { selector: 'p.truncate' })).toBeInTheDocument()
    expect(screen.queryByText('P1 本地版')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('搜索当前资料')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('keeps the version out of the top bar (it lives in the sidebar footer)', () => {
    renderTopNav('/settings')

    const banner = screen.getByRole('banner')
    // 顶栏自身那一行只有标题；版本号在侧栏底部，移动抽屉里的侧栏副本不算顶栏。
    const barText = Array.from(banner.children)
      .filter((child) => !child.querySelector('dialog'))
      .map((child) => child.textContent)
      .join('')
    expect(barText).toBe('设置')
    expect(barText).not.toContain(APP_DISPLAY_VERSION)
    expect(barText).not.toContain('本地版')
    expect(banner.querySelector(':scope > span')).toBeNull()
  })

  it('is a single compact layer: no extra toolbar, note or preview row above the content', () => {
    const { container } = renderTopNav('/notes')

    const banner = screen.getByRole('banner')
    expect(container.querySelectorAll('header')).toHaveLength(1)
    expect(banner.className).toContain('md:h-9')
    expect(screen.getByTestId('shell-topbar-title')).toHaveTextContent(/^笔记$/)
  })

  it('renders shell actions at the right end of the same row', () => {
    renderTopNav('/notes', <button type="button">壳层动作</button>)

    const banner = screen.getByRole('banner')
    const action = within(banner).getByRole('button', { name: '壳层动作' })
    expect(banner.lastElementChild).toContainElement(action)
  })

  it('no longer offers a launcher return action', () => {
    renderTopNav('/settings')

    expect(within(screen.getByRole('banner')).getByText('设置', { selector: 'p.truncate' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '返回启动器' })).not.toBeInTheDocument()
    expect(within(screen.getByRole('banner')).queryByText(/启动器/)).not.toBeInTheDocument()
  })

  it.each([
    ['/read/doc-1/unit-1', '阅读'],
    ['/recall/doc-1/unit-1', '主动回忆'],
    ['/history/doc-1/attempt-1', '本资料学习历史'],
    ['/weakness/document/doc-1', '旧复习队列'],
    // 中央工作区仍然有标题，但不是一级入口“学习”。
    ['/learning', '工作区'],
  ])('shows the current title for %s', (path, title) => {
    renderTopNav(path)
    expect(within(screen.getByRole('banner')).getByText(title, { selector: 'p.truncate' })).toBeInTheDocument()
  })

  it('stays hidden on the study workbench', () => {
    const { container } = renderTopNav('/study/doc-1')

    expect(container).toBeEmptyDOMElement()
  })
})
