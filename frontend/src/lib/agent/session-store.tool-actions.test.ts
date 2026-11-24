/**
 * `awaiting_confirmation`：面板只是渲染者，接受/拒绝与失败文案归会话状态。
 *
 * 验的是「不替用户动作、不假装结果」：
 * - 提议从 run 事件流读出来，用户点之前不会被处理；
 * - 失败时提议**留着**（不能看起来已经处理过），并给出具体原因；
 * - 成功时提议消失，但不宣布「已经写入」——接受只等于授权已签发。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createAgentSessionStore } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { MessagePage, RunView } from '@/lib/clients/agent'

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
    getLearningContext: vi.fn(),
    confirmAction: vi.fn(),
    rejectAction: vi.fn(),
  }
})

const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)
const confirmAction = vi.mocked(agent.confirmAction)
const rejectAction = vi.mocked(agent.rejectAction)

const page: MessagePage = {
  conversationId: 'conv_1',
  messages: [],
  nextCursor: 0,
  hasMore: false,
}

function runView(overrides: Partial<RunView> = {}): RunView {
  return {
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
    ...overrides,
  }
}

function proposalEvents(actionId = 'act_1', tool = 'note.patch') {
  return {
    runId: 'run_1',
    events: [
      {
        runId: 'run_1',
        seq: 1,
        type: 'tool_proposed' as const,
        timestamp: '2026-11-24T00:00:00Z',
        payload: { actionId, tool, arguments: { noteId: 'note_1' } },
      },
    ],
    nextCursor: 1,
    hasMore: false,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listMessages.mockResolvedValue(page)
  listConversationArtifacts.mockResolvedValue([])
  createRun.mockResolvedValue(runView())
  getRun.mockResolvedValue(runView())
  getRunEvents.mockResolvedValue(proposalEvents())
  confirmAction.mockResolvedValue({
    actionId: 'act_1',
    authorizationRef: 'grant_ref',
    expiresAt: '2026-11-24T00:05:00Z',
    actionCategory: 'note.patch',
    scope: {},
  })
  rejectAction.mockResolvedValue({ actionId: 'act_1', status: 'rejected' })
})

async function startAwaitingRun() {
  const store = createAgentSessionStore()
  expect(await store.send('帮我把结论补进笔记')).toBe(true)
  await vi.waitFor(() => {
    expect(store.getSnapshot().pendingActions).toHaveLength(1)
  })
  return store
}

describe('等待确认的工具提议', () => {
  it('从 run 事件读出提议，但在用户点之前不发任何确认请求', async () => {
    const store = await startAwaitingRun()

    expect(store.getSnapshot().run?.state).toBe('awaiting_confirmation')
    expect(store.getSnapshot().pendingActions).toEqual([
      { actionId: 'act_1', tool: 'note.patch', summary: '{"noteId":"note_1"}' },
    ])
    expect(confirmAction).not.toHaveBeenCalled()
    expect(rejectAction).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })

  it('接受后提议消失，但只说「授权已签发」，不宣布写入完成', async () => {
    const store = await startAwaitingRun()

    expect(await store.confirmToolAction('act_1')).toBe(true)

    expect(confirmAction).toHaveBeenCalledWith('act_1')
    expect(store.getSnapshot().pendingActions).toEqual([])
    const feedback = store.getSnapshot().actionFeedback
    expect(feedback?.status).toBe('applied')
    expect(feedback?.message).toContain('授权已签发')
    expect(feedback?.message).not.toMatch(/已写入|已保存|已完成/)
    store.detach('panel-closed')
  })

  it('拒绝后提议消失，并说明这次不会执行任何写入', async () => {
    const store = await startAwaitingRun()

    expect(await store.rejectToolAction('act_1')).toBe(true)

    expect(rejectAction).toHaveBeenCalledWith('act_1', 'user')
    expect(store.getSnapshot().pendingActions).toEqual([])
    expect(store.getSnapshot().actionFeedback?.message).toContain('不会执行任何写入')
    store.detach('panel-closed')
  })

  it('失败时提议留着，并说清是授权过期/已消费/scope 不匹配', async () => {
    const store = await startAwaitingRun()

    confirmAction.mockRejectedValueOnce(
      new AgentApiError('authorization expired', 'AUTHORIZATION_REQUIRED', 403, 'expired'),
    )
    expect(await store.confirmToolAction('act_1')).toBe(false)
    expect(store.getSnapshot().actionFeedback).toMatchObject({ actionId: 'act_1', status: 'failed' })
    expect(store.getSnapshot().actionFeedback?.message).toContain('过期')
    // 没处理成功就不能看起来处理过。
    expect(store.getSnapshot().pendingActions).toHaveLength(1)

    rejectAction.mockRejectedValueOnce(
      new AgentApiError('already used', 'AUTHORIZATION_REQUIRED', 403, 'consumed'),
    )
    expect(await store.rejectToolAction('act_1')).toBe(false)
    expect(store.getSnapshot().actionFeedback?.message).toContain('只能用一次')

    confirmAction.mockRejectedValueOnce(
      new AgentApiError('does not match this target', 'AUTHORIZATION_REQUIRED', 403, 'scope_mismatch'),
    )
    expect(await store.confirmToolAction('act_1')).toBe(false)
    expect(store.getSnapshot().actionFeedback?.message).toContain('不匹配')
    store.detach('panel-closed')
  })

  it('处理过的提议不会被下一次轮询重新摆出来', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    // 再 poll 一次（事件流仍然是同一批事实）。
    getRunEvents.mockResolvedValue(proposalEvents())
    await vi.waitFor(() => expect(store.getSnapshot().pendingActions).toEqual([]))
    store.detach('panel-closed')
  })

  it('没有动作标识时不可确认：不猜一个 id 去发请求', async () => {
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'tool_proposed',
          timestamp: '2026-11-24T00:00:00Z',
          payload: { callId: 'call_1', tool: 'note.create' },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()
    expect(await store.send('建一篇笔记')).toBe(true)
    await vi.waitFor(() => expect(store.getSnapshot().pendingActions).toHaveLength(1))

    expect(store.getSnapshot().pendingActions[0]!.actionId).toBe('')
    expect(await store.confirmToolAction('')).toBe(false)
    expect(confirmAction).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })

  it('新对话清空提议与处理结果（它们属于上一条 run）', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    store.newConversation()

    expect(store.getSnapshot().pendingActions).toEqual([])
    expect(store.getSnapshot().actionFeedback).toBeNull()
    store.detach('panel-closed')
  })
})
