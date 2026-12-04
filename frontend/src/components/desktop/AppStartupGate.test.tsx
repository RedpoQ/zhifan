import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import {
  POLL_BACKOFF_SCHEDULE_MS,
  POLL_INTERVAL_MS,
  SLOW_THRESHOLD_MS,
  STARTUP_EXIT_DURATION_MS,
  STARTUP_REVEAL_DELAY_MS,
  START_TIMEOUT_MS,
  deriveStartupView,
  nextPollDelayMs,
} from '@/lib/desktop-startup'
import { AppStartupGate } from './AppStartupGate'

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: vi.fn(),
  startBackend: vi.fn(),
}))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)
const startBackend = vi.mocked(desktopApi.startBackend)

function backendStatus(overrides: Partial<desktopApi.BackendStatus> = {}): desktopApi.BackendStatus {
  return {
    running: true,
    healthy: true,
    has_child: true,
    controlled_by_desktop: true,
    port: 8010,
    port_in_use: true,
    status: 'running',
    message: '后端服务运行中',
    recent_logs: [],
    last_error: null,
    last_health_error: null,
    last_exit_code: null,
    command: null,
    cwd: null,
    ...overrides,
  }
}

function renderGate() {
  return render(
    <AppStartupGate>
      <div data-testid="workspace">资料中心</div>
    </AppStartupGate>,
  )
}

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

/**
 * 启动门的三个阶段用结构判定，不靠文案：每个阶段都有自己的 `data-testid` /
 * 元素形状（splash 的 status 区、诊断的 details、失败卡片的 h1）。
 */
function gate(): HTMLElement {
  return screen.getByTestId('desktop-startup-gate')
}

/** 启动/慢启动闪屏的状态区；只有闪屏阶段才有它。 */
function splashStatus(): HTMLElement | null {
  return screen.queryByTestId('startup-status')
}

/** 诊断面板（`<details>`）；两个阶段里只有当它被挂载时才存在。 */
function diagnostics(): HTMLElement | null {
  const element = document.querySelector('details')
  return element instanceof HTMLElement ? element : null
}

/**
 * 启动门里的动作按钮：恢复卡片是 [重试, 查看诊断]，慢启动闪屏只有 [查看诊断]，
 * 其余阶段没有按钮。按角色 + 顺序取，不靠按钮文案。
 */
function gateButtons(): HTMLElement[] {
  return within(gate()).queryAllByRole('button')
}

function retryButton(): HTMLElement {
  const [first] = gateButtons()
  if (!first) throw new Error('retry button not rendered')
  return first
}

function diagnosticsButton(): HTMLElement {
  const last = gateButtons().at(-1)
  if (!last) throw new Error('diagnostics button not rendered')
  return last
}

beforeEach(() => {
  getBackendStatus.mockResolvedValue(backendStatus())
  startBackend.mockResolvedValue('started')
})

afterEach(() => {
  vi.useRealTimers()
})

describe('deriveStartupView', () => {
  it('maps the same facts to initializing, slow, ready and error in one place', () => {
    expect(deriveStartupView({ status: null, slow: false, timedOut: false, failure: null }).phase).toBe(
      'initializing',
    )
    expect(
      deriveStartupView({ status: backendStatus({ running: false, healthy: false, status: 'starting' }), slow: true, timedOut: false, failure: null }).slow,
    ).toBe(true)
    expect(deriveStartupView({ status: backendStatus(), slow: true, timedOut: true, failure: null }).phase).toBe(
      'ready',
    )
    expect(deriveStartupView({ status: null, slow: false, timedOut: true, failure: null }).phase).toBe('error')
    expect(deriveStartupView({ status: null, slow: false, timedOut: false, failure: 'read' }).phase).toBe('error')
  })
})

describe('AppStartupGate', () => {
  it('renders the workspace as soon as the desktop backend is running and healthy', async () => {
    renderGate()

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(splashStatus()).not.toBeInTheDocument()
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('enters the workspace without asking for or reading AI configuration', async () => {
    renderGate()

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    // The gate only consumes getBackendStatus/startBackend; the mocked module has no
    // getConfigStatus, so any config read would have thrown instead of reaching ready.
    expect(screen.queryByText(/API Key/)).not.toBeInTheDocument()
  })

  it('shows a recovery screen instead of the workspace when the status read fails', async () => {
    getBackendStatus.mockRejectedValue(new Error('ipc unavailable'))

    renderGate()

    const recovery = await screen.findByTestId('desktop-startup-gate')
    // 阶段与失败分类由 `deriveStartupView` 派生，测试读结构而不是读文案。
    //
    // `findBy*` 只保证门存在，而门在「启动中」就已经渲染了：失败分类要等
    // `getBackendStatus` 的 rejection 被消费之后才派生。CI 上三个 job 抢一台机器时，
    // 这条断言曾经读到还没翻转的初始状态而变红（同代码重跑即绿）。等的必须是
    // 状态的**到达**，不是元素的出现。
    await waitFor(() => {
      const gate = screen.getByTestId('desktop-startup-gate')
      expect(gate).toHaveAttribute('data-state', 'error')
      expect(gate).toHaveAttribute('data-reason', 'backend-unavailable')
    })
    // The recovery screen keeps the existing desktop card, retry and diagnostics.
    expect(recovery.querySelector('details')).not.toBeNull()
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
    expect(retryButton()).toBeInTheDocument()
    expect(diagnosticsButton()).toBeInTheDocument()
  })

  it('starts with a lightweight full-screen splash, not a card page with diagnostics', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    expect(screen.getByTestId('desktop-startup-gate')).toBeInTheDocument()
    expect(splashStatus()).not.toBeNull()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    expect(screen.getByTestId('startup-status')).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    expect(diagnostics()).toBeNull()
    expect(gateButtons()).toHaveLength(0)
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('reports a classified backend failure from the status contract', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        message: null,
        last_error: 'Address already in use (os error 10048)',
        last_health_error: null,
      }),
    )

    renderGate()

    await waitFor(() => expect(gate()).toHaveAttribute('data-reason', 'port-conflict'))
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('does not start or restart the backend while it is already starting', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(splashStatus()).not.toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS + 4000)
    })

    expect(startBackend).not.toHaveBeenCalled()
    expect(getBackendStatus.mock.calls.length).toBeGreaterThan(1)
  })

  it('starts a stopped backend exactly once and keeps polling', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(backendStatus({ running: false, healthy: false, status: 'stopped' }))

    renderGate()
    await flush()
    expect(startBackend).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 3)
    })

    expect(startBackend).toHaveBeenCalledTimes(1)
    expect(getBackendStatus.mock.calls.length).toBeGreaterThan(1)
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('switches to the slow hint after the slow threshold and never fakes progress', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(gateButtons()).toHaveLength(0)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS)
    })

    // Still the same lightweight splash: one extra line and the diagnostics entry.
    expect(splashStatus()).not.toBeNull()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    // 慢启动只多一条提示和一个诊断入口：按钮从 0 变 1，阶段仍是 initializing。
    expect(gateButtons()).toHaveLength(1)
    expect(gate()).toHaveAttribute('data-state', 'initializing')
    expect(diagnosticsButton()).toBeInTheDocument()
    expect(diagnostics()).toBeNull()
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()

    fireEvent.click(diagnosticsButton())

    expect(diagnostics()).not.toBeNull()
    expect(diagnostics()).toHaveTextContent('starting')
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('fails with a retry action after the startup timeout and does not auto-retry forever', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS)
    })

    expect(gate()).toHaveAttribute('data-state', 'error')
    expect(gate()).toHaveAttribute('data-reason', 'backend-unavailable')
    expect(retryButton()).toBeInTheDocument()
    expect(startBackend).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS * 2)
    })
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('retries a failed start once and enters the workspace when the backend recovers', async () => {
    getBackendStatus
      .mockResolvedValueOnce(
        backendStatus({ running: false, healthy: false, status: 'error', last_error: 'spawn failed' }),
      )
      .mockResolvedValue(backendStatus())

    renderGate()
    // 同 diagnostics 那处：等按钮真的渲染出来再点，不要只等容器出现。
    const retryEntry = (await within(await screen.findByTestId('desktop-startup-gate')).findAllByRole(
      'button',
    ))[0]
    if (!retryEntry) throw new Error('retry button not rendered')
    fireEvent.click(retryEntry)

    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
    expect(startBackend).toHaveBeenCalledTimes(1)
  })

  it('does not issue concurrent start requests on repeated retry clicks', async () => {
    let resolveStart: ((message: string) => void) | undefined
    startBackend.mockReturnValue(
      new Promise<string>((resolve) => {
        resolveStart = resolve
      }),
    )
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'error', last_error: 'spawn failed' }),
    )

    renderGate()
    const retry = await screen.findByTestId('desktop-startup-gate').then(() => retryButton())
    fireEvent.click(retry)
    fireEvent.click(retry)
    await flush()

    expect(startBackend).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolveStart?.('started')
    })
  })

  it('shows the real status and recent logs in diagnostics', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        last_error: 'spawn failed',
        recent_logs: ['[auto-start] failed to spawn backend'],
      }),
    )

    renderGate()
    // 必须先等到「按钮真的渲染出来」再点击。原来的写法只 `findByTestId` 等容器出现，
    // 随即同步取按钮；全量并行跑时 React 慢一拍就取不到按钮而抛错
    // （单跑 5/5 绿、全量稳定红，就是这种竞态）。
    const buttons = await within(await screen.findByTestId('desktop-startup-gate')).findAllByRole(
      'button',
    )
    const diagnosticsEntry = buttons.at(-1)
    if (!diagnosticsEntry) throw new Error('diagnostics button not rendered')
    fireEvent.click(diagnosticsEntry)

    expect(diagnostics()).toHaveTextContent('error')
    expect(diagnostics()).toHaveTextContent('[auto-start] failed to spawn backend')
    // 持久日志已移出可执行文件目录：诊断面板指向应用日志目录，不写本机绝对路径。
    expect(diagnostics()).toHaveTextContent(/应用日志目录/)
    expect(diagnostics()).not.toHaveTextContent(/desktop-startup\.log/)
  })

  it('stops polling and clears the slow/timeout timers once the workspace is ready', async () => {
    vi.useFakeTimers()

    renderGate()
    await flush()
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    const callsWhenReady = getBackendStatus.mock.calls.length

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5 + SLOW_THRESHOLD_MS + START_TIMEOUT_MS)
    })

    expect(getBackendStatus.mock.calls.length).toBe(callsWhenReady)
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    // The cleared timers must not push a late slow hint or timeout error over the app.
    expect(screen.queryByTestId('desktop-startup-gate')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('clears polling timers on unmount', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    const { unmount } = renderGate()
    await flush()
    const callsBeforeUnmount = getBackendStatus.mock.calls.length

    unmount()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5)
    })

    expect(getBackendStatus.mock.calls.length).toBe(callsBeforeUnmount)
  })

  it('computes front-loaded fast backoff schedule before falling back to 2s polling', () => {
    expect(POLL_BACKOFF_SCHEDULE_MS).toEqual([200, 400, 800, 1600, 2000])
    expect(nextPollDelayMs(0)).toBe(200)
    expect(nextPollDelayMs(1)).toBe(400)
    expect(nextPollDelayMs(2)).toBe(800)
    expect(nextPollDelayMs(3)).toBe(1600)
    expect(nextPollDelayMs(4)).toBe(2000)
    expect(nextPollDelayMs(99)).toBe(2000)
  })

  it('polls on fast backoff intervals (200ms -> 400ms -> 800ms) during cold start', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(200)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(400)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(3)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(800)
    })
    expect(getBackendStatus).toHaveBeenCalledTimes(4)
  })

  it('renders formal vector BrandLogo and 2px progress bar, suppresses splash <150ms, and fades in/out around 150ms', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    // <150ms: splash stays invisible to avoid flash
    expect(gate()).toHaveAttribute('data-splash-visible', 'false')
    expect(screen.getByTestId('brand-logo').tagName.toLowerCase()).toBe('svg')
    expect(screen.getByTestId('startup-indicator')).toHaveClass('h-[2px]')
    expect(screen.queryByText('知')).not.toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STARTUP_REVEAL_DELAY_MS)
    })
    expect(gate()).toHaveAttribute('data-splash-visible', 'true')

    // Transition to ready on the next poll (at t=200ms, 50ms after reveal) -> mounts workspace + 150ms fade-out overlay
    getBackendStatus.mockResolvedValue(backendStatus())
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByTestId('workspace')).toBeInTheDocument()
    const exitOverlay = screen.getByTestId('startup-exit-overlay')
    expect(exitOverlay).toBeInTheDocument()
    expect(exitOverlay).toHaveClass('zhifan-startup-exit')
    expect(exitOverlay).not.toHaveClass('opacity-0')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(STARTUP_EXIT_DURATION_MS)
    })
    expect(screen.queryByTestId('startup-exit-overlay')).not.toBeInTheDocument()
  })

  it('renders minimal single-column error screen with clipboard copy, Enter retry, and Esc diagnostics collapse', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    // Keep the error phase stable until Enter; a background poll must not win the race.
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'error',
        last_error: 'Address already in use (os error 10048)',
        recent_logs: ['[auto-start] port 8010 busy'],
      }),
    )
    startBackend.mockImplementation(async () => {
      getBackendStatus.mockResolvedValue(backendStatus())
      return 'started'
    })

    renderGate()
    await waitFor(() => expect(gate()).toHaveAttribute('data-state', 'error'))
    const recovery = gate()
    expect(recovery.querySelector('header')).toBeNull()
    expect(screen.queryByText('本地优先的个人主动学习工作台')).not.toBeInTheDocument()
    expect(screen.queryByText('知返桌面版')).not.toBeInTheDocument()
    expect(screen.getByTestId('brand-logo')).toBeInTheDocument()

    // Open diagnostics & copy
    fireEvent.click(diagnosticsButton())
    expect(diagnostics()).toHaveAttribute('open')
    const copyBtn = screen.getByTestId('copy-diagnostics-button')
    fireEvent.click(copyBtn)
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    expect(writeText.mock.calls[0]?.[0]).toContain('[auto-start] port 8010 busy')
    expect(copyBtn).toHaveTextContent('已复制')

    // Esc collapses diagnostics
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(diagnostics()).not.toHaveAttribute('open')

    // Enter triggers retry and enters workspace
    fireEvent.keyDown(window, { key: 'Enter' })
    expect(await screen.findByTestId('workspace')).toBeInTheDocument()
  })
})
