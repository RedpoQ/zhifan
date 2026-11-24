/**
 * `awaiting_confirmation` 的 UI 入口：接受 / 拒绝 / 失败反馈。
 *
 * 这一层验的是「用户能看到并真的能操作」：面板出现在运行状态为
 * `awaiting_confirmation` 时，按钮发出的是那一个动作的请求，失败时留下可读原因
 * 且提议不会被假装处理掉。
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { TopNav } from '@/components/layout/TopNav'
import { agentSession } from '@/lib/agent/session-store'
import { resetTeachingModePreferences } from '@/lib/agent/teaching-mode-preference'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { AgentCapability, RunView } from '@/lib/clients/agent'
import * as desktopConfig from '@/lib/desktop-config-api'
import { resetChromeLayout } from '@/lib/chrome/layout-preferences'

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    createRun: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    cancelRun: vi.fn(),
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn(),
    getAgentCapability: vi.fn(),
    getLearningContext: vi.fn(),
    confirmAction: vi.fn(),
    rejectAction: vi.fn(),
  }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)
const getAgentCapability = vi.mocked(agent.getAgentCapability)
const getConfigStatus = vi.mocked(desktopConfig.getConfigStatus)
const confirmAction = vi.mocked(agent.confirmAction)
const rejectAction = vi.mocked(agent.rejectAction)

const AWAITING: RunView = {
  runId: 'run_1',
  conversationId: 'conv_1',
  state: 'awaiting_confirmation',
  runtimeKind: 'dsh',
  finishReason: null,
  errorCode: null,
  errorMessage: null,
  httpStatus: null,
  providerCode: null,
  lastSeq: 1,
  createdAt: '2026-11-24T00:00:00Z',
  updatedAt: '2026-11-24T00:00:01Z',
}

function capability(): AgentCapability {
  return { runtime_ready: true, profile_ready: true, credential_configured: true, reason: null }
}

function proposalEvent(payload: Record<string, unknown>) {
  return {
    runId: 'run_1',
    events: [
      {
        runId: 'run_1',
        seq: 1,
        type: 'tool_proposed' as const,
        timestamp: '2026-11-24T00:00:00Z',
        payload,
      },
    ],
    nextCursor: 1,
    hasMore: false,
  }
}

function renderDock() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <TopNav actions={<AgentToggle />} />
      <AgentDock />
    </MemoryRouter>,
  )
}

async function openPanelWithAwaitingRun(): Promise<void> {
  fireEvent.click(document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')!)
  await screen.findByRole('textbox')
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '把结论补进笔记' } })
  fireEvent.click(screen.getByRole('button', { name: '发送' }))
  await screen.findByTestId('agent-awaiting-confirmation', undefined, { timeout: 3000 })
}

beforeEach(() => {
  vi.clearAllMocks()
  resetChromeLayout()
  resetTeachingModePreferences()
  agentSession.reset()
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
  listMessages.mockResolvedValue({
    conversationId: 'conv_1',
    messages: [],
    nextCursor: 0,
    hasMore: false,
  })
  listConversationArtifacts.mockResolvedValue([])
  createRun.mockResolvedValue(AWAITING)
  getRun.mockResolvedValue(AWAITING)
  getRunEvents.mockResolvedValue(
    proposalEvent({ actionId: 'act_1', tool: 'note.patch', arguments: { noteId: 'note_1' } }),
  )
  confirmAction.mockResolvedValue({
    actionId: 'act_1',
    authorizationRef: 'grant_ref',
    expiresAt: '2026-11-24T00:05:00Z',
    actionCategory: 'note.patch',
    scope: {},
  })
  rejectAction.mockResolvedValue({ actionId: 'act_1', status: 'rejected' })
})

describe('等待确认的工具提议', () => {
  it('运行停下来时给出提议、接受与拒绝两个入口', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    const panel = screen.getByTestId('agent-awaiting-confirmation')
    expect(panel).toHaveTextContent('需要你确认')
    const item = within(panel).getByTestId('agent-pending-action')
    // 工具名翻成了人话，原始工具名只做诊断标注。
    expect(item).toHaveTextContent('修改笔记')
    expect(item).toHaveTextContent('note.patch')
    expect(item).toHaveTextContent('note_1')
    expect(within(item).getByTestId('agent-action-confirm')).toHaveTextContent('接受')
    expect(within(item).getByTestId('agent-action-reject')).toHaveTextContent('拒绝')
  })

  it('接受后只说授权已签发，提议从面板消失', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-confirm'))

    await waitFor(() => expect(confirmAction).toHaveBeenCalledWith('act_1'), { timeout: 3000 })
    await waitFor(() =>
      expect(screen.queryByTestId('agent-pending-action')).not.toBeInTheDocument(),
    )
    const feedback = screen.getByTestId('agent-action-feedback')
    expect(feedback).toHaveAttribute('data-status', 'applied')
    expect(feedback).toHaveTextContent('授权已签发')
  })

  it('拒绝时发的是拒绝请求，并说明不会执行任何写入', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-reject'))

    await waitFor(() => expect(rejectAction).toHaveBeenCalledWith('act_1', 'user'), {
      timeout: 3000,
    })
    await waitFor(() =>
      expect(screen.getByTestId('agent-action-feedback')).toHaveTextContent('不会执行任何写入'),
    )
  })

  it('失败时把原因说清楚，且不假装已经处理过', async () => {
    confirmAction.mockRejectedValue(
      new AgentApiError('does not match this target', 'AUTHORIZATION_REQUIRED', 403, 'scope_mismatch'),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-confirm'))

    const feedback = await screen.findByTestId('agent-action-feedback', undefined, {
      timeout: 3000,
    })
    expect(feedback).toHaveAttribute('data-status', 'failed')
    expect(feedback).toHaveAttribute('role', 'alert')
    expect(feedback).toHaveTextContent('不匹配')
    // 提议仍在：用户还能再处理一次（或拒绝）。
    expect(screen.getByTestId('agent-pending-action')).toBeInTheDocument()
    expect(screen.getByTestId('agent-action-confirm')).not.toBeDisabled()
  })

  it('没有动作标识时不给可点的按钮，也不发请求', async () => {
    getRunEvents.mockResolvedValue(
      proposalEvent({ callId: 'call_1', tool: 'note.create', arguments: { title: '课堂笔记' } }),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    expect(screen.getByTestId('agent-action-missing-id')).toHaveTextContent('无法在这里确认')
    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
    expect(screen.queryByTestId('agent-action-reject')).toBeNull()
    expect(confirmAction).not.toHaveBeenCalled()
  })

  it('不是等待确认时不显示这个面板', async () => {
    getRun.mockResolvedValue({ ...AWAITING, state: 'running' })
    createRun.mockResolvedValue({ ...AWAITING, state: 'running' })
    renderDock()
    fireEvent.click(document.querySelector<HTMLButtonElement>('button[aria-controls="agent-dock"]')!)
    await screen.findByRole('textbox')
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '继续' } })
    fireEvent.click(screen.getByRole('button', { name: '发送' }))

    await waitFor(() =>
      expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'running'),
    )
    expect(screen.queryByTestId('agent-awaiting-confirmation')).toBeNull()
  })
})
