/**
 * 教学节奏的**会话/线程作用域**语义（session-store 侧接线）。
 *
 * 这里验的是「不给别的上下文做主」：切线程/切对话读那个作用域自己的值，显式改写
 * 只覆盖当前作用域，晚到的恢复不能把用户刚点的按钮改回去。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AGENT_SESSION_STORAGE_KEY, createAgentSessionStore } from '@/lib/agent/session-store'
import {
  DEFAULT_TEACHING_MODE,
  readTeachingMode,
  writeTeachingMode,
} from '@/lib/agent/teaching-mode-preference'
import * as agent from '@/lib/clients/agent'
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
  }
})

const createRun = vi.mocked(agent.createRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)

const page = (): MessagePage => ({
  conversationId: 'conv_restored',
  messages: [],
  nextCursor: 0,
  hasMore: false,
})

function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: 'run_1',
    conversationId: 'conv_restored',
    state: 'running',
    runtimeKind: 'dsh',
    finishReason: null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 0,
    createdAt: '2026-11-24T00:00:00Z',
    updatedAt: '2026-11-24T00:00:01Z',
    ...overrides,
  }
}

/** 会话记忆（只有标识）：模拟「上次停在这个对话」。 */
function rememberConversation(conversationId: string): void {
  localStorage.setItem(
    AGENT_SESSION_STORAGE_KEY,
    JSON.stringify({
      conversationId,
      runId: null,
      selection: { goalId: null, documentId: null, learningUnitId: null },
    }),
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listConversationArtifacts.mockResolvedValue([])
  listMessages.mockResolvedValue(page())
  getRunEvents.mockResolvedValue({
    runId: 'run_1',
    events: [],
    nextCursor: 0,
    hasMore: false,
  })
  getRun.mockResolvedValue(runView({ state: 'completed' }))
  createRun.mockResolvedValue(runView())
})

describe('恢复：读的是这个对话自己的节奏', () => {
  it('恢复上次对话时带上那个对话存过的模式', async () => {
    writeTeachingMode({ conversationId: 'conv_restored' }, 'direct_answer')
    rememberConversation('conv_restored')
    const store = createAgentSessionStore()

    await store.recover()

    expect(store.getSnapshot().conversationId).toBe('conv_restored')
    expect(store.getSnapshot().teachingMode).toBe('direct_answer')
    store.detach('panel-closed')
  })

  it('别的对话的模式不会被读成当前节奏', async () => {
    writeTeachingMode({ conversationId: 'conv_other' }, 'independent_practice')
    rememberConversation('conv_restored')
    const store = createAgentSessionStore()

    await store.recover()

    expect(store.getSnapshot().teachingMode).toBe(DEFAULT_TEACHING_MODE)
    // 别的对话那一条也没被改写。
    expect(readTeachingMode({ conversationId: 'conv_other' })).toBe('independent_practice')
    store.detach('panel-closed')
  })

  it('用户显式改回后，下次恢复拿到的是改回的值（覆盖而不是追加）', async () => {
    writeTeachingMode({ conversationId: 'conv_restored' }, 'independent_practice')
    rememberConversation('conv_restored')

    const first = createAgentSessionStore()
    await first.recover()
    expect(first.getSnapshot().teachingMode).toBe('independent_practice')
    first.setTeachingMode('guided')
    expect(readTeachingMode({ conversationId: 'conv_restored' })).toBe('guided')
    first.detach('panel-closed')

    const second = createAgentSessionStore()
    await second.recover()
    expect(second.getSnapshot().teachingMode).toBe('guided')
    second.detach('panel-closed')
  })

  it('恢复晚于用户点击时，不把刚选的模式改回去', async () => {
    writeTeachingMode({ conversationId: 'conv_restored' }, 'guided')
    rememberConversation('conv_restored')
    const gate: { release: (() => void) | null } = { release: null }
    listMessages.mockImplementation(
      () =>
        new Promise((resolve) => {
          gate.release = () => resolve(page())
        }),
    )

    const store = createAgentSessionStore()
    const recovering = store.recover()
    // 恢复还在路上：用户先点了「直接拆解」。
    store.setTeachingMode('direct_answer')
    await vi.waitFor(() => expect(gate.release).not.toBeNull())
    gate.release?.()
    await recovering

    expect(store.getSnapshot().teachingMode).toBe('direct_answer')
    store.detach('panel-closed')
  })
})

describe('切线程：每个线程有自己的节奏', () => {
  it('切到另一个线程读它自己的值（没有就回到默认），切回来恢复原值', async () => {
    writeTeachingMode({ studyThreadId: 'th_algo' }, 'direct_answer')
    const store = createAgentSessionStore()

    await store.bindStudyThread({ studyThreadId: 'th_algo', conversationId: 'conv_algo' })
    expect(store.getSnapshot().teachingMode).toBe('direct_answer')

    // 在 algo 线程里显式改成独立练习。
    store.setTeachingMode('independent_practice')
    expect(readTeachingMode({ studyThreadId: 'th_algo' })).toBe('independent_practice')

    // 切到没有选择过的线程：默认节奏，不继承 algo 的选择。
    await store.bindStudyThread({ studyThreadId: 'th_net', conversationId: 'conv_net' })
    expect(store.getSnapshot().teachingMode).toBe(DEFAULT_TEACHING_MODE)
    expect(readTeachingMode({ studyThreadId: 'th_net' })).toBeNull()

    // 切回 algo：读到它自己的值，而不是 net 的默认。
    await store.bindStudyThread({ studyThreadId: 'th_algo', conversationId: 'conv_algo' })
    expect(store.getSnapshot().teachingMode).toBe('independent_practice')
    store.detach('panel-closed')
  })

  it('线程没有自己的值时沿用绑定对话的节奏（同一段学习上下文）', async () => {
    writeTeachingMode({ conversationId: 'conv_bound' }, 'independent_practice')
    const store = createAgentSessionStore()

    await store.bindStudyThread({ studyThreadId: 'th_new', conversationId: 'conv_bound' })

    expect(store.getSnapshot().teachingMode).toBe('independent_practice')
    store.detach('panel-closed')
  })
})

describe('新对话：即时选择跟着走，但不改旧对话的记账', () => {
  it('新对话保留当前选择，并在第一条 run 后写到新对话名下', async () => {
    writeTeachingMode({ conversationId: 'conv_restored' }, 'direct_answer')
    rememberConversation('conv_restored')
    createRun.mockResolvedValue(runView({ conversationId: 'conv_new' }))
    const store = createAgentSessionStore()
    await store.recover()

    store.newConversation()
    expect(store.getSnapshot().conversationId).toBeNull()
    // 实时选择保留（不是从存储读来的默认值）。
    expect(store.getSnapshot().teachingMode).toBe(DEFAULT_TEACHING_MODE)

    store.setTeachingMode('independent_practice')
    expect(await store.send('换个话题')).toBe(true)

    expect(readTeachingMode({ conversationId: 'conv_new' })).toBe('independent_practice')
    // 旧对话的记账没有被新对话覆盖。
    expect(readTeachingMode({ conversationId: 'conv_restored' })).toBe('direct_answer')
    store.detach('panel-closed')
  })

  it('还没有任何作用域时，显式选择不写盘（不产生全局默认值）', () => {
    const store = createAgentSessionStore()

    store.setTeachingMode('independent_practice')

    expect(store.getSnapshot().teachingMode).toBe('independent_practice')
    expect(localStorage.getItem('zhifan.agent-teaching-mode:v1')).toBeNull()
    store.detach('panel-closed')
  })
})
