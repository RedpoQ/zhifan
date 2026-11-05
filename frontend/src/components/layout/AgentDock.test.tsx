import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import * as agent from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'

vi.mock('@/lib/desktop-config-api', () => ({ getConfigStatus: vi.fn() }))
vi.mock('@/lib/clients/agent', () => ({
  createRun: vi.fn(),
  getRun: vi.fn(),
  getRunEvents: vi.fn(),
  cancelRun: vi.fn(),
}))

const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const createRun = vi.mocked(agent.createRun)
const cancelRun = vi.mocked(agent.cancelRun)

function renderDock() {
  return render(<MemoryRouter><AgentDock /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  getConfigStatus.mockResolvedValue({
    configured: false,
    provider: null,
    has_api_key: false,
    base_url: null,
    model: null,
    llm_enabled: false,
    state: 'unconfigured',
    last_test_message: null,
  })
})

describe('AgentDock', () => {
  it('stays closed by default and does not read configuration while closed', () => {
    renderDock()
    expect(screen.getByRole('button', { name: '打开 Agent' })).toHaveAttribute('aria-expanded', 'false')
    // 面板容器始终存在（aria-controls 目标），但关闭时 display:none 且不挂载内容。
    const panel = screen.getByRole('complementary', { name: 'Agent', hidden: true })
    expect(panel).toHaveClass('hidden')
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(getConfigStatus).not.toHaveBeenCalled()
  })

  it('shows an explicit empty state without any model request when no model is configured', async () => {
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    expect(await screen.findByTestId('agent-unconfigured')).toBeInTheDocument()
    expect(screen.getByText('尚未配置模型')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '去设置配置模型' })).toHaveAttribute('href', '/settings')
    expect(getConfigStatus).toHaveBeenCalledTimes(1)
    expect(createRun).not.toHaveBeenCalled()
    expect(agent.getRun).not.toHaveBeenCalled()
    expect(agent.getRunEvents).not.toHaveBeenCalled()
  })

  it('separates an unreadable configuration from an unconfigured model', async () => {
    getConfigStatus.mockRejectedValueOnce(new Error('本地服务不可用'))
    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('本地服务不可用')
    expect(screen.getByText('无法读取模型配置')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-unconfigured')).not.toBeInTheDocument()
    expect(createRun).not.toHaveBeenCalled()
  })

  it('reuses the agent client only after the user sends a message', async () => {
    getConfigStatus.mockResolvedValueOnce({
      configured: true,
      provider: 'deepseek',
      has_api_key: true,
      base_url: 'https://api.deepseek.com',
      model: 'deepseek-chat',
      llm_enabled: true,
      state: 'configured',
      last_test_message: null,
    })
    createRun.mockResolvedValue({
      runId: 'run_1',
      conversationId: 'conv_1',
      state: 'running',
      runtimeKind: 'fake',
      finishReason: null,
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 0,
      createdAt: '2026-11-05T00:00:00Z',
      updatedAt: '2026-11-05T00:00:00Z',
    })
    vi.mocked(agent.getRun).mockResolvedValue({
      runId: 'run_1',
      conversationId: 'conv_1',
      state: 'running',
      runtimeKind: 'fake',
      finishReason: null,
      errorCode: null,
      errorMessage: null,
      httpStatus: null,
      providerCode: null,
      lastSeq: 0,
      createdAt: '2026-11-05T00:00:00Z',
      updatedAt: '2026-11-05T00:00:00Z',
    })
    vi.mocked(agent.getRunEvents).mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })

    renderDock()
    fireEvent.click(screen.getByRole('button', { name: '打开 Agent' }))
    const input = await screen.findByLabelText('给 Agent 的消息')
    expect(createRun).not.toHaveBeenCalled()

    fireEvent.change(input, { target: { value: '解释一下这段内容' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() => expect(createRun).toHaveBeenCalledWith({ input: '解释一下这段内容' }))
    expect(await screen.findByTestId('agent-run-state')).toHaveTextContent('运行状态：running')

    fireEvent.click(screen.getByRole('button', { name: '停止' }))
    await waitFor(() => expect(cancelRun).toHaveBeenCalledWith('run_1'))
  })
})
