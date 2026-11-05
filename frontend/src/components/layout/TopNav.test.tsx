import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { TopNav } from '@/components/layout/TopNav'

vi.mock('@/lib/version', () => ({
  APP_DISPLAY_VERSION: 'v-test',
}))

function renderTopNav(pathname: string) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <TopNav />
    </MemoryRouter>,
  )
}

describe('TopNav truthfulness', () => {
  it('shows route context and the real app display version without a fake search control', () => {
    renderTopNav('/analysis/doc-1')

    expect(within(screen.getByRole('banner')).getByText('学习地图', { selector: 'p.truncate' })).toBeInTheDocument()
    expect(within(screen.getByRole('banner')).getByText('v-test 本地版', { selector: 'span.shrink-0' })).toBeInTheDocument()
    expect(screen.queryByText('P1 本地版')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('搜索当前资料')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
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
  ])('shows the current title for %s', (path, title) => {
    renderTopNav(path)
    expect(within(screen.getByRole('banner')).getByText(title, { selector: 'p.truncate' })).toBeInTheDocument()
  })

  it('stays hidden on the study workbench', () => {
    const { container } = renderTopNav('/study/doc-1')

    expect(container).toBeEmptyDOMElement()
  })
})
