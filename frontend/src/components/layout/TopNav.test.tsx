import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { TopNav } from '@/components/layout/TopNav'

vi.mock('@/lib/version', () => ({
  APP_DISPLAY_VERSION: 'v-test',
}))

function renderTopNav(pathname: string, onBackToLauncher?: () => void) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <TopNav onBackToLauncher={onBackToLauncher} />
    </MemoryRouter>,
  )
}

describe('TopNav truthfulness', () => {
  it('shows route context and the real app display version without a fake search control', () => {
    renderTopNav('/analysis/doc-1')

    expect(screen.getByText('学习地图')).toBeInTheDocument()
    expect(screen.getByText('v-test 本地版')).toBeInTheDocument()
    expect(screen.queryByText('P1 本地版')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('搜索当前资料')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('keeps the launcher return action functional when supplied', () => {
    const onBackToLauncher = vi.fn()
    renderTopNav('/settings', onBackToLauncher)

    expect(screen.getByText('设置')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '返回启动器' }))
    expect(onBackToLauncher).toHaveBeenCalledTimes(1)
  })

  it('stays hidden on the study workbench', () => {
    const { container } = renderTopNav('/study/doc-1')

    expect(container).toBeEmptyDOMElement()
  })
})
