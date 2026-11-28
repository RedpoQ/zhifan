import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DesktopPage } from './DesktopPage'

// The gate has its own focused suite; here it is a pass-through so the assertions are
// about what DesktopPage renders once the desktop backend is ready.
vi.mock('@/components/desktop/AppStartupGate', () => ({
  AppStartupGate: ({ children }: { children: ReactNode }) => <>{children}</>,
}))

vi.mock('@/pages/TodayDeskPage', () => ({
  TodayDeskPage: () => (
    <div>
      <h1>今日学习台</h1>
      <p data-testid="threads-entry-hint">开始学习</p>
    </div>
  ),
}))
vi.mock('@/pages/StudyThreadsEntryPage', () => ({
  StudyThreadsEntryPage: () => (
    <div>
      <h1>正在做的事 · 学习线程</h1>
      <p data-testid="threads-entry-hint">开始新学习</p>
    </div>
  ),
}))
vi.mock('@/pages/OverviewPage', () => ({
  OverviewPage: () => (
    <div>
      <h1>概览</h1>
      <p data-testid="overview-continue-hint">继续学习</p>
    </div>
  ),
}))
vi.mock('@/pages/SettingsPage', () => ({ SettingsPage: () => <h1>设置页</h1> }))
vi.mock('@/pages/StudyWorkbenchPage', () => ({ StudyWorkbenchPage: () => <h1>兼容工作台</h1> }))
vi.mock('@/pages/AnalysisPage', () => ({ AnalysisPage: () => <h1>学习地图页</h1> }))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

function renderDesktop(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <DesktopPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
})

describe('DesktopPage', () => {
  it('opens straight into the workspace without a launcher screen', async () => {
    renderDesktop('/')

    expect(await screen.findByRole('heading', { name: '今日学习台' })).toBeInTheDocument()
    expect(screen.getByTestId('threads-entry-hint')).toBeInTheDocument()
    expect(screen.queryByText('准备知返')).not.toBeInTheDocument()
    expect(screen.queryByText(/启动台/)).not.toBeInTheDocument()
    expect(screen.queryByText(/学习训练系统/)).not.toBeInTheDocument()
  })

  it('keeps /settings reachable inside the app shell', async () => {
    renderDesktop('/settings')

    expect(await screen.findByRole('heading', { name: '设置页' })).toBeInTheDocument()
    expect(screen.queryByText('准备知返')).not.toBeInTheDocument()
  })

  it('renders a deep link directly instead of falling back to a launcher', async () => {
    renderDesktop('/study/doc-1')

    expect(await screen.findByRole('heading', { name: '兼容工作台' })).toBeInTheDocument()
    expect(screen.queryByText('准备知返')).not.toBeInTheDocument()
  })
})
