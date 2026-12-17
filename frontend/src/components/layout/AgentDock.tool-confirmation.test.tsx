/**
 * 动作面板：状态从服务端事实来，语言是学习语言。
 *
 * - 「等你确认」才给按钮，且只对带服务端 `actionId` 的那一条给；
 * - 确认之后是「已确认，等待改动结果」，不是「改好了」；
 * - 「改动已完成 / 没有完成」只来自 `tool_result`；
 * - 网络丢失只说「不确定是否送达」，不假装拒绝/成功。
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
import type { AgentCapability, AgentEvent, RunView } from '@/lib/clients/agent'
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

function eventPage(specs: { type: AgentEvent['type']; payload: Record<string, unknown> }[]) {
  return {
    runId: 'run_1',
    events: specs.map((spec, index) => ({
      runId: 'run_1',
      seq: index + 1,
      type: spec.type,
      timestamp: '2026-11-24T00:00:00Z',
      payload: spec.payload,
    })),
    nextCursor: specs.length,
    hasMore: false,
  }
}

// 服务端派遣事实：同一事务写 `{actionId, tool, target}`。
const PROPOSAL = {
  type: 'tool_proposed' as const,
  payload: {
    actionId: 'act_1',
    tool: 'note.patch',
    target: { resourceId: 'note_1', expectedRevision: 3 },
  },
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
  await screen.findByTestId('agent-tool-action', undefined, { timeout: 4000 })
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
  getRunEvents.mockResolvedValue(eventPage([PROPOSAL]))
  confirmAction.mockResolvedValue({
    actionId: 'act_1',
    authorizationRef: 'grant_ref',
    expiresAt: '2026-11-24T00:05:00Z',
    actionCategory: 'note.patch',
    scope: {},
  })
  rejectAction.mockResolvedValue({ actionId: 'act_1', status: 'rejected' })
})

describe('等你确认', () => {
  it('给出要改什么、等你确认，并用学习语言而不是内部动作名', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    const panel = screen.getByTestId('agent-tool-actions')
    expect(panel).toHaveAttribute('data-state', 'awaiting_confirmation')
    expect(panel).toHaveTextContent('需要你确认')
    fireEvent.click(screen.getByLabelText('教练菜单'))
    expect(screen.getByRole('button', { name: '清空本轮对话' })).toBeDisabled()

    const item = within(panel).getByTestId('agent-tool-action')
    expect(item).toHaveAttribute('data-status', 'proposed')
    expect(item).toHaveAttribute('data-action-id', 'act_1')
    // 没有任何 callId 参与命令：可见文案里也不出现。
    expect(item).toHaveTextContent('更新你的笔记')
    expect(within(item).getByTestId('agent-action-target')).toHaveTextContent('note_1')
    expect(within(item).getByTestId('agent-action-target')).toHaveTextContent('基于版本 3')
    expect(item).toHaveTextContent('等你确认')
    expect(within(item).getByTestId('agent-action-confirm')).toHaveTextContent('接受')
    expect(within(item).getByTestId('agent-action-reject')).toHaveTextContent('拒绝')
  })

  it('highlights the awaiting state and keeps decision buttons sized with icons', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    const panel = screen.getByTestId('agent-tool-actions')
    expect(panel.className).toContain('border-[var(--warning-border)]')
    expect(panel.className).toContain('bg-[var(--warning-bg)]')
    const heading = within(panel).getByText('教练想改动你的学习内容，需要你确认').closest('p')!
    const warningIcon = heading.querySelector('svg')
    expect(warningIcon).not.toBeNull()
    expect(warningIcon!.closest('span')?.className).toContain('text-[var(--warning-text)]')

    const stateBadge = within(panel).getByTestId('agent-action-state')
    expect(stateBadge.className).toContain('rounded-control')
    expect(stateBadge.className).toContain('border-[var(--border)]')

    const confirm = within(panel).getByTestId('agent-action-confirm')
    const reject = within(panel).getByTestId('agent-action-reject')
    for (const button of [confirm, reject]) {
      expect(button.className).toContain('h-8')
      expect(button.className).not.toContain('h-7')
      expect(button.querySelector('svg')).not.toBeNull()
    }
  })

  it('没有服务端 actionId 时不给按钮，也不发请求', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        {
          type: 'tool_proposed',
          payload: { callId: 'call_1', tool: 'note.create', arguments: { title: '课堂笔记' } },
        },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    expect(screen.getByTestId('agent-action-missing-id')).toHaveTextContent('不在这里处理')
    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
    expect(screen.queryByTestId('agent-action-reject')).toBeNull()
    expect(confirmAction).not.toHaveBeenCalled()
  })
})

describe('确认之后', () => {
  it('接受时带上当前运行与对话，先显示「已确认，等待改动结果」', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-confirm'))

    await waitFor(
      () =>
        expect(confirmAction).toHaveBeenCalledWith('act_1', {
          scope: { runId: 'run_1', conversationId: 'conv_1' },
        }),
      { timeout: 4000 },
    )
    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'confirmed'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('已确认，等待改动结果')
    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
    const feedback = screen.getByTestId('agent-action-feedback')
    expect(feedback).toHaveAttribute('data-status', 'sent')
    expect(feedback).toHaveTextContent('已确认')
    expect(feedback).toHaveTextContent('等待改动结果')
    // 不保证「接下来一定会执行」，也不冒充完成。
    expect(feedback.textContent).not.toContain('服务端执行')
    expect(feedback.textContent).not.toMatch(/已完成|已保存/)
  })

  it('真实后端顺序 proposed → confirmed → applied：卡片从「已确认」推进到「改动已完成」', async () => {
    // 服务端先写决定事实，再写执行事实（同一个动作两条 tool_result）。
    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()
    // 提议已在服务端确认：这里不该还能点确认。
    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('已确认，等待改动结果')

    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
        {
          type: 'tool_result',
          payload: {
            actionId: 'act_1',
            tool: 'note.patch',
            status: 'applied',
            resourceIds: ['note_1'],
            revisions: { note_1: 4 },
          },
        },
      ]),
    )

    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'applied'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('改动已完成')
    expect(screen.getByTestId('agent-action-result')).toHaveTextContent('note_1 · 版本 4')
  })

  it('服务端回报 applied 后才显示「改动已完成」与结果', async () => {
    renderDock()
    await openPanelWithAwaitingRun()
    fireEvent.click(screen.getByTestId('agent-action-confirm'))
    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'confirmed'),
    )

    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        {
          type: 'tool_result',
          // 候选后端的真实形状（主控隔离 HTTP 已验证）。
          payload: {
            actionId: 'act_1',
            tool: 'note.patch',
            status: 'applied',
            resourceIds: ['note_1'],
            revisions: { note_1: 4 },
          },
        },
      ]),
    )

    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'applied'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('改动已完成')
    expect(screen.getByTestId('agent-action-result')).toHaveTextContent('note_1 · 版本 4')
  })

  it('already_applied 说「之前已经改过」，不冒充这次写入', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', ok: true, status: 'already_applied' } },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute(
        'data-status',
        'already_applied',
      ),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('之前已经改过')
  })

  it('执行失败显示原因', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', ok: false, error: 'REVISION_CONFLICT' } },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'failed'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('改动没有完成')
    expect(screen.getByTestId('agent-action-detail')).toHaveTextContent('REVISION_CONFLICT')
  })
})

describe('拒绝与失败', () => {
  it('拒绝生效后显示不会改动内容', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-reject'))

    await waitFor(
      () =>
        expect(rejectAction).toHaveBeenCalledWith('act_1', {
          reason: 'user',
          scope: { runId: 'run_1', conversationId: 'conv_1' },
        }),
      { timeout: 4000 },
    )
    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'rejected'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('不会改动内容')
  })

  it('授权过期这类明确失败按码说明，不标成不确定', async () => {
    confirmAction.mockRejectedValue(
      new AgentApiError('authorization expired', 'AUTHORIZATION_REQUIRED', 403, 'expired'),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-confirm'))

    const feedback = await screen.findByTestId('agent-action-feedback', undefined, {
      timeout: 4000,
    })
    expect(feedback).toHaveAttribute('data-status', 'failed')
    expect(feedback).toHaveAttribute('role', 'alert')
    expect(feedback).toHaveTextContent('过期')
    expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'proposed')
    expect(screen.queryByTestId('agent-action-uncertain')).toBeNull()
  })

  it('网络丢失只说「不确定是否送达」，按钮仍在（不擅自重发）', async () => {
    confirmAction.mockRejectedValue(new Error('请求超时 (8000ms)'))
    renderDock()
    await openPanelWithAwaitingRun()

    fireEvent.click(screen.getByTestId('agent-action-confirm'))

    const feedback = await screen.findByTestId('agent-action-feedback', undefined, {
      timeout: 4000,
    })
    expect(feedback).toHaveTextContent('不确定')
    expect(confirmAction).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('agent-action-uncertain')).toHaveTextContent('不确定')
    expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'proposed')
    // 还可以自己再决定一次；UI 不会背着他重发。
    expect(screen.getByTestId('agent-action-confirm')).not.toBeDisabled()
  })
})

describe('不是本次对话的动作', () => {
  it('运行已经往下走时，残留提议不再给按钮（不给一条必然失败的路）', async () => {
    renderDock()
    await openPanelWithAwaitingRun()

    // 没有确认、没有结果，但运行已经结束（例如服务端中断）。
    getRun.mockResolvedValue({ ...AWAITING, state: 'cancelled' })
    await waitFor(
      () =>
        expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'cancelled'),
      { timeout: 4000 },
    )

    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
    expect(screen.queryByTestId('agent-action-reject')).toBeNull()
    expect(screen.getByTestId('agent-action-orphan')).toHaveTextContent('不会再执行')
    expect(screen.getByTestId('agent-action-orphan')).toHaveTextContent('草稿')
    expect(screen.getByTestId('agent-action-orphan')).toHaveTextContent('没有写入任何内容')
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('草稿')
  })

  it('已确认但没有执行回执的终态运行：说明没有执行结果且不会自动重试', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
      ]),
    )
    getRun.mockResolvedValue({ ...AWAITING, state: 'interrupted', errorCode: 'RUN_INTERRUPTED' })
    renderDock()
    await openPanelWithAwaitingRun()
    await waitFor(
      () =>
        expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'interrupted'),
      { timeout: 4000 },
    )

    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('没有拿到执行结果')
    expect(screen.getByTestId('agent-action-state')).not.toHaveTextContent('等待改动结果')
    expect(screen.getByTestId('agent-action-interrupted')).toHaveTextContent('不会自动重试')
    expect(screen.queryByTestId('agent-action-confirm')).toBeNull()
  })

  it('已提交的 applied 在终态运行上仍显示改动已完成，不显示中断说明', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        PROPOSAL,
        {
          type: 'tool_result',
          payload: {
            actionId: 'act_1',
            tool: 'note.patch',
            status: 'applied',
            resourceIds: ['note_1'],
            revisions: { note_1: 4 },
          },
        },
      ]),
    )
    getRun.mockResolvedValue({ ...AWAITING, state: 'completed' })
    renderDock()
    await openPanelWithAwaitingRun()
    await waitFor(
      () =>
        expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'completed'),
      { timeout: 4000 },
    )

    expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'applied')
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('改动已完成')
    expect(screen.queryByTestId('agent-action-interrupted')).toBeNull()
  })

  // PR #860 W2：applied 落在「第一轮事件读完」与「getRun 看到终态」之间时，
  // 终态补拉事件把它读出来；事件没读全前不把否定结论写成事实。
  it('终态补拉事件：落在窗口里的 applied 仍显示改动已完成', async () => {
    const confirmedPage = eventPage([
      PROPOSAL,
      { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
    ])
    const appliedPage = eventPage([
      PROPOSAL,
      { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
      {
        type: 'tool_result',
        payload: {
          actionId: 'act_1',
          tool: 'note.patch',
          status: 'applied',
          resourceIds: ['note_1'],
          revisions: { note_1: 4 },
        },
      },
    ])
    getRunEvents.mockImplementation(async (_runId: string, after: number) =>
      after === 0 ? confirmedPage : appliedPage,
    )
    getRun.mockResolvedValue({ ...AWAITING, state: 'completed' })
    renderDock()
    await openPanelWithAwaitingRun()
    await waitFor(
      () =>
        expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'completed'),
      { timeout: 4000 },
    )

    expect(getRunEvents.mock.calls.map((call) => call[1])).toEqual([0, 2])
    await waitFor(() =>
      expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'applied'),
    )
    expect(screen.getByTestId('agent-action-state')).toHaveTextContent('改动已完成')
    expect(screen.queryByTestId('agent-action-interrupted')).toBeNull()
    expect(screen.queryByText(/确认没有带来执行结果/)).toBeNull()
  })

  it('终态但事件流有缺口：不把未证明的否定结论写成事实', async () => {
    const confirmedPage = eventPage([
      PROPOSAL,
      { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
    ])
    const gapPage = {
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 5,
          type: 'tool_result' as const,
          timestamp: '2026-11-24T00:00:00Z',
          payload: { actionId: 'act_1', tool: 'note.patch', status: 'applied' },
        },
      ],
      nextCursor: 5,
      hasMore: false,
    }
    getRunEvents.mockImplementation(async (_runId: string, after: number) =>
      after === 0 ? confirmedPage : gapPage,
    )
    getRun.mockResolvedValue({ ...AWAITING, state: 'interrupted', errorCode: 'RUN_INTERRUPTED' })
    renderDock()
    await openPanelWithAwaitingRun()
    await waitFor(
      () =>
        expect(screen.getByTestId('agent-run-state')).toHaveAttribute('data-state', 'interrupted'),
      { timeout: 4000 },
    )

    expect(screen.getByTestId('agent-action-state')).not.toHaveTextContent('没有拿到执行结果')
    expect(screen.getByTestId('agent-action-incomplete')).toHaveTextContent('暂时不能判断')
    expect(screen.queryByTestId('agent-action-interrupted')).toBeNull()
  })

  it('运行没有待确认动作时不显示动作面板', async () => {
    getRunEvents.mockResolvedValue(eventPage([]))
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
    expect(screen.queryByTestId('agent-tool-actions')).toBeNull()
  })
})

describe('笔记提议的变更预览（锁定接口）', () => {
  const BODY = [
    '## /26 的可用主机数',
    '',
    '一个 /26 有 64 个地址，扣掉网络地址与广播地址后剩 62 个可用主机地址。',
    '',
    '证据边界：只讨论 IPv4 单播子网。',
    '补充：' + '把地址数与可用主机数分开说。'.repeat(8),
  ].join('\n')

  function noteCreateEvent(body = BODY, title = '子网划分复盘') {
    return eventPage([
      {
        type: 'tool_proposed',
        payload: {
          actionId: 'act_note_create',
          tool: 'note.create',
          arguments: { title, body },
        },
      },
    ])
  }

  it('note.create：确认前看到准确标题与完整正文（不是 160 字 JSON）', async () => {
    getRunEvents.mockResolvedValue(noteCreateEvent())
    renderDock()
    await openPanelWithAwaitingRun()

    const item = screen.getByTestId('agent-tool-action')
    expect(item).toHaveAttribute('data-action-id', 'act_note_create')
    expect(screen.getByTestId('agent-tool-action')).toHaveAttribute('data-status', 'proposed')

    const preview = screen.getByTestId('agent-action-preview')
    expect(preview).toHaveAttribute('data-preview-kind', 'note-create')
    expect(screen.getByTestId('agent-action-preview-title')).toHaveTextContent('子网划分复盘')

    const body = screen.getByTestId('agent-action-preview-body')
    // 全文（含换行与尾部）都在 DOM 里，可以逐字核对。
    expect(body.textContent).toBe(BODY)
    expect(body.textContent).toContain('证据边界：只讨论 IPv4 单播子网。')
    expect(body.textContent!.length).toBeGreaterThan(160)
    // 不再把参数当一行 JSON 摘要塞进来。
    expect(item.textContent).not.toContain('{"title"')

    expect(screen.getByTestId('agent-action-confirm')).toHaveTextContent('接受')
    expect(screen.getByTestId('agent-action-reject')).toHaveTextContent('拒绝')
  })

  it('note.patch：只列要改的字段与新值，并说明基于版本', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        {
          type: 'tool_proposed',
          payload: {
            actionId: 'act_note_patch',
            tool: 'note.patch',
            arguments: {
              noteId: 'note_1',
              expectedRevision: 4,
              patch: { body: '新的正文：/26 有 62 个可用主机地址。' },
            },
            target: { resourceId: 'note_1', expectedRevision: 4 },
          },
        },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    const preview = screen.getByTestId('agent-action-preview')
    expect(preview).toHaveAttribute('data-preview-kind', 'note-patch')
    expect(preview).toHaveTextContent('note_1')
    expect(preview).toHaveTextContent('基于版本 4')
    const field = within(preview).getByTestId('agent-action-preview-field-body')
    expect(field).toHaveTextContent('新的正文')
    expect(field).toHaveTextContent('新的正文：/26 有 62 个可用主机地址。')
    // 目标/版本只在预览里出现一次（不重复两遍）。
    expect(screen.queryByTestId('agent-action-target')).toBeNull()
  })

  it('note.patch 改标题时显示「新的标题」而不是正文', async () => {
    getRunEvents.mockResolvedValue(
      eventPage([
        {
          type: 'tool_proposed',
          payload: {
            actionId: 'act_note_title',
            tool: 'note.patch',
            arguments: {
              noteId: 'note_1',
              expectedRevision: 2,
              patch: { title: '' },
            },
            target: { resourceId: 'note_1', expectedRevision: 2 },
          },
        },
      ]),
    )
    renderDock()
    await openPanelWithAwaitingRun()

    const title = screen.getByTestId('agent-action-preview-field-title')
    expect(title).toHaveTextContent('新的标题')
    expect(title).toHaveTextContent('（清空）')
    expect(screen.queryByTestId('agent-action-preview-field-body')).toBeNull()
  })
})
