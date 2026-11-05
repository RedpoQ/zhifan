import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import {
  POLL_INTERVAL_MS,
  SLOW_THRESHOLD_MS,
  START_TIMEOUT_MS,
  deriveStartupView,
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
    expect(screen.queryByText('正在打开知返…')).not.toBeInTheDocument()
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

    expect(await screen.findByText('无法读取本地服务状态')).toBeInTheDocument()
    // The recovery screen keeps the existing desktop card, retry and diagnostics.
    expect(screen.getByText('知返桌面版')).toBeInTheDocument()
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看诊断' })).toBeInTheDocument()
  })

  it('starts with a lightweight full-screen splash, not a card page with diagnostics', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()

    expect(screen.getByTestId('desktop-startup-gate')).toBeInTheDocument()
    expect(screen.getByText('正在打开知返…')).toBeInTheDocument()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    expect(screen.getByTestId('startup-status')).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByText('知返桌面版')).not.toBeInTheDocument()
    expect(screen.queryByText('高级诊断')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看诊断' })).not.toBeInTheDocument()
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

    expect(await screen.findByText(/端口被其他程序占用/)).toBeInTheDocument()
    expect(screen.queryByTestId('workspace')).not.toBeInTheDocument()
  })

  it('does not start or restart the backend while it is already starting', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: false, healthy: false, status: 'starting' }),
    )

    renderGate()
    await flush()
    expect(screen.getByText('正在打开知返…')).toBeInTheDocument()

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
    expect(screen.queryByText('仍在准备本地服务')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看诊断' })).not.toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS)
    })

    // Still the same lightweight splash: one extra line and the diagnostics entry.
    expect(screen.getByText('正在打开知返…')).toBeInTheDocument()
    expect(screen.getByTestId('startup-indicator')).toBeInTheDocument()
    expect(screen.getByText('仍在准备本地服务')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看诊断' })).toBeInTheDocument()
    expect(screen.queryByText('高级诊断')).not.toBeInTheDocument()
    expect(screen.queryByText('知返桌面版')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '查看诊断' }))

    expect(screen.getByText('高级诊断')).toBeInTheDocument()
    expect(screen.getByText('状态：starting')).toBeInTheDocument()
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

    expect(screen.getByText(/本地服务启动时间超过预期/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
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
    fireEvent.click(await screen.findByRole('button', { name: '重试' }))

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
    const retry = await screen.findByRole('button', { name: '重试' })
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
    fireEvent.click(await screen.findByRole('button', { name: '查看诊断' }))

    expect(screen.getByText('状态：error')).toBeInTheDocument()
    expect(screen.getByText('[auto-start] failed to spawn backend')).toBeInTheDocument()
    expect(screen.getByText(/desktop-startup\.log/)).toBeInTheDocument()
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
    expect(screen.queryByText('仍在准备本地服务')).not.toBeInTheDocument()
    expect(screen.queryByText(/启动失败/)).not.toBeInTheDocument()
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
})
