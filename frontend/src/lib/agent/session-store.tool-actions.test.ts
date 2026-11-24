/**
 * `awaiting_confirmation`：状态只来自服务端事实。
 *
 * 三条被这一组用例钉住的边界：
 * 1. confirm 的 HTTP 200 = 「已确认，待执行结果」，**不是**「改好了」；
 * 2. 执行成功只由 run 事件里的 `tool_result`（applied / already_applied / ok 观测）证明；
 * 3. 拒绝要 `status: rejected`；网络丢失只说「不确定是否送达」，不重复发送；
 * 4. 不隐藏事实：处理过的动作仍留在列表里，只是状态变了。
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

type EventSpec = { type: 'tool_proposed' | 'tool_result'; payload: Record<string, unknown> }

function eventsPage(specs: EventSpec[]) {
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

// 服务端派遣事实：`{actionId, tool, target}`（同一事务写事件）。
const PROPOSAL: EventSpec[] = [
  {
    type: 'tool_proposed',
    payload: {
      actionId: 'act_1',
      tool: 'note.patch',
      target: { resourceId: 'note_1', expectedRevision: 3 },
    },
  },
]

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listMessages.mockResolvedValue(page)
  listConversationArtifacts.mockResolvedValue([])
  createRun.mockResolvedValue(runView())
  getRun.mockResolvedValue(runView())
  getRunEvents.mockResolvedValue(eventsPage(PROPOSAL))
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
    expect(store.getSnapshot().toolActions).toHaveLength(1)
  })
  return store
}

describe('提议来自事件，处理前不动手', () => {
  it('读出提议与服务端 actionId，用户点之前不发任何确认请求', async () => {
    const store = await startAwaitingRun()

    expect(store.getSnapshot().run?.state).toBe('awaiting_confirmation')
    expect(store.getSnapshot().toolActions[0]).toMatchObject({
      actionId: 'act_1',
      tool: 'note.patch',
      status: 'proposed',
      factSource: 'run-event',
      target: { resourceId: 'note_1', expectedRevision: 3 },
    })
    expect(confirmAction).not.toHaveBeenCalled()
    expect(rejectAction).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })

  it('只有 callId 的旧后端提议：照常显示，但不可确认', async () => {
    getRunEvents.mockResolvedValue(
      eventsPage([{ type: 'tool_proposed', payload: { callId: 'call_1', tool: 'note.create' } }]),
    )
    const store = createAgentSessionStore()
    expect(await store.send('建一篇笔记')).toBe(true)
    await vi.waitFor(() => expect(store.getSnapshot().toolActions).toHaveLength(1))

    const action = store.getSnapshot().toolActions[0]!
    expect(action.actionId).toBe('')
    expect(action.callId).toBe('call_1')
    expect(await store.confirmToolAction('')).toBe(false)
    expect(confirmAction).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })
})

describe('确认：200 只是「已确认，待执行」', () => {
  it('confirm 携带当前 run 与对话的作用域', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    expect(confirmAction).toHaveBeenCalledWith('act_1', {
      scope: { runId: 'run_1', conversationId: 'conv_1' },
    })
    store.detach('panel-closed')
  })

  it('确认后动作仍在列表里，状态是「已确认，等待改动结果」而不是完成', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    const action = store.getSnapshot().toolActions[0]!
    expect(action.status).toBe('confirmed')
    expect(action.factSource).toBe('confirm-response')
    const feedback = store.getSnapshot().actionFeedback
    expect(feedback?.status).toBe('sent')
    expect(feedback?.message).toContain('已确认')
    expect(feedback?.message).toContain('等待改动结果')
    // 不向用户保证「接下来一定会执行」：确认只是授权已签发。
    expect(feedback?.message).not.toContain('服务端执行')
    expect(feedback?.message).not.toMatch(/已完成|已保存|改好了/)
    store.detach('panel-closed')
  })

  it('执行成功来自 tool_result 的 applied，并带上结果摘要', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    // 下一次轮询看到服务端执行结果。
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        {
          type: 'tool_result',
          payload: {
            actionId: 'act_1',
            ok: true,
            status: 'applied',
            result: JSON.stringify({ note: { id: 'note_1', title: '我的笔记' }, status: 'applied' }),
          },
        },
      ]),
    )
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]
      expect(action?.status).toBe('applied')
      expect(action?.resultNote).toBe('「我的笔记」')
    })
    store.detach('panel-closed')
  })

  it('confirm 落下的 tool_result（status confirmed）把它钉成服务端事实', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
      ]),
    )
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]!
      expect(action.status).toBe('confirmed')
      expect(action.factSource).toBe('run-event')
    })
    store.detach('panel-closed')
  })

  it('执行失败来自 tool_result 的 ok:false，并有原因', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', ok: false, error: 'REVISION_CONFLICT' } },
      ]),
    )
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]
      expect(action?.status).toBe('failed')
      expect(action?.detail).toBe('REVISION_CONFLICT')
    })
    store.detach('panel-closed')
  })
})

describe('拒绝：要服务端说 rejected', () => {
  it('reject 200 + status rejected 才算拒绝生效', async () => {
    const store = await startAwaitingRun()
    expect(await store.rejectToolAction('act_1')).toBe(true)

    expect(rejectAction).toHaveBeenCalledWith('act_1', {
      reason: 'user',
      scope: { runId: 'run_1', conversationId: 'conv_1' },
    })
    expect(store.getSnapshot().toolActions[0]!.status).toBe('rejected')
    expect(store.getSnapshot().actionFeedback?.message).toContain('不会改动你的内容')
    store.detach('panel-closed')
  })

  it('响应没有说 rejected 时不宣布拒绝生效', async () => {
    rejectAction.mockResolvedValue({ actionId: 'act_1', status: 'proposed' })
    const store = await startAwaitingRun()

    expect(await store.rejectToolAction('act_1')).toBe(false)
    expect(store.getSnapshot().toolActions[0]!.status).toBe('proposed')
    expect(store.getSnapshot().toolActions[0]!.requestUncertain).toBe(true)
    expect(store.getSnapshot().actionFeedback?.message).toContain('没有确认这次拒绝')
    store.detach('panel-closed')
  })

  it('reject 落下的 tool_result（status rejected）同样成立（事件优先）', async () => {
    const store = await startAwaitingRun()
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'rejected' } },
      ]),
    )
    await vi.waitFor(() => expect(store.getSnapshot().toolActions[0]?.status).toBe('rejected'))
    expect(store.getSnapshot().toolActions[0]!.factSource).toBe('run-event')
    store.detach('panel-closed')
  })
})

describe('请求失败', () => {
  it('网络丢失：只说「不确定是否送达」，不重复发送', async () => {
    confirmAction.mockRejectedValue(new Error('请求超时 (8000ms)'))
    const store = await startAwaitingRun()

    expect(await store.confirmToolAction('act_1')).toBe(false)
    expect(confirmAction).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot().toolActions[0]!.status).toBe('proposed')
    expect(store.getSnapshot().toolActions[0]!.requestUncertain).toBe(true)
    expect(store.getSnapshot().actionFeedback?.message).toContain('不确定')
    store.detach('panel-closed')
  })

  it('服务端明确拒绝（4xx）按错误码说实话，不标成不确定', async () => {
    confirmAction.mockRejectedValue(
      new AgentApiError('authorization expired', 'AUTHORIZATION_REQUIRED', 403, 'expired'),
    )
    const store = await startAwaitingRun()

    expect(await store.confirmToolAction('act_1')).toBe(false)
    const action = store.getSnapshot().toolActions[0]!
    expect(action.status).toBe('proposed')
    expect(action.requestUncertain).toBe(false)
    expect(store.getSnapshot().actionFeedback?.message).toContain('过期')
    store.detach('panel-closed')
  })

  it('缺少运行或对话标识时不发送请求', async () => {
    const store = createAgentSessionStore()
    expect(await store.confirmToolAction('act_1')).toBe(false)
    expect(confirmAction).not.toHaveBeenCalled()
    expect(store.getSnapshot().actionFeedback?.message).toContain('没有发送任何请求')
    store.detach('panel-closed')
  })
})

describe('事实不被本地记账覆盖', () => {
  it('已经 applied 的动作在后续轮询里仍然是 applied（不会回到 proposed）', async () => {
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', ok: true, status: 'applied' } },
      ]),
    )
    const store = createAgentSessionStore()
    expect(await store.send('改笔记')).toBe(true)
    await vi.waitFor(() => expect(store.getSnapshot().toolActions[0]?.status).toBe('applied'))

    await vi.waitFor(() => expect(store.getSnapshot().run?.state).toBe('awaiting_confirmation'))
    expect(store.getSnapshot().toolActions[0]!.status).toBe('applied')
    store.detach('panel-closed')
  })

  it('新对话清空动作与响应事实（它们属于上一条运行）', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    store.newConversation()

    expect(store.getSnapshot().toolActions).toEqual([])
    expect(store.getSnapshot().actionFeedback).toBeNull()
    store.detach('panel-closed')
  })
})

describe('真实后端事件顺序（confirmed 之后还有终态）', () => {
  it('proposed → confirmed → applied 在轮询里推进到「改动已完成」', async () => {
    const store = await startAwaitingRun()
    expect(await store.confirmToolAction('act_1')).toBe(true)

    // 服务端写入自己的决定事实。
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', tool: 'note.patch', status: 'confirmed' } },
      ]),
    )
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]!
      expect(action.status).toBe('confirmed')
      expect(action.factSource).toBe('run-event')
    })

    // 随后写入执行事实：必须能推进，而不是永远停在「已确认」。
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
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
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]!
      expect(action.status).toBe('applied')
      expect(action.resultNote).toBe('note_1 · 版本 4')
    })
    store.detach('panel-closed')
  })

  it('proposed → confirmed → failed 推进到失败', async () => {
    const store = await startAwaitingRun()
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', status: 'confirmed' } },
        { type: 'tool_result', payload: { actionId: 'act_1', status: 'failed', error: 'REVISION_CONFLICT' } },
      ]),
    )
    await vi.waitFor(() => {
      const action = store.getSnapshot().toolActions[0]!
      expect(action.status).toBe('failed')
      expect(action.detail).toBe('REVISION_CONFLICT')
    })
    store.detach('panel-closed')
  })

  it('有 actionId 时 ok:true 不推断写入（等待显式 applied）', async () => {
    getRunEvents.mockResolvedValue(
      eventsPage([
        ...PROPOSAL,
        { type: 'tool_result', payload: { actionId: 'act_1', ok: true } },
      ]),
    )
    const store = createAgentSessionStore()
    expect(await store.send('改笔记')).toBe(true)
    await vi.waitFor(() => expect(store.getSnapshot().run?.events.length).toBe(2))
    expect(store.getSnapshot().toolActions[0]!.status).toBe('proposed')
    store.detach('panel-closed')
  })
})

describe('请求返回时作用域已经变了', () => {
  it('旧运行的确认结果不写进新会话（成功路径）', async () => {
    let release: (() => void) | null = null
    confirmAction.mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () =>
            resolve({
              actionId: 'act_1',
              authorizationRef: 'grant',
              expiresAt: '2026-11-24T00:05:00Z',
              actionCategory: 'note.patch',
              scope: {},
            })
        }),
    )
    const store = await startAwaitingRun()
    const pending = store.confirmToolAction('act_1')
    await vi.waitFor(() => expect(release).not.toBeNull())

    // 请求还没回来，用户已经换了对话。
    store.newConversation()
    release!()
    expect(await pending).toBe(false)

    // 旧结果被丢弃：新会话的卡片与反馈都不该出现「已确认」。
    expect(store.getSnapshot().toolActions).toEqual([])
    expect(store.getSnapshot().actionFeedback).toBeNull()
    store.detach('panel-closed')
  })

  it('旧运行的失败原因不挂到新会话上（失败路径）', async () => {
    let reject: ((reason: unknown) => void) | null = null
    confirmAction.mockImplementation(
      () =>
        new Promise((_resolve, rejectFn) => {
          reject = rejectFn
        }),
    )
    const store = await startAwaitingRun()
    const pending = store.confirmToolAction('act_1')
    await vi.waitFor(() => expect(reject).not.toBeNull())

    store.newConversation()
    reject!(new AgentApiError('expired', 'AUTHORIZATION_REQUIRED', 403, 'expired'))
    expect(await pending).toBe(false)
    expect(store.getSnapshot().actionFeedback).toBeNull()
    store.detach('panel-closed')
  })

  it('旧请求的收尾不会清掉新请求的 in-flight 标记', async () => {
    const releases: Array<() => void> = []
    confirmAction.mockImplementation(
      () =>
        new Promise((resolve) => {
          releases.push(() =>
            resolve({
              actionId: 'act_1',
              authorizationRef: 'grant',
              expiresAt: '2026-11-24T00:05:00Z',
              actionCategory: 'note.patch',
              scope: {},
            }),
          )
        }),
    )
    const store = await startAwaitingRun()
    const first = store.confirmToolAction('act_1')
    await vi.waitFor(() => expect(releases).toHaveLength(1))

    // 换对话清掉旧令牌；新请求占住 in-flight。
    store.newConversation()
    getRunEvents.mockResolvedValue(
      eventsPage([{ type: 'tool_proposed', payload: { actionId: 'act_2', tool: 'note.patch' } }]),
    )
    // 新会话是**另一条**运行/对话（作用域真的变了）。
    const secondRun = runView({
      runId: 'run_2',
      conversationId: 'conv_2',
      state: 'awaiting_confirmation',
    })
    createRun.mockResolvedValue(secondRun)
    getRun.mockResolvedValue(secondRun)
    await store.send('再改一次')
    await vi.waitFor(() => expect(store.getSnapshot().toolActions).toHaveLength(1))
    const second = store.confirmToolAction('act_2')
    await vi.waitFor(() => expect(releases).toHaveLength(2))

    // 旧请求收尾：不能把新请求的令牌清掉。
    releases[0]!()
    expect(await first).toBe(false)
    expect(await store.confirmToolAction('act_3')).toBe(false)

    releases[1]!()
    expect(await second).toBe(true)
    store.detach('panel-closed')
  })
})
