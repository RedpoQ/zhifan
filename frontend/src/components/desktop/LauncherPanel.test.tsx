import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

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
})
