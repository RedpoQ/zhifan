/**
 * 连续性回归：草稿、对话/线程断点。工作区标签快照往返在
 * `workspace-snapshot.test.ts` 与 `workspace-content-integration.test.tsx` 里。
 *
 * 这一组用例存在的理由：本任务的改动（教学模式按作用域存、awaiting_confirmation
 * 的提议、新的 explainer 内容）都碰了会话状态，而「面板卸载一次就丢草稿/丢断点」
 * 是既有契约里最容易被顺手改坏的一条。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  AGENT_SESSION_STORAGE_KEY,
  createAgentSessionStore,
  type AgentSessionStore,
} from '@/lib/agent/session-store'
import { readTeachingMode, writeTeachingMode } from '@/lib/agent/teaching-mode-preference'
import { workspaceStore } from '@/lib/workspace/workspace-store'
import * as agent from '@/lib/clients/agent'
import type { MessagePage, MessageView, RunView } from '@/lib/clients/agent'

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
const getLearningContext = vi.mocked(agent.getLearningContext)
const confirmActionMock = vi.mocked(agent.confirmAction)

const THREAD_CONVERSATION = 'conv_thread_1'

function threadMessage(): MessageView {
  return {
    id: 'msg_thread_1',
    conversationId: THREAD_CONVERSATION,
    seq: 1,
    role: 'assistant',
    content: '先把结论写在最前面，再补证据边界。',
    refs: [{ kind: 'agent_run', runId: 'run_thread_1', state: 'completed' }],
    createdAt: '2026-11-24T00:00:01Z',
  }
}

const page = (messages: MessageView[]): MessagePage => ({
  conversationId: THREAD_CONVERSATION,
  messages,
  nextCursor: 0,
  hasMore: false,
})

function completedRun(): RunView {
  return {
    runId: 'run_thread_1',
    conversationId: THREAD_CONVERSATION,
    state: 'completed',
    runtimeKind: 'dsh',
    finishReason: 'completed',
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 0,
    createdAt: '2026-11-24T00:00:00Z',
    updatedAt: '2026-11-24T00:00:01Z',
  }
}

/** 线程上下文的最小预览：没有它 store 会拒绝发送（「没看过的内容不发送」）。 */
const THREAD_PREVIEW = {
  goal: null,
  material: null,
  thread: {
    id: 'th_1',
    revision: 2,
    updatedAt: null,
    conversationId: THREAD_CONVERSATION,
    title: '实验报告汇报',
    problemStatement: null,
    checkpointSummary: null,
    nextAction: null,
    sourceState: 'bound',
    source: null,
    noteId: null,
    noteState: 'absent',
    note: null,
    checkpoints: [],
    omittedCheckpoints: 0,
    checkpointLimit: 20,
  },
  stamp: { snapshotAt: '2026-11-24T00:00:00Z' },
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listConversationArtifacts.mockResolvedValue([])
  listMessages.mockResolvedValue(page([]))
  getRunEvents.mockResolvedValue({
    runId: 'run_thread_1',
    events: [],
    nextCursor: 0,
    hasMore: false,
  })
  getRun.mockResolvedValue(completedRun())
  createRun.mockResolvedValue(completedRun())
  getLearningContext.mockResolvedValue(THREAD_PREVIEW as never)
})

/** 模拟面板卸载（导航去设置页）：既有的「不丢草稿/不丢跟踪」契约。 */
function navigateAway(store: AgentSessionStore): void {
  store.detach('navigation')
}

describe('草稿连续性', () => {
  it('面板因导航卸载后草稿还在，且不落盘（仍是「仅本次会话」）', () => {
    const store = createAgentSessionStore()
    store.setDraft('还没发出去的半句话')

    navigateAway(store)

    expect(store.getDraft()).toBe('还没发出去的半句话')
    // 草稿不属于会话记忆：刷新后丢掉是既有契约，不能被顺手持久化。
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()
  })

  it('非线程工作台与线程分别保留草稿，重置后都不保留', async () => {
    const store = createAgentSessionStore()
    const bind = () => store.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })
    store.setDraft('工作台草稿')
    await bind()
    expect(store.getDraft()).toBe('')
    store.setDraft('教材原文')
    store.releaseStudyThread(null)
    expect(store.getDraft()).toBe('工作台草稿')
    await bind()
    expect(store.getDraft()).toBe('教材原文')
    store.reset()
    expect(store.getDraft()).toBe('')
    await bind()
    expect(store.getDraft()).toBe('')
  })

  it('等待发送钩子期间解绑，不拿旧线程的草稿创建无主 run', async () => {
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })
    store.setDraft('来自本线程的引用')
    let resume!: () => void
    store.setBeforeSendHook(() => new Promise<void>((resolve) => { resume = resolve }))
    const pending = store.send(store.getDraft())
    store.releaseStudyThread(null)
    resume()
    expect(await pending).toBe(false)
    expect(createRun).not.toHaveBeenCalled()
  })

  it('发送成功才会清空草稿（清空是调用方的决定，store 不替它清）', async () => {
    const store = createAgentSessionStore()
    store.setDraft('这个问题要发出去')
    expect(await store.send('这个问题要发出去')).toBe(true)

    // store 只保留草稿单元；是否清空由发送方决定（面板在 accepted 时清空）。
    expect(store.getDraft()).toBe('这个问题要发出去')
    store.detach('panel-closed')
  })
})

describe('学习线程断点恢复', () => {
  it('线程绑定后发送、离开、再回来：对话与消息都从服务端恢复', async () => {
    listMessages.mockResolvedValue(page([threadMessage()]))

    const first = createAgentSessionStore()
    await first.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: THREAD_CONVERSATION,
    })
    expect(await first.send('帮我改这段汇报')).toBe(true)
    // 一次发送只带线程上下文，不新建第二个对话。
    expect(createRun.mock.calls[0]![0].conversationId).toBe(THREAD_CONVERSATION)
    navigateAway(first)

    const second = createAgentSessionStore()
    await second.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: THREAD_CONVERSATION,
    })

    expect(second.getSnapshot().conversationId).toBe(THREAD_CONVERSATION)
    expect(second.getSnapshot().messages.map((message) => message.content)).toEqual([
      '先把结论写在最前面，再补证据边界。',
    ])
    expect(second.getSnapshot().context.selection.studyThreadId).toBe('th_1')
    // 刷新后仍然重新解析线程上下文（不复用旧 stamp）。
    expect(getLearningContext).toHaveBeenCalledTimes(2)
    second.detach('panel-closed')
  })

  it('回到线程时恢复这个线程自己的教学节奏（断点不只有消息）', async () => {
    writeTeachingMode({ studyThreadId: 'th_1' }, 'independent_practice')

    const first = createAgentSessionStore()
    await first.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: THREAD_CONVERSATION,
    })
    expect(first.getSnapshot().teachingMode).toBe('independent_practice')
    navigateAway(first)

    const second = createAgentSessionStore()
    await second.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: THREAD_CONVERSATION,
    })
    expect(second.getSnapshot().teachingMode).toBe('independent_practice')
    // 又写回同一作用域（没有新增键，也没有覆盖成默认值）。
    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBe('independent_practice')
    second.detach('panel-closed')
  })

  it('线程绑定失败（对话记录不存在）时给可读说明，不假装已恢复', async () => {
    listMessages.mockRejectedValue(
      new agent.AgentApiError('missing', 'RESOURCE_NOT_FOUND', 404, null),
    )

    const store = createAgentSessionStore()
    await store.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: THREAD_CONVERSATION,
    })

    expect(store.getSnapshot().transcriptError).toContain('请重新创建或刷新线程')
    expect(store.getSnapshot().messages).toEqual([])
    store.detach('panel-closed')
  })
})

describe('确认动作不碰草稿与工作区分区', () => {
  it('确认/拒绝只改动作状态：输入草稿与工作区标签都原样保留', async () => {
    listConversationArtifacts.mockResolvedValue([])
    getRunEvents.mockResolvedValue({
      runId: 'run_thread_1',
      events: [
        {
          runId: 'run_thread_1',
          seq: 1,
          type: 'tool_proposed',
          timestamp: '2026-11-24T00:00:00Z',
          payload: { actionId: 'act_keep', tool: 'note.patch' },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    confirmActionMock.mockResolvedValue({
      actionId: 'act_keep',
      authorizationRef: 'grant',
      expiresAt: '2026-11-24T00:05:00Z',
      actionCategory: 'note.patch',
      scope: {},
    })

    // 工作区里已经开着两篇不同内容（分区是用户摆好的，不该被确认动作重置）。
    workspaceStore.reset()
    workspaceStore.openTab({ kind: 'note', id: 'note_1', revision: 1 })
    const pane2 = workspaceStore.split('pane_1', 'horizontal')
    if (!pane2) throw new Error('split failed')
    workspaceStore.openTab({ kind: 'explainer', id: 'art_1', revision: 1 }, { paneId: pane2 })
    const layoutBefore = JSON.stringify(workspaceStore.getSnapshot().layout)

    // 这条用例要看「等确认」的运行，所以运行不能立刻终态（否则 tracker 不轮询）。
    createRun.mockResolvedValue({ ...completedRun(), state: 'awaiting_confirmation' })
    getRun.mockResolvedValue({ ...completedRun(), state: 'awaiting_confirmation' })

    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: THREAD_CONVERSATION })
    store.setDraft('还没发出去的半句话')
    expect(await store.send('把结论补进笔记')).toBe(true)
    await vi.waitFor(() => expect(store.getSnapshot().toolActions).toHaveLength(1))

    expect(await store.confirmToolAction('act_keep')).toBe(true)

    // 动作状态变了，但用户正在写的东西和摆好的分区都没动。
    expect(store.getSnapshot().toolActions[0]!.status).toBe('confirmed')
    expect(store.getDraft()).toBe('还没发出去的半句话')
    expect(JSON.stringify(workspaceStore.getSnapshot().layout)).toBe(layoutBefore)
    expect(Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) => pane.tabs)).toHaveLength(2)
    store.detach('panel-closed')
    workspaceStore.reset()
  })
})

describe('普通提问的显式作答引用', () => {
  const ref = { submissionArtifactId: 'art-a', submissionObservationId: 'obs-a' }
  const selected = { threadId: 'th_1', ...ref }
  it('只预览指定引用，不发消息、不改写草稿；失败保留，成功后消耗', async () => {
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: THREAD_CONVERSATION })
    store.setDraft('我的自选问题')
    getLearningContext.mockResolvedValue({ ...THREAD_PREVIEW,
      stamp: { ...THREAD_PREVIEW.stamp, submissionFingerprint: 'fp-a' },
      thread: { ...THREAD_PREVIEW.thread, referencedSubmission: { artifactId: 'art-a', observationId: 'obs-a', observedRevision: 1, componentId: 'q1', text: 'original' } },
    } as never)
    await store.quoteSubmission(selected)
    expect(store.getDraft()).toBe('我的自选问题')
    expect(createRun).not.toHaveBeenCalled()
    expect(getLearningContext).toHaveBeenLastCalledWith(expect.objectContaining(ref), expect.any(AbortSignal))
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).not.toContain('obs-a')
    createRun.mockRejectedValueOnce(new Error('不可用'))
    expect(await store.send(store.getDraft())).toBe(false)
    expect(store.getSnapshot().context.selection.submissionRef).toEqual(ref)
    expect(await store.send(store.getDraft())).toBe(true)
    expect(createRun).toHaveBeenLastCalledWith(expect.objectContaining({ input: '我的自选问题', context: expect.objectContaining({ ...ref, submissionFingerprint: 'fp-a' }) }), expect.any(AbortSignal))
    expect(store.getSnapshot().context.selection.submissionRef).toBeUndefined()
    store.detach('panel-closed')
  })

  it('新引用预览未完成不能用原预览发送；换线程后迟到的预览不能把引用带回来', async () => {
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: THREAD_CONVERSATION })
    let resolve!: (v: never) => void
    getLearningContext.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    const pending = store.quoteSubmission(selected)
    expect(await store.send('不要带上旧题')).toBe(false)
    await store.bindStudyThread({ studyThreadId: 'th_2', conversationId: null })
    resolve(THREAD_PREVIEW as never)
    await pending
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('th_2')
    expect(store.getSnapshot().context.selection.submissionRef).toBeUndefined()
    expect(createRun).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })
})
