import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import { LauncherPanel, SLOW_THRESHOLD_MS, START_TIMEOUT_MS } from './LauncherPanel'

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
const stopBackend = vi.mocked(desktopApi.stopBackend)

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

  it('does not enter the app when backend startup fails and offers retry plus diagnostics', async () => {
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
    expect(
      screen.getAllByText('知返的本地服务没有成功启动。请重试；如果仍然失败，可以查看诊断了解原因。')
        .length,
    ).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看诊断' })).toBeInTheDocument()
    // 非 AI 原因的启动故障不以调整 AI 配置作为默认修复引导。
    expect(screen.queryByRole('button', { name: /AI 配置/ })).not.toBeInTheDocument()
    // 原始错误留在诊断层，普通文案不展示。
    expect(screen.getByRole('status')).not.toHaveTextContent('spawn failed')
    const diagnostics = screen.getByText('高级诊断').closest('details')
    expect(diagnostics).not.toHaveAttribute('open')

    fireEvent.click(screen.getByRole('button', { name: '查看诊断' }))
    expect(diagnostics).toHaveAttribute('open')
    expect(screen.getByText(/spawn failed/)).toBeInTheDocument()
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
      expect(screen.getAllByText('正在准备本地学习空间，请稍候。').length).toBeGreaterThan(0),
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
    expect(screen.getAllByText('正在准备本地学习空间，请稍候。').length).toBeGreaterThan(0)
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
    expect(screen.getAllByText('正在准备本地学习空间，请稍候。').length).toBeGreaterThan(0)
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

    // The unified 2s poll observes the backend turning running.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(startBackend).toHaveBeenCalled()
    expect(getConfigStatus).toHaveBeenCalled()
    expect(screen.getAllByText('知返已就绪').length).toBeGreaterThan(0)
  })

  it('opens with the app identity while the first status check is pending', () => {
    getBackendStatus.mockReturnValue(new Promise(() => {}))

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    expect(screen.getByRole('heading', { name: '正在打开知返…' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('正在准备本地学习空间，请稍候。')
    expect(screen.queryByText(/\d+\s*%/)).not.toBeInTheDocument()
  })

  it('switches to an honest slow hint only after the measured cold-start threshold', async () => {
    vi.useFakeTimers()
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        status: 'starting',
        message: '正在等待后端健康检查',
      }),
    )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SLOW_THRESHOLD_MS - 1)
    })
    expect(screen.getByRole('heading', { name: '正在打开知返…' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看诊断' })).not.toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(screen.getByRole('heading', { name: '仍在准备本地服务' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/本地服务还在准备中/)
    // 不显示虚假百分比。
    expect(screen.queryByText(/\d+\s*%/)).not.toBeInTheDocument()

    // 仍在准备时后续轮询不会把 slow 退回 preparing。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000)
    })
    expect(screen.getByRole('heading', { name: '仍在准备本地服务' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '查看诊断' }))
    expect(screen.getByText('高级诊断').closest('details')).toHaveAttribute('open')
  })

  it('explains a port conflict instead of a generic startup failure', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        has_child: false,
        port_in_use: true,
        status: 'error',
        message: '端口 8010 被其他进程占用或服务异常',
        last_error: '端口 8010 被其他进程占用或服务异常',
      }),
    )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await waitFor(() => expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument())
    expect(screen.getByRole('status')).toHaveTextContent(/端口被其他程序占用/)
  })

  it('distinguishes a responding but incompatible service on the port', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({
        running: false,
        healthy: false,
        has_child: false,
        port_in_use: true,
        status: 'error',
        message: '端口 8010 被其他进程占用或服务异常',
        last_error: '端口 8010 被其他进程占用或服务异常',
        // 合并后 lib.rs 的真实文本：2xx 但 service 不匹配。
        last_health_error:
          "health endpoint identified service 'other-service' instead of 'zhifan-backend'",
      }),
    )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await waitFor(() => expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument())
    expect(screen.getByRole('status')).toHaveTextContent(/不是健康的知返本地服务/)
  })

  it('accepts a retry as soon as the timeout failure is shown even when probes are slow', async () => {
    vi.useFakeTimers()
    // Rust 的健康探测最多等待约 1.5s。让每次状态读取都耗这么久，旧实现里
    // 「15 轮 ×（1s 等待 + 探测）」会把启动锁占过超时提示出现的时刻。
    const stopped = backendStatus({
      running: false,
      healthy: false,
      has_child: false,
      controlled_by_desktop: false,
      port_in_use: false,
      status: 'stopped',
    })
    const starting = backendStatus({
      running: false,
      healthy: false,
      status: 'starting',
      message: '正在等待后端健康检查',
    })
    let probes = 0
    getBackendStatus.mockImplementation(
      () =>
        new Promise((resolve) => {
          setTimeout(() => resolve(probes++ === 0 ? stopped : starting), 1500)
        }),
    )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    // 首次探测 1.5s 后才看到 stopped 并开始启动；超时从那时起算。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS + 2000)
    })
    expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument()

    // 旧的启动任务此时已结束，重试应立即发起新的启动请求。
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(startBackend).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('heading', { name: '正在打开知返…' })).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
  })

  it('keeps the timeout failure visible until the user retries', async () => {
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
      .mockResolvedValue(
        backendStatus({
          running: false,
          healthy: false,
          status: 'starting',
          message: '正在等待后端健康检查',
        }),
      )

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(START_TIMEOUT_MS + 2000)
    })

    expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/启动时间超过预期/)

    // 轮询仍看到 starting，但已判超时，失败提示不应被冲掉。
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000)
    })
    expect(screen.getByRole('heading', { name: '启动失败' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    expect(screen.getByRole('heading', { name: '正在打开知返…' })).toBeInTheDocument()
    expect(startBackend).toHaveBeenCalledTimes(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
  })

  it('offers a stop retry when stopping the local service fails', async () => {
    getBackendStatus.mockResolvedValue(
      backendStatus({ running: true, healthy: true, status: 'running' }),
    )
    stopBackend.mockRejectedValue(new Error('TerminateJobObject failed'))

    render(<LauncherPanel onOpenApp={vi.fn()} onOpenSettings={vi.fn()} autoOpen={false} />)

    await waitFor(() =>
      expect(screen.getByRole('button', { name: '停止本地服务' })).toBeInTheDocument(),
    )
    fireEvent.click(screen.getByRole('button', { name: '停止本地服务' }))

    await waitFor(() => expect(screen.getByRole('heading', { name: '停止失败' })).toBeInTheDocument())
    expect(screen.getByRole('button', { name: '重试停止' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重试停止' }))
    expect(stopBackend).toHaveBeenCalledTimes(2)
  })
})
