import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppShell } from '@/components/layout/AppShell'
import { agentSession } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import type { AgentCapability, AgentEvent, RunView } from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'
import { resetShellRouteFamily } from '@/lib/chrome/shell-route'
import { resetRememberedSection } from '@/lib/chrome/nav-selection'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    createRun: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    cancelRun: vi.fn(),
    listConversationArtifacts: vi.fn().mockResolvedValue([]),
    getAgentCapability: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const getAgentCapability = vi.mocked(agent.getAgentCapability)
const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)

/**
 * S1 R2：进入设置页时 `AgentDock` 必须**被卸载**（不是 CSS 隐藏），而**正在执行的
 * Agent run 不得被取消**，草稿也不得丢。
 *
 * 这个文件是那条要求的证伪用例，跑的是真实外壳 + 真实会话 store：
 * - 卸载的证明是结构性的：`#agent-dock` / 面板标题行 `/agent-*` testid 都不在文档里；
 * - "run 还在跑"的证明是请求证据：卸载后 `getRun` 继续被调用（tracker 归 store 所有）；
 * - "回来能看到结果"的证明是 DOM：返回工作台后同一块面板显示终态与回复正文。
 */

function runView(runId: string, state: RunView['state'] = 'running', lastSeq = 0): RunView {
  return {
    runId,
    conversationId: 'conv_1',
    state,
    runtimeKind: 'fake',
    finishReason: null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq,
    createdAt: '2026-11-13T00:00:00Z',
    updatedAt: '2026-11-13T00:00:00Z',
  }
}

function textEvent(runId: string, seq: number, text: string): AgentEvent {
  return { runId, seq, type: 'text_delta', timestamp: '2026-11-13T00:00:01Z', payload: { text } }
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

function capability(overrides: Partial<AgentCapability> = {}): AgentCapability {
  return {
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    ...overrides,
  }
}

/** 真实外壳：`/learning` 是工作台，`/settings` 是设置布局（同一个 `AppShell`）。 */
function Path() {
  return <output data-testid="path">{useLocation().pathname}</output>
}

function renderShell(entry = '/learning') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/learning" element={<h1 data-testid="workspace-page">工作区</h1>} />
          <Route path="/settings" element={<h1 data-testid="settings-page">设置</h1>} />
        </Route>
      </Routes>
      <Path />
    </MemoryRouter>,
  )
}

function agentTrigger(): HTMLButtonElement {
  const button = document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')
  if (!button) throw new Error('agent trigger not rendered')
  return button
}

/** 进入设置：走侧栏底部那个入口（用户真实路径）。 */
function openSettings() {
  const link = document.querySelector<HTMLAnchorElement>('aside.shell-sidebar footer a[href="/settings"]')
  if (!link) throw new Error('settings entry not rendered')
  fireEvent.click(link)
}

beforeEach(() => {
  localStorage.clear()
  workspaceStore.reset()
  resetChromeLayout()
  resetRememberedSection()
  resetShellRouteFamily()
  agentSession.reset()
  vi.clearAllMocks()
  getAgentCapability.mockResolvedValue(capability())
  getConfigStatus.mockResolvedValue({
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-chat',
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  })
})

describe('进入设置页时 AgentDock 被卸载，但在途 run 继续', () => {
  it('unmounts the panel, keeps polling the in-flight run, and shows the result after returning', async () => {
    createRun.mockResolvedValue(runView('run_1'))
    getRun.mockResolvedValue(runView('run_1'))
    getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })

    const { container } = renderShell('/learning')
    // 打开面板：恢复入口在顶栏（关闭态），打开后开关移到面板标题右端。
    fireEvent.click(agentTrigger())
    const textarea = await screen.findByRole('textbox')
    expect(container.querySelector('#agent-dock')).not.toBeNull()
    expect(screen.getByTestId('agent-panel-header')).toBeInTheDocument()

    // 发一条：run 起来（running），tracker 开始轮询。
    fireEvent.change(textarea, { target: { value: '解释一下二分查找' } })
    fireEvent.click(document.querySelector('form button[type="submit"]') as HTMLElement)
    await waitFor(() => expect(getRun).toHaveBeenCalled())
    expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'running')

    // 进入设置：面板被卸载（结构性证明，不是 CSS 隐藏）。
    openSettings()
    await waitFor(() => expect(screen.getByTestId('settings-page')).toBeInTheDocument())
    expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content')
    expect(container.querySelector('#agent-dock')).toBeNull()
    expect(screen.queryByTestId('agent-panel-header')).toBeNull()
    expect(screen.queryByTestId('agent-run-state')).toBeNull()
    expect(screen.queryByRole('textbox')).toBeNull()
    // 学习侧栏同样不在了（设置布局只有分类导航）。
    expect(container.querySelector('aside.shell-sidebar')).toBeNull()
    expect(screen.getByRole('navigation', { name: '设置分类' })).toBeInTheDocument()

    // run 没有被取消：卸载之后轮询仍在继续（tracker 的所有者是 store，不是组件）。
    const callsAtSettings = getRun.mock.calls.length
    await act(async () => {
      await wait(700)
    })
    expect(getRun.mock.calls.length).toBeGreaterThan(callsAtSettings)

    // run 到达终态：下一次轮询就能拿到，并带上回复正文。
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [textEvent('run_1', 1, '二分查找每次把区间折半。')],
      nextCursor: 1,
      hasMore: false,
    })
    getRun.mockResolvedValue(runView('run_1', 'completed', 1))
    await act(async () => {
      await wait(700)
    })

    // 返回工作台：同一块面板、同一份会话，显示进度与最终结果。
    await act(async () => {
      fireEvent.click(screen.getByTestId('settings-back-to-workspace'))
    })
    await waitFor(() => expect(screen.getByTestId('workspace-page')).toBeInTheDocument())
    expect(container.querySelector('#agent-dock')).not.toBeNull()
    expect(await screen.findByTestId('agent-run-state')).toHaveAttribute('data-state', 'completed')
    expect(screen.getByTestId('agent-reply')).toHaveTextContent('二分查找每次把区间折半。')
    // 面板仍是打开状态：用户离开时它是开的，回来时还是开的（开合是外壳偏好，不是组件状态）。
    expect(screen.getByTestId('agent-panel-header')).toBeInTheDocument()
  })

  it('keeps an unsent draft across the settings round trip', async () => {
    const { container } = renderShell('/learning')
    fireEvent.click(agentTrigger())
    const textarea = await screen.findByRole('textbox')
    fireEvent.change(textarea, { target: { value: '还没发出去的草稿' } })
    expect(createRun).not.toHaveBeenCalled()

    openSettings()
    expect(screen.getByTestId('path')).toHaveTextContent('/settings')
    await waitFor(() => expect(screen.getByTestId('settings-page')).toBeInTheDocument())
    expect(container.querySelector('#agent-dock')).toBeNull()

    await act(async () => {
      fireEvent.click(screen.getByTestId('settings-back-to-workspace'))
    })
    await waitFor(() => expect(screen.getByTestId('workspace-page')).toBeInTheDocument())
    expect(await screen.findByRole('textbox')).toHaveValue('还没发出去的草稿')
    expect(createRun).not.toHaveBeenCalled()
  })

  it('does not abort an in-flight createRun when the panel is unmounted by navigation', async () => {
    // PM 明确点名的风险：进设置页不能把还没返回的 POST /agent/runs 打断。
    let resolveCreate!: (run: RunView) => void
    createRun.mockImplementation(
      (_input, signal?: AbortSignal) =>
        new Promise<RunView>((resolve, reject) => {
          resolveCreate = resolve
          signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        }),
    )
    getRun.mockResolvedValue(runView('run_1'))
    getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })

    renderShell('/learning')
    fireEvent.click(agentTrigger())
    const textarea = await screen.findByRole('textbox')
    fireEvent.change(textarea, { target: { value: '第一个问题' } })
    fireEvent.click(document.querySelector('form button[type="submit"]') as HTMLElement)
    await waitFor(() => expect(createRun).toHaveBeenCalledTimes(1))
    const signal = createRun.mock.calls[0]![1]
    expect(signal).toBeInstanceOf(AbortSignal)

    openSettings()
    await waitFor(() => expect(screen.getByTestId('settings-page')).toBeInTheDocument())
    // 导航卸载：请求没有被中止，run 仍然会被接管并开始跟踪。
    expect(signal!.aborted).toBe(false)
    resolveCreate(runView('run_1'))
    await waitFor(() => expect(getRun).toHaveBeenCalled())
  })

  it('still stops local tracking when the user closes the panel (W-1 untouched)', async () => {
    createRun.mockResolvedValue(runView('run_1'))
    getRun.mockResolvedValue(runView('run_1'))
    getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })

    renderShell('/learning')
    fireEvent.click(agentTrigger())
    const textarea = await screen.findByRole('textbox')
    fireEvent.change(textarea, { target: { value: '第一个问题' } })
    fireEvent.click(document.querySelector('form button[type="submit"]') as HTMLElement)
    await waitFor(() => expect(getRun).toHaveBeenCalled())

    // 用户点关闭：W-1 照旧——停止本地跟踪，不再请求 /api/agent/*。
    const header = within(screen.getByTestId('agent-panel-header'))
    fireEvent.click(header.getByLabelText('教练菜单'))
    expect(header.getByRole('switch', { name: '长期追问偏好' })).toBeVisible()
    fireEvent.click(header.getByRole('button', { name: '关闭教练' }))
    const afterClose = getRun.mock.calls.length
    await act(async () => {
      await wait(700)
    })
    expect(getRun.mock.calls.length).toBe(afterClose)
  })
})
