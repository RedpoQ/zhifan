import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { resetChromeLayout, setAgentOpen } from '@/lib/chrome/layout-preferences'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))
vi.mock('@/components/layout/AgentDock', () => ({
  AgentDock: () => {
    throw new Error('injected AgentDock failure')
  },
}))

function Page({ name }: { name: string }) {
  return <h1>{name}</h1>
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AppShell AgentDock error boundary', () => {
  it('contains an injected AgentDock render failure while shell navigation remains interactive', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    localStorage.clear()
    workspaceStore.reset()
    resetChromeLayout()
    setAgentOpen(true)
    resetRememberedSection()

    render(
      <MemoryRouter initialEntries={['/threads/thread-1']}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/threads/:threadId" element={<Page name="线程工作区" />} />
            <Route path="/" element={<Page name="学习线程列表页" />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    expect(screen.getByRole('status')).toHaveTextContent('这块内容暂时无法显示。')
    expect(screen.getByRole('status')).toHaveTextContent('仍会继续')
    expect(screen.getByRole('button', { name: '关闭 Agent' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '关闭 Agent' }))
    const closedAgent = document.querySelector('aside[aria-label="Agent"]') as HTMLElement
    expect(closedAgent.hidden).toBe(true)
    expect(screen.getByRole('button', { name: '打开 Agent' })).toBeInTheDocument()
    const sidebar = document.querySelector('aside.shell-sidebar')
    expect(sidebar).not.toBeNull()
    // 侧栏现在只剩一级入口「开始新学习」（/threads 已是第一项，点它去它的首页 `/`）。
    fireEvent.click(within(sidebar as HTMLElement).getByRole('link', { name: '开始新学习' }))
    expect(screen.getByRole('heading', { name: '学习线程列表页' })).toBeInTheDocument()
  })

  it('does not leave fallback controls reachable after the Agent panel is closed', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    localStorage.clear()
    workspaceStore.reset()
    resetChromeLayout()
    setAgentOpen(true)
    resetRememberedSection()

    render(
      <MemoryRouter initialEntries={['/threads/thread-1']}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/threads/:threadId" element={<Page name="线程工作区" />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    act(() => setAgentOpen(false))
    const agent = document.querySelector('aside[aria-label="Agent"]') as HTMLElement
    expect(agent.hidden).toBe(true)
  })
})
