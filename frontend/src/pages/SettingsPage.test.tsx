import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import { SettingsPage } from './SettingsPage'

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: vi.fn(),
}))
vi.mock('@/components/settings/DesktopSettingsCard', () => ({
  DesktopSettingsCard: () => <div data-testid="ai-settings">AI 配置</div>,
}))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)

const runningStatus: desktopApi.BackendStatus = {
  running: true,
  healthy: true,
  has_child: true,
  controlled_by_desktop: true,
  port: 8010,
  port_in_use: true,
  status: 'running',
  message: 'Desktop 本地后端通过 IPC 运行',
  recent_logs: ['[auto-start] backend ready'],
  last_error: null,
  last_health_error: null,
  last_exit_code: null,
  command: 'python -m uvicorn',
  cwd: '/app/backend',
}

beforeEach(() => {
  getBackendStatus.mockResolvedValue(runningStatus)
})

describe('SettingsPage', () => {
  it('keeps the AI settings card and the real app version', () => {
    render(<SettingsPage />)

    expect(screen.getByTestId('ai-settings')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'v-test 桌面版' })).toBeInTheDocument()
  })

  it('lists the implemented input formats and does not claim PDF-only parsing', () => {
    render(<SettingsPage />)

    expect(screen.getByText('单篇资料 PDF / DOCX / Markdown / PPTX 文本提取')).toBeInTheDocument()
    expect(screen.queryByText('单个文本型 PDF 上传与解析')).not.toBeInTheDocument()
    expect(screen.queryByText(/OCR/)).not.toBeInTheDocument()
  })

  it('shows the read-only local service diagnostics from getBackendStatus', async () => {
    render(<SettingsPage />)

    expect(screen.getByText('本地服务与诊断')).toBeInTheDocument()
    expect(screen.getByText('最近日志')).toBeInTheDocument()
    expect(await screen.findByText('状态：运行中')).toBeInTheDocument()
    expect(screen.getByText('[auto-start] backend ready')).toBeInTheDocument()
    expect(screen.getByText(/desktop-startup\.log/)).toBeInTheDocument()
    // Process lifecycle is owned by Rust; settings must not offer process controls.
    expect(screen.queryByRole('button', { name: /停止本地服务|重启本地服务/ })).not.toBeInTheDocument()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)
  })
})
