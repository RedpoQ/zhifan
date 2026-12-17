import { StrictMode } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import type { BackendStatus } from '@/lib/desktop-api'
import { LocalServiceDiagnostics } from './LocalServiceDiagnostics'

const desktopMock = vi.hoisted(() => ({
  isTauri: false,
}))

vi.mock('@/lib/desktop-api', () => ({
  isDesktopMode: () => desktopMock.isTauri,
  getBackendStatus: vi.fn(),
  getDiagnosticLogInfo: vi.fn(),
  clearDiagnosticLogs: vi.fn(),
}))

const transportMock = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  API_BASE_URL: 'http://127.0.0.1:18020',
  getTransport: () => transportMock,
}))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)
const getDiagnosticLogInfo = vi.mocked(desktopApi.getDiagnosticLogInfo)
const clearDiagnosticLogs = vi.mocked(desktopApi.clearDiagnosticLogs)

beforeEach(() => {
  vi.clearAllMocks()
  desktopMock.isTauri = false
  transportMock.send.mockResolvedValue({
    status: 200,
    contentType: 'application/json',
    text: '{"status":"ok"}',
  })
})

describe('LocalServiceDiagnostics', () => {
  it('reports running in web mode on non-8010 ports via Transport /health without calling getBackendStatus', async () => {
    render(<LocalServiceDiagnostics />)

    const badge = await screen.findByTestId('local-service-status-badge')
    // The badge renders as 正在读取… before /health resolves, so findByTestId
    // matches on the first frame. Wait for the settled label, not the element.
    await waitFor(() => expect(badge).toHaveTextContent('运行中'))
    expect(screen.getByText('网页模式')).toBeInTheDocument()
    expect(screen.getByText('正常')).toBeInTheDocument()
    expect(screen.getByText('http://127.0.0.1:18020')).toBeInTheDocument()
    expect(screen.queryByText(/8010/)).toBeNull()
    expect(screen.queryByRole('button', { name: '清除诊断日志' })).toBeNull()
    expect(getBackendStatus).not.toHaveBeenCalled()
    expect(getDiagnosticLogInfo).not.toHaveBeenCalled()
  })

  it('reports disconnected in web mode when /health fails or returns non-2xx', async () => {
    transportMock.send.mockRejectedValueOnce(new Error('network down'))
    render(<LocalServiceDiagnostics />)

    const badge = await screen.findByTestId('local-service-status-badge')
    expect(badge).toHaveTextContent('未连接')
    expect(screen.getByText('无法连接当前服务地址（http://127.0.0.1:18020）')).toBeInTheDocument()

    transportMock.send.mockResolvedValueOnce({
      status: 200,
      contentType: 'application/json',
      text: '{"status":"ok"}',
    })
    fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
    await waitFor(() =>
      expect(screen.getByTestId('local-service-status-badge')).toHaveTextContent('运行中'),
    )
  })

  it('uses getBackendStatus and diagnostic log info in desktop mode', async () => {
    desktopMock.isTauri = true
    getBackendStatus.mockResolvedValue({
      running: true,
      healthy: true,
      has_child: true,
      controlled_by_desktop: true,
      port: 8010,
      port_in_use: true,
      status: 'running',
      message: 'Desktop 本地后端通过 IPC 运行',
      recent_logs: ['[worker] ready'],
      last_error: null,
      last_health_error: null,
      last_exit_code: null,
      command: 'python -m app.ipc_worker',
      cwd: '/app/backend',
    })
    getDiagnosticLogInfo.mockResolvedValue({
      directory: '/tmp/logs',
      file_name: 'zhifan-desktop.log',
      max_file_bytes: 512 * 1024,
      max_rotated_files: 3,
      max_total_bytes: 2 * 1024 * 1024,
      files: [{ name: 'zhifan-desktop.log', bytes: 1024 }],
      total_bytes: 1024,
    })
    clearDiagnosticLogs.mockResolvedValue(1)

    render(<LocalServiceDiagnostics />)

    const card = screen.getByTestId('local-service-diagnostics')
    expect(await within(card).findByTestId('local-service-status-badge')).toHaveTextContent('运行中')
    expect(within(card).getByText('桌面端托管')).toBeInTheDocument()
    expect(within(card).getByText('桌面应用内置通道')).toBeInTheDocument()
    expect(within(card).getByText('[worker] ready')).toBeInTheDocument()

    fireEvent.click(within(card).getByRole('button', { name: '清除诊断日志' }))
    expect(await within(card).findByText('已清除 1 个日志文件')).toBeInTheDocument()
  })

  it('shows healthy on first mount under StrictMode with concurrent status reads', async () => {
    desktopMock.isTauri = true
    const pending: Array<(status: BackendStatus) => void> = []
    getBackendStatus.mockImplementation(
      () => new Promise<BackendStatus>((resolve) => {
        pending.push(resolve)
      }),
    )
    getDiagnosticLogInfo.mockResolvedValue({
      directory: '/tmp/logs',
      file_name: 'zhifan-desktop.log',
      max_file_bytes: 512 * 1024,
      max_rotated_files: 3,
      max_total_bytes: 2 * 1024 * 1024,
      files: [],
      total_bytes: 0,
    })

    const healthyStatus: BackendStatus = {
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
    }
    const staleFailure: BackendStatus = {
      ...healthyStatus,
      running: false,
      healthy: false,
      status: 'starting',
      message: '后端正在启动',
      last_health_error: 'backend IPC health check failed',
    }

    render(
      <StrictMode>
        <LocalServiceDiagnostics />
      </StrictMode>,
    )
    await waitFor(() => expect(getBackendStatus).toHaveBeenCalledTimes(2))

    pending[1](healthyStatus)
    const badge = screen.getByTestId('local-service-status-badge')
    await waitFor(() => expect(badge).toHaveTextContent('运行中'))
    expect(screen.getByText('正常')).toBeInTheDocument()

    // The discarded first mount's late answer must not overwrite the live read.
    pending[0](staleFailure)
    await waitFor(() => expect(badge).toHaveTextContent('运行中'))
    expect(screen.getByText('正常')).toBeInTheDocument()
    expect(screen.queryByText('backend IPC health check failed')).toBeNull()
  })
})
