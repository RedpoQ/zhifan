import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import { LauncherPanel } from './LauncherPanel'

vi.mock('@/lib/desktop-api', () => ({
  checkBackendHealth: vi.fn(),
  getBackendStatus: vi.fn(),
  getConfigStatus: vi.fn(),
  startBackend: vi.fn(),
  stopBackend: vi.fn(),
}))

const checkBackendHealth = vi.mocked(desktopApi.checkBackendHealth)
const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)
const getConfigStatus = vi.mocked(desktopApi.getConfigStatus)
const startBackend = vi.mocked(desktopApi.startBackend)

function backendStatus(
  overrides: Partial<desktopApi.BackendStatus> = {},
): desktopApi.BackendStatus {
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

function configStatus(configured: boolean): desktopApi.ConfigStatus {
  return {
    configured,
    provider: configured ? 'deepseek' : null,
    has_api_key: configured,
    base_url: configured ? 'https://api.deepseek.com' : null,
    model: configured ? 'deepseek-chat' : null,
    llm_enabled: configured,
    state: configured ? 'configured' : 'unconfigured',
    last_test_message: null,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  checkBackendHealth.mockResolvedValue(true)
  getBackendStatus.mockResolvedValue(backendStatus())
  getConfigStatus.mockResolvedValue(configStatus(false))
  startBackend.mockResolvedValue('Backend starting on port 8010')
})

afterEach(() => {
  vi.useRealTimers()
})

describe('LauncherPanel', () => {
  it('auto-opens the basic mode when the backend is healthy without an API key', async () => {
    const onOpenApp = vi.fn()

    render(
      <LauncherPanel onOpenApp={onOpenApp} onOpenSettings={vi.fn()} autoOpen />,
    )

    await waitFor(() => expect(onOpenApp).toHaveBeenCalledTimes(1))
    expect(startBackend).not.toHaveBeenCalled()
    expect(screen.getAllByText(/基础模式/).length).toBeGreaterThan(0)
  })

  it('keeps the optional AI settings entry reachable without an API key', async () => {
    const onOpenSettings = vi.fn()

    render(
      <LauncherPanel onOpenApp={vi.fn()} onOpenSettings={onOpenSettings} autoOpen={false} />,
    )

    const settingsButton = await screen.findByRole('button', { name: '配置 AI（可选）' })
    fireEvent.click(settingsButton)

    expect(onOpenSettings).toHaveBeenCalledTimes(1)
  })

  it('preserves auto-open behavior for a configured user', async () => {
    getConfigStatus.mockResolvedValue(configStatus(true))
    const onOpenApp = vi.fn()

    render(
      <LauncherPanel onOpenApp={onOpenApp} onOpenSettings={vi.fn()} autoOpen />,
    )

    await waitFor(() => expect(onOpenApp).toHaveBeenCalledTimes(1))
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('does not enter the app when backend startup fails and exposes retry diagnostics', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        has_child: false,
        controlled_by_desktop: false,
        port_in_use: false,
        status: 'error',
        message: '无法启动本地服务',
        last_error: 'spawn failed',
      }),
    )
    const onOpenApp = vi.fn()

    render(
      <LauncherPanel onOpenApp={onOpenApp} onOpenSettings={vi.fn()} autoOpen />,
    )

    await waitFor(() => expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument())
    expect(onOpenApp).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '重试启动' })).toBeInTheDocument()
    expect(screen.getAllByText('无法启动本地服务').length).toBeGreaterThan(0)
  })

  it('does not issue a duplicate frontend start while Tauri reports backend starting', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'starting',
        message: '正在等待后端健康检查',
      }),
    )

    render(
      <LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen />,
    )

    await waitFor(() =>
      expect(screen.getAllByText('正在启动本地服务，请稍候。').length).toBeGreaterThan(0),
    )
    expect(startBackend).not.toHaveBeenCalled()
  })

  it('never requests AI config while the backend stays in the starting window', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        has_child: false,
        controlled_by_desktop: false,
        port_in_use: false,
        status: 'starting',
        message: '正在等待后端健康检查',
      }),
    )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen />)

    // Cover several 2s polling ticks (window show() leads backend spawn by ~1.8s).
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000)
    })

    expect(getConfigStatus).not.toHaveBeenCalled()
    expect(startBackend).not.toHaveBeenCalled()
    expect(screen.getAllByText('正在启动本地服务，请稍候。').length).toBeGreaterThan(0)
  })

  it('loads AI config once the backend transitions from starting to running', async () => {
    vi.useFakeTimers()
    getBackendStatus
      .mockResolvedValueOnce(
        backendStatus({
          running: false,
          healthy: false,
          status: 'starting',
          message: '正在等待后端健康检查',
        }),
      )
      .mockResolvedValue(backendStatus())

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getAllByText('正在启动本地服务，请稍候。').length).toBeGreaterThan(0)
    expect(screen.getAllByText('正在检查…').length).toBeGreaterThan(0)
    expect(getConfigStatus).not.toHaveBeenCalled()

    // Next polling tick flips the backend to running and should load config.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(getConfigStatus).toHaveBeenCalled()
    expect(screen.queryByText('正在检查…')).not.toBeInTheDocument()
    expect(screen.getAllByText('AI 未配置').length).toBeGreaterThan(0)
  })

  it('still records a real AI config failure once the backend is running', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(backendStatus())
    getConfigStatus.mockRejectedValue(new Error('config unavailable'))

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    // Resolve the initial status check, then run the effect that loads config.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(getConfigStatus).toHaveBeenCalled()
    expect(screen.getAllByText('知返已就绪').length).toBeGreaterThan(0)

    fireEvent.click(screen.getByText('高级诊断'))
    expect(screen.getByText(/加载 AI 配置状态失败/)).toBeInTheDocument()
  })

  it('stops AI config requests after the backend status read fails', async () => {
    vi.useFakeTimers()
    getBackendStatus
      .mockResolvedValueOnce(backendStatus())
      .mockRejectedValue(new Error('invoke failed'))

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    // The initial running status should load AI config via the running effect.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(getConfigStatus).toHaveBeenCalled()

    // One polling tick where the status read rejects: readiness resets to false.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument()

    // Further polling must not request config from the unusable backend.
    // Clear first so the call racing inside the failing tick is not counted.
    getConfigStatus.mockClear()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(getConfigStatus).not.toHaveBeenCalled()
  })

  it('starts a stopped backend from the launcher and loads AI config once running', async () => {
    vi.useFakeTimers()
    getBackendStatus
      .mockResolvedValueOnce(
        backendStatus({
          running: false,
          healthy: false,
          has_child: false,
          controlled_by_desktop: false,
          port_in_use: false,
          status: 'stopped',
        }),
      )
      .mockResolvedValue(backendStatus())

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    // Let init() observe the stopped backend and enter handleStart().
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    // handleStart polls after 1s; the backend then reports running.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(startBackend).toHaveBeenCalled()
    expect(getConfigStatus).toHaveBeenCalled()
    expect(screen.getAllByText('知返已就绪').length).toBeGreaterThan(0)
  })
})
