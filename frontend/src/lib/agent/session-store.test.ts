import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  AGENT_SESSION_STORAGE_KEY,
  createAgentSessionStore,
  isFinishedMessage,
  messageStateLabel,
} from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { MessagePage, MessageView, RunView } from '@/lib/clients/agent'
import * as notes from '@/lib/clients/notes'
import { NotesApiError } from '@/lib/clients/notes'
import * as studyThreadClient from '@/lib/clients/study-threads'
import { findOpenContentTab } from '@/lib/workspace/open-content'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    createRun: vi.fn(),
    requestCoachReview: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    cancelRun: vi.fn(),
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn(),
    getLearningContext: vi.fn(),
  }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return {
    ...actual,
    createNote: vi.fn(),
    getNote: vi.fn(),
    setNoteGoals: vi.fn(),
  }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return { ...actual, startCoachExplain: vi.fn() }
})

const createRun = vi.mocked(agent.createRun)
const requestCoachReview = vi.mocked(agent.requestCoachReview)
const cancelRun = vi.mocked(agent.cancelRun)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)
const getLearningContext = vi.mocked(agent.getLearningContext)
const createNote = vi.mocked(notes.createNote)
const getNote = vi.mocked(notes.getNote)
const setNoteGoals = vi.mocked(notes.setNoteGoals)
const startCoachExplain = vi.mocked(studyThreadClient.startCoachExplain)

const STAMP = {
  goalId: 'goal_1',
  goalIntentVersionNo: 1,
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_1',
  materialFingerprint: 'mat-hash',
  contextFingerprint: 'ctx-hash',
}

function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: 'run_1',
    conversationId: 'conv_1',
    state: 'completed',
    runtimeKind: 'dsh',
    finishReason: 'completed',
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 3,
    createdAt: '2026-11-14T00:00:00Z',
    updatedAt: '2026-11-14T00:00:01Z',
    historyMessages: 2,
    historyOmitted: 0,
    historyHasOlder: false,
    historyTruncated: false,
    ...overrides,
  }
}

function message(overrides: Partial<MessageView> = {}): MessageView {
  return {
    id: 'msg_1',
    conversationId: 'conv_1',
    seq: 1,
    role: 'assistant',
    content: '二分查找每次把区间折半。',
    refs: [
      {
        kind: 'agent_run',
        runId: 'run_1',
        state: 'completed',
        goalId: 'goal_1',
        goalName: '学会二分查找',
        documentId: 'doc_1',
        learningUnitId: 'unit_1',
        contentRevisionId: 'rev_1',
        documentTitle: '算法资料',
        unitTitle: '二分查找',
      },
    ],
    createdAt: '2026-11-14T00:00:01Z',
    ...overrides,
  }
}

const page = (messages: MessageView[], hasMore = false, nextCursor = 0) => ({
  conversationId: 'conv_1',
  messages,
  nextCursor,
  hasMore,
})

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  threadWorkbenchBridge.resetForTests()
  listConversationArtifacts.mockResolvedValue([])
  getRunEvents.mockResolvedValue({
    runId: 'run_1',
    events: [],
    nextCursor: 0,
    hasMore: false,
  })
  getRun.mockResolvedValue(runView())
})

describe('会话恢复', () => {
  it('reopens the remembered conversation from durable messages after a refresh', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_1' }),
    )
    listMessages.mockResolvedValue(page([message()]))
    const store = createAgentSessionStore()

    await store.recover()

    expect(listMessages).toHaveBeenCalledWith('conv_1', { cursor: 0, limit: 200 })
    const state = store.getSnapshot()
    expect(state.conversationId).toBe('conv_1')
    expect(state.messages).toHaveLength(1)
    expect(state.messages[0].content).toContain('折半')
  })

  it('shows the real terminal state of a run interrupted by a backend restart', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_1' }),
    )
    listMessages.mockResolvedValue(page([message({ refs: [] })]))
    getRun.mockResolvedValue(
      runView({
        state: 'interrupted',
        errorCode: 'RUN_INTERRUPTED',
        errorMessage: 'the application restarted while this run was active',
      }),
    )
    const store = createAgentSessionStore()

    await store.recover()

    const state = store.getSnapshot()
    expect(state.run?.state).toBe('interrupted')
    expect(state.run?.run?.errorCode).toBe('RUN_INTERRUPTED')
    expect(state.error).toBeNull()
  })

  it('re-adopts a run that is still active instead of showing it as finished', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_1' }),
    )
    listMessages.mockResolvedValue(page([message({ refs: [] })]))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'text_delta',
          timestamp: '2026-11-14T00:00:01Z',
          payload: { text: '正在回答' },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()

    await store.recover()

    const state = store.getSnapshot()
    expect(state.run?.state).toBe('running')
    // The tracker polls as soon as it is adopted: wait for the first page.
    await vi.waitFor(() =>
      expect(store.getSnapshot().run?.events.map((event) => event.type)).toContain('text_delta'),
    )
    // A second send is refused while that run is still active.
    expect(await store.send('另一个问题')).toBe(false)
    expect(createRun).not.toHaveBeenCalled()
    store.detach('panel-closed')
  })

  it('keeps an in-flight send attached when the panel detaches after a crash', async () => {
    listMessages.mockResolvedValue(page([]))
    let requestSignal: AbortSignal | undefined
    createRun.mockImplementation((_input, signal) => {
      requestSignal = signal
      return new Promise(() => undefined)
    })
    const store = createAgentSessionStore()

    const sending = store.send('继续解释')
    expect(store.getSnapshot().sending).toBe(true)

    store.detach('crash')

    expect(requestSignal?.aborted).toBe(false)
    expect(store.getSnapshot().sending).toBe(true)
    expect(store.getSnapshot().run).toBeNull()
    void sending
  })

  it('refetches the conversation when the panel is reopened after a close', async () => {
    // The run finished on the server while the panel was closed: reopening must
    // show that reply without a full page reload or a second billed send.
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_1' }),
    )
    listMessages.mockResolvedValue(page([message({ refs: [] })]))
    const store = createAgentSessionStore()
    await store.recover()
    expect(store.getSnapshot().messages).toHaveLength(1)

    store.detach('panel-closed')
    expect(store.getSnapshot().run).toBeNull()
    const callsBeforeReopen = listMessages.mock.calls.length

    listMessages.mockResolvedValue(page([message({ refs: [] }), message({ id: 'msg_2' })]))
    await store.recover()

    expect(store.getSnapshot().messages).toHaveLength(2)
    expect(listMessages.mock.calls.length).toBeGreaterThan(callsBeforeReopen)
  })

  it('resolves a blocked stale context through an explicit confirmation', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    createRun.mockRejectedValue(new AgentApiError('stale', 'STALE_CONTEXT', 409, null))
    const store = createAgentSessionStore()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })
    expect(await store.send('解释一下')).toBe(false)
    expect(store.getSnapshot().context.stale).toBe(true)

    await store.confirmContext()

    expect(store.getSnapshot().context.stale).toBe(false)
    createRun.mockResolvedValue(runView({ state: 'completed' }))
    expect(await store.send('确认后发送')).toBe(true)
  })

  it('re-adopts a run that is still active after the panel was closed', async () => {
    // A hung runtime keeps the run active; reopening the panel must give the user
    // the "stop" control instead of a dead end.
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_1' }),
    )
    listMessages.mockResolvedValue(page([message({ refs: [] })]))
    getRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    const store = createAgentSessionStore()
    await store.recover()
    expect(store.getSnapshot().run?.state).toBe('running')

    store.detach('panel-closed')
    expect(store.getSnapshot().run).toBeNull()

    await store.recover()

    expect(store.getSnapshot().run?.state).toBe('running')
    store.detach('panel-closed')
  })

  it('never adopts a remembered run that belongs to another conversation', async () => {
    // Local session memory is UI memory, not a fact source: a run id that does not
    // belong to the remembered conversation must not be tracked (or stopped) here.
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({ conversationId: 'conv_1', runId: 'run_foreign' }),
    )
    listMessages.mockResolvedValue(page([message({ refs: [] })]))
    getRun.mockResolvedValue(
      runView({ runId: 'run_foreign', conversationId: 'conv_other', state: 'running' }),
    )
    const store = createAgentSessionStore()

    await store.recover()

    expect(store.getSnapshot().messages).toHaveLength(1)
    expect(store.getSnapshot().run).toBeNull()
    const memory = JSON.parse(localStorage.getItem(AGENT_SESSION_STORAGE_KEY) as string)
    expect(memory.runId).toBeNull()
  })

  it('names the blocking run on CONVERSATION_BUSY and can stop it', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockRejectedValue(
      new AgentApiError('busy', 'CONVERSATION_BUSY', 409, null, 'run_blocking'),
    )
    cancelRun.mockResolvedValue(runView({ runId: 'run_blocking', state: 'cancelled' }))
    const store = createAgentSessionStore()

    expect(await store.send('再来一条')).toBe(false)
    const state = store.getSnapshot()
    expect(state.blockedRunId).toBe('run_blocking')
    expect(state.error).toContain('先停止它')
    expect(state.error).toContain('新对话')

    expect(await store.stopBlockedRun()).toBe(true)
    expect(cancelRun).toHaveBeenCalledWith('run_blocking', 'user')
    expect(store.getSnapshot().blockedRunId).toBeNull()
    expect(store.getSnapshot().error).toBeNull()
  })

  it('treats a vanished remembered conversation as gone, not as empty', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: 'conv_1' }))
    listMessages.mockRejectedValue(
      new AgentApiError('not found', 'RESOURCE_NOT_FOUND', 404, null),
    )
    const store = createAgentSessionStore()

    await store.recover()

    expect(store.getSnapshot().transcriptError).toContain('找不到了')
  })
})

describe('发送与上下文绑定', () => {
  it('restores the selected ids after a refresh and previews them again', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: 'conv_1',
        runId: null,
        selection: { goalId: 'goal_1', documentId: 'doc_1', learningUnitId: 'unit_1' },
      }),
    )
    listMessages.mockResolvedValue(page([message()]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    const store = createAgentSessionStore()

    await store.recover()

    expect(getLearningContext).toHaveBeenCalledWith(
      { goalId: 'goal_1', documentId: 'doc_1', learningUnitId: 'unit_1' },
      expect.anything(),
    )
    const state = store.getSnapshot()
    expect(state.context.selection).toEqual({
      goalId: 'goal_1',
      documentId: 'doc_1',
      learningUnitId: 'unit_1',
    })
    expect(state.context.preview?.stamp).toEqual(STAMP)
    // The stamp is re-derived, never replayed from storage.
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).not.toContain('contextFingerprint')
  })

  it('sends the conversation id and the previewed stamp, never free text', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: 'conv_1' }))
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({
      goal: {
        id: 'goal_1',
        name: '学会二分查找',
        intentVersionNo: 1,
        goalKind: 'open_learning',
        shortName: null,
        deadline: null,
        lifecycleStatus: 'active',
        description: null,
        descriptionTruncated: false,
      },
      material: null,
      stamp: STAMP,
    })
    createRun.mockResolvedValue(runView({ state: 'completed' }))
    const store = createAgentSessionStore()
    await store.recover()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })

    const accepted = await store.send('解释一下')

    expect(accepted).toBe(true)
    expect(createRun).toHaveBeenCalledTimes(1)
    const input = createRun.mock.calls[0]![0]
    expect(input.conversationId).toBe('conv_1')
    expect(input.context).toEqual(STAMP)
    expect(JSON.stringify(input.context)).not.toContain('解释一下')
  })

  it('发送线程问题时冻结中央当前工件和步骤，中央没有工件时发送明确的空状态', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({
      goal: null,
      material: null,
      thread: null,
      stamp: { ...STAMP, studyThreadId: 'thread_1', threadRevision: 3 },
    })
    createRun.mockResolvedValue(runView({ state: 'completed' }))
    threadWorkbenchBridge.setCentralWorkbench('thread_1', {
      tab: 'explainer',
      artifact: {
        artifactId: 'art_1',
        revision: 2,
        title: '二分查找',
        kind: 'interactive_html',
        summary: '每次把区间折半。',
        currentStep: { step: 2, total: 4, label: '缩小区间', text: '保留左半段。', page: 3 },
        interaction: null,
      },
    })
    const store = createAgentSessionStore()
    await store.setContext({ goalId: null, documentId: null, learningUnitId: null, studyThreadId: 'thread_1' })
    await store.send('中央这一步是什么意思？')

    const firstContext = createRun.mock.calls[0]![0].context as {
      studyThreadId?: string
      centralWorkbench?: {
        threadId: string
        tab: string
        artifact: { artifactId: string; currentStep: { step: number } } | null
      }
    }
    expect(firstContext.studyThreadId).toBe('thread_1')
    expect(firstContext.centralWorkbench).toMatchObject({
      threadId: 'thread_1',
      tab: 'explainer',
      artifact: expect.objectContaining({ artifactId: 'art_1' }),
    })
    expect(firstContext.centralWorkbench?.artifact?.currentStep).toMatchObject({ step: 2 })

    threadWorkbenchBridge.setCentralWorkbench('thread_1', { tab: 'challenge', artifact: null })
    await store.send('中央现在显示什么？')
    expect(createRun.mock.calls[1]![0].context).toMatchObject({
      centralWorkbench: { threadId: 'thread_1', tab: 'challenge', artifact: null },
    })
  })

  it('refuses to send a context the user has not previewed', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockRejectedValue(
      new AgentApiError('gone', 'RESOURCE_NOT_FOUND', 404, null),
    )
    const store = createAgentSessionStore()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })

    expect(store.getSnapshot().context.error).toBeTruthy()
    const accepted = await store.send('解释一下')
    expect(accepted).toBe(false)
    expect(createRun).not.toHaveBeenCalled()
  })

  it('re-previews after 409 STALE_CONTEXT and keeps the send blocked until confirmed', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    createRun.mockRejectedValue(
      new AgentApiError('stale', 'STALE_CONTEXT', 409, null),
    )
    const store = createAgentSessionStore()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })
    expect(store.getSnapshot().context.stale).toBe(false)

    expect(await store.send('解释一下')).toBe(false)

    const state = store.getSnapshot()
    expect(state.context.stale).toBe(true)
    // The refreshed preview is shown again; the panel says the context changed.
    expect(state.context.preview?.stamp).toEqual(STAMP)
    expect(getLearningContext).toHaveBeenCalledTimes(2)
    expect(await store.send('再试一次')).toBe(false)
    expect(createRun).toHaveBeenCalledTimes(1)
  })

  it('starts a new conversation without carrying the old id or history', async () => {
    localStorage.setItem(AGENT_SESSION_STORAGE_KEY, JSON.stringify({ conversationId: 'conv_1' }))
    listMessages.mockResolvedValue(page([message()]))
    const store = createAgentSessionStore()
    await store.recover()

    store.newConversation()

    const state = store.getSnapshot()
    expect(state.conversationId).toBeNull()
    expect(state.messages).toEqual([])
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()

    createRun.mockResolvedValue(runView({ conversationId: 'conv_2', state: 'running', finishReason: null }))
    await store.send('新对话的第一问')
    expect(createRun.mock.calls[0]![0].conversationId).toBeUndefined()
  })
})

describe('保存笔记', () => {
  const reply = message()

  it('creates the note with a deterministic id and links the frozen goal', async () => {
    createNote.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: [],
      },
    })
    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_1'],
    })
    const store = createAgentSessionStore()

    store.openNoteDraft(reply)
    expect(store.getSnapshot().note?.goalId).toBe('goal_1')
    expect(store.getSnapshot().note?.body).toContain('资料「算法资料」')
    expect(store.getSnapshot().note?.body).toContain('学习单元「二分查找」')
    expect(store.getSnapshot().note?.body).not.toContain('资料ID doc_1')
    expect(store.getSnapshot().note?.body).not.toContain('对话运行 run_1')

    await store.saveNote()

    expect(createNote.mock.calls[0]![0].noteId).toBe('note-from-run-run_1')
    expect(createNote.mock.calls[0]![0].idempotencyKey).toBe('note-from-run-run_1')
    expect(setNoteGoals).toHaveBeenCalledWith('note-from-run-run_1', ['goal_1'])
    // 已建且已关联：只有这一态叫「已保存」。
    expect(store.getSnapshot().note?.save).toEqual({
      status: 'saved',
      noteId: 'note-from-run-run_1',
      revision: 1,
    })
  })

  it('skips model disclaimer prefix when deriving default note title', () => {
    const store = createAgentSessionStore()

    store.openNoteDraft({
      id: 'msg-disclaimer-multiline',
      seq: 1,
      role: 'assistant',
      content: '这是一道来自一般知识的自拟题，并非来自你上传的资料。\n\n**红黑树的五条性质与旋转平衡**',
      refs: [{ kind: 'agent_run', runId: 'run_d1', state: 'completed' }],
      createdAt: null,
    })
    expect(store.getSnapshot().note?.title).toBe('红黑树的五条性质与旋转平衡')

    store.openNoteDraft({
      id: 'msg-disclaimer-inline',
      seq: 2,
      role: 'assistant',
      content: '好的，这是一道来自一般知识的自拟题，并非来自你上传的资料。请判断二分查找中 `mid` 的写法。',
      refs: [{ kind: 'agent_run', runId: 'run_d2', state: 'completed' }],
      createdAt: null,
    })
    expect(store.getSnapshot().note?.title).toBe('请判断二分查找中 mid 的写法。')
  })

  it('retries only the goal link when the note was saved but the link failed', async () => {
    createNote.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: [],
      },
    })
    setNoteGoals.mockRejectedValueOnce(new Error('网络中断'))
    const store = createAgentSessionStore()
    store.openNoteDraft(reply)

    await store.saveNote()
    // 笔记写进去了、目标没关联上：这不叫「已保存」（D-04）。
    const pending = store.getSnapshot().note?.save
    expect(pending).toMatchObject({ status: 'link_pending', noteId: 'note-from-run-run_1' })
    expect(pending && 'message' in pending ? pending.message : '').toContain('关联学习目标失败')

    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other', 'goal_1'],
    })
    // The note already carries another goal: the retry must keep it.
    getNote.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other'],
    })
    await store.saveNote()

    expect(createNote).toHaveBeenCalledTimes(1)
    expect(setNoteGoals).toHaveBeenCalledTimes(2)
    expect(setNoteGoals.mock.calls[1]).toEqual(['note-from-run-run_1', ['goal_other', 'goal_1']])
    expect(store.getSnapshot().note?.save.status).toBe('saved')
  })

  it('keeps the note goals when a retried save is replayed as already_applied', async () => {
    // The response of the first save was lost; the same noteId+key+body is sent
    // again and the note owner replays it. The note already carries another goal.
    createNote.mockResolvedValue({
      status: 'already_applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: ['goal_other'],
      },
    })
    getNote.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other'],
    })
    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '学习笔记',
      bodyMarkdown: 'x',
      revision: 1,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other', 'goal_1'],
    })
    const store = createAgentSessionStore()
    store.openNoteDraft(reply)

    await store.saveNote()

    expect(setNoteGoals).toHaveBeenCalledWith('note-from-run-run_1', ['goal_other', 'goal_1'])
  })

  it('tells the user an edited version was not saved on an idempotency conflict', async () => {
    createNote.mockRejectedValue(
      new NotesApiError('IDEMPOTENCY_CONFLICT', 'conflict', 409, undefined),
    )
    getNote.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '用户改过的标题',
      bodyMarkdown: '用户改过的正文',
      revision: 3,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: [],
    })
    const store = createAgentSessionStore()
    store.openNoteDraft(reply)
    store.updateNoteDraft({ title: '我编辑过的标题' })

    await store.saveNote()

    const note = store.getSnapshot().note
    expect(note).not.toBeNull()
    // The edited text is kept, and the user is told it was NOT saved.
    expect(note?.title).toBe('我编辑过的标题')
    const save = note?.save
    expect(save?.status).toBe('conflict')
    expect(save && 'message' in save ? save.message : '').toContain('没有保存')
    // The existing note is still openable, but it is not presented as this save.
    expect(save).toMatchObject({ noteId: 'note-from-run-run_1' })
  })

  it('never overwrites an existing note and keeps its other goals on conflict', async () => {
    createNote.mockRejectedValue(
      new NotesApiError('IDEMPOTENCY_CONFLICT', 'conflict', 409, undefined),
    )
    getNote.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '用户改过的标题',
      bodyMarkdown: '用户改过的正文',
      revision: 3,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other'],
    })
    setNoteGoals.mockResolvedValue({
      id: 'note-from-run-run_1',
      title: '用户改过的标题',
      bodyMarkdown: '用户改过的正文',
      revision: 3,
      createdAt: '2026-11-14T00:00:00Z',
      updatedAt: '2026-11-14T00:00:00Z',
      deletedAt: null,
      folderId: null,
      goalIds: ['goal_other', 'goal_1'],
    })
    const store = createAgentSessionStore()
    store.openNoteDraft(reply)

    await store.saveNote()

    expect(getNote).toHaveBeenCalledWith('note-from-run-run_1')
    // The union keeps the note's other goals; the confirmed one is added.
    expect(setNoteGoals).toHaveBeenCalledWith('note-from-run-run_1', [
      'goal_other',
      'goal_1',
    ])
    const note = store.getSnapshot().note
    // 冲突态仍带着「服务端上那一篇」的标识与 revision，所以它可以被打开；
    // 但这次修改没有落盘，state 不能叫 saved。
    expect(note?.save).toMatchObject({
      status: 'conflict',
      noteId: 'note-from-run-run_1',
      revision: 3,
    })
  })
})

describe('会话止血（D-32）', () => {
  const reply = message()

  it('reserves the send before the pre-send hook so a second click cannot start a second run', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    const store = createAgentSessionStore()
    let releaseHook: () => void = () => {}
    store.setBeforeSendHook(
      () =>
        new Promise<void>((resolve) => {
          releaseHook = resolve
        }),
    )

    const first = store.send('第一问')
    const second = store.send('第二问')
    // 占位在钩子之前就建立：等待中的那一次不能给第二次点击留出发送路径。
    expect(store.getSnapshot().sending).toBe(true)

    releaseHook()
    expect(await first).toBe(true)
    expect(await second).toBe(false)
    expect(createRun).toHaveBeenCalledTimes(1)
  })

  it('drops a note write-back that arrives after the draft was closed', async () => {
    let releaseCreate: (value: unknown) => void = () => {}
    createNote.mockReturnValue(
      new Promise((resolve) => {
        releaseCreate = resolve
      }) as unknown as ReturnType<typeof notes.createNote>,
    )
    const store = createAgentSessionStore()
    store.openNoteDraft(reply)

    const saving = store.saveNote()
    store.closeNoteDraft()
    releaseCreate({
      status: 'applied',
      resourceIds: ['note-from-run-run_1'],
      revisions: { 'note-from-run-run_1': 1 },
      note: {
        id: 'note-from-run-run_1',
        title: '学习笔记',
        bodyMarkdown: 'x',
        revision: 1,
        createdAt: '2026-11-14T00:00:00Z',
        updatedAt: '2026-11-14T00:00:00Z',
        deletedAt: null,
        folderId: null,
        goalIds: [],
      },
    })
    await saving

    // 草稿已关：这次保存的结果不得把编辑器重新塞回快照。
    expect(store.getSnapshot().note).toBeNull()
  })

  it('unbinds the thread context when the route is no longer that thread', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'thread_1', conversationId: null })
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('thread_1')

    // 路由已经不在这个线程上：线程上下文不得再跟着面板走。
    store.releaseStudyThread(null)
    expect(store.getSnapshot().context.selection.studyThreadId).toBeNull()
    expect(store.getSnapshot().context.preview).toBeNull()

    // 仍在同一个线程上时是 no-op（StrictMode / 重复渲染不能把绑定清掉）。
    await store.bindStudyThread({ studyThreadId: 'thread_1', conversationId: null })
    store.releaseStudyThread('thread_1')
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('thread_1')
  })

  it('drops a preview that resolves after the thread was released', async () => {
    let releasePreview: (value: unknown) => void = () => {}
    getLearningContext.mockReturnValue(
      new Promise((resolve) => {
        releasePreview = resolve
      }) as unknown as ReturnType<typeof agent.getLearningContext>,
    )
    const store = createAgentSessionStore()
    const binding = store.bindStudyThread({ studyThreadId: 'thread_1', conversationId: null })
    store.releaseStudyThread(null)
    releasePreview({ goal: null, material: null, stamp: STAMP })
    await binding

    const state = store.getSnapshot()
    expect(state.context.selection.studyThreadId).toBeNull()
    expect(state.context.preview).toBeNull()
  })

  it('releasing on unmount only unbinds the thread this panel bound', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'thread_1', conversationId: null })

    // 卸载清理：绑定就是自己那一条 → 解绑（否则设置页会留下一份没 owner 的绑定）。
    store.releaseStudyThreadBinding('thread_1')
    expect(store.getSnapshot().context.selection.studyThreadId).toBeNull()

    // 新线程的绑定已经挂上：上一任的清理无权清它（切线程时不能误清）。
    await store.bindStudyThread({ studyThreadId: 'thread_2', conversationId: null })
    store.releaseStudyThreadBinding('thread_1')
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('thread_2')
  })

  it('keeps the binding while a run from that thread is still live', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'thread_1', conversationId: 'conv_1' })
    expect(await store.send('继续解释')).toBe(true)

    store.releaseStudyThreadBinding('thread_1')

    // 绑定留着：面板重新挂回来时它是这条 run 的身份，撤掉就会当成「换了线程」全重置，
    // 把正在跟踪的 run 一并丢掉并停掉轮询。
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('thread_1')
    expect(store.getSnapshot().run?.state).toBe('running')
    store.detach('panel-closed')
  })

  it('does not let a late cancel answer clear a newer blocked run', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockRejectedValueOnce(
      new AgentApiError('busy', 'CONVERSATION_BUSY', 409, null, 'run_old'),
    )
    let releaseCancel: (value: RunView) => void = () => {}
    cancelRun.mockReturnValueOnce(
      new Promise<RunView>((resolve) => {
        releaseCancel = resolve
      }),
    )
    const store = createAgentSessionStore()

    expect(await store.send('第一条')).toBe(false)
    expect(store.getSnapshot().blockedRunId).toBe('run_old')

    const stopping = store.stopBlockedRun()
    store.newConversation()
    createRun.mockRejectedValueOnce(
      new AgentApiError('busy', 'CONVERSATION_BUSY', 409, null, 'run_new'),
    )
    expect(await store.send('新对话的第一条')).toBe(false)
    expect(store.getSnapshot().blockedRunId).toBe('run_new')

    releaseCancel(runView({ runId: 'run_old', state: 'cancelled' }))

    // 旧会话的取消响应属于旧作用域：既不能说“停成功了”，也不能清掉新会话的阻塞态。
    expect(await stopping).toBe(false)
    expect(store.getSnapshot().blockedRunId).toBe('run_new')
  })
})

describe('消息状态', () => {
  it('labels unfinished replies and never treats an unknown state as completed', () => {
    const cancelled = message({
      refs: [{ kind: 'agent_run', runId: 'run_1', state: 'cancelled' }],
    })
    expect(isFinishedMessage(cancelled)).toBe(false)
    expect(messageStateLabel(cancelled)).toContain('已取消')

    const unknown = message({ refs: [] })
    expect(isFinishedMessage(unknown)).toBe(false)
    expect(messageStateLabel(unknown)).toBe('完成状态未知')

    expect(isFinishedMessage(message())).toBe(true)
    expect(messageStateLabel(message())).toBeNull()
  })
})

describe('先诊后教闭环 (Diagnostic Tutor Loop)', () => {
  it('setTeachingMode 更新快照并在 createRun 时传递所选教学模式', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    const store = createAgentSessionStore()

    expect(store.getSnapshot().teachingMode).toBe('guided')
    store.setTeachingMode('direct_answer')
    expect(store.getSnapshot().teachingMode).toBe('direct_answer')

    const accepted = await store.send('请直接帮我拆解这个概念')
    expect(accepted).toBe(true)
    expect(createRun.mock.calls[0]![0].teachingMode).toBe('direct_answer')
    store.detach('panel-closed')
  })

  it('收到 artifact_ready 事件时自动在中央工作区打开对应的 openui 标签页', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-16T00:00:00Z',
          payload: { artifactId: 'art_diag_1', kind: 'openui', title: '诊断卡片', revision: 1 },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()

    expect(await store.send('出题考我')).toBe(true)
    await vi.waitFor(() => {
      expect(findOpenContentTab({ kind: 'openui', id: 'art_diag_1' })).not.toBeNull()
    })
    store.detach('panel-closed')
  })

  it('收到 interactive_html artifact_ready 时打开 explainer 标签页而不是 openui', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-16T00:00:00Z',
          payload: {
            artifactId: 'art_explain_1',
            kind: 'interactive_html',
            rendererKind: 'interactive_html',
            title: '静态图解',
            revision: 2,
            presentation: { renderer: 'static_svg', mount: 'controlled_html' },
          },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()

    expect(await store.send('给我一张图解')).toBe(true)
    await vi.waitFor(() => {
      expect(findOpenContentTab({ kind: 'explainer', id: 'art_explain_1', revision: 2 })).not.toBeNull()
    })
    expect(findOpenContentTab({ kind: 'openui', id: 'art_explain_1' })).toBeNull()
    store.detach('panel-closed')
  })

  it('线程内新呈现路径的 artifact_ready 自动打开对应标签页且不留未读提醒', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-16T00:00:00Z',
          payload: {
            artifactId: 'art_thread_openui',
            kind: 'openui',
            rendererKind: 'openui',
            title: '对照卡',
            revision: 1,
            presentation: { renderer: 'openui', mount: 'openui' },
          },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })

    expect(await store.send('给我一张对照卡')).toBe(true)
    await vi.waitFor(() => {
      expect(findOpenContentTab({ kind: 'openui', id: 'art_thread_openui' })).not.toBeNull()
    })
    expect(store.getSnapshot().pendingArtifactIds).not.toContain('art_thread_openui')
    store.detach('panel-closed')
  })

  it('startCoachReview 发起基于已保存作答的点评并在终态回读 recommendations（#351）', async () => {
    listMessages.mockResolvedValueOnce(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: 'conv_1' })

    requestCoachReview.mockResolvedValueOnce({
      runId: 'run_review_1',
      conversationId: 'conv_1',
      reviewBasis: 'pending_judgement',
    })
    getRunEvents.mockResolvedValue({ runId: 'run_review_1', events: [], nextCursor: 0, hasMore: false })
    getRun.mockResolvedValueOnce(runView({ runId: 'run_review_1', state: 'completed' }))
    listMessages.mockResolvedValueOnce(page([])).mockResolvedValue(
      page([
        message({
          id: 'msg_review_1',
          seq: 2,
          refs: [{ kind: 'agent_run', runId: 'run_review_1', state: 'completed' }],
          recommendations: [
            {
              recommendationId: 'rec_1',
              threadId: 'th_1',
              threadRevision: 3,
              kind: 'practice_question',
              title: '做一道针对练习',
              reason: '针对二分边界条件错因',
              status: 'available',
            },
          ],
        }),
      ]),
    )

    const result = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 3,
      submissionRef: { kind: 'openui_observation', observationId: 'obs_1', artifactId: 'art_1' },
    })

    expect(result).toEqual({
      ok: true,
      runId: 'run_review_1',
      conversationId: 'conv_1',
      reviewBasis: 'pending_judgement',
    })
    expect(requestCoachReview).toHaveBeenCalledWith(
      {
        threadId: 'th_1',
        threadRevision: 3,
        submissionRef: { kind: 'openui_observation', observationId: 'obs_1', artifactId: 'art_1' },
        context: {
          centralWorkbench: { threadId: 'th_1', tab: 'source', artifact: null },
        },
      },
      expect.any(AbortSignal),
    )

    await vi.waitFor(() => {
      const last = store.getSnapshot().messages.at(-1)
      expect(last?.recommendations?.[0]?.recommendationId).toBe('rec_1')
    })

    store.updateRecommendationStatus('rec_1', 'accepted')
    expect(store.getSnapshot().messages.at(-1)?.recommendations?.[0]?.status).toBe('accepted')
    store.detach('panel-closed')
  })

  it('startCoachReview 透传当前线程的中央工作台（#1073）', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_cw', conversationId: 'conv_1' })
    threadWorkbenchBridge.setCentralWorkbench('th_cw', {
      tab: 'challenge',
      artifact: null,
      practiceItem: {
        itemId: 'pack-item-1',
        kind: 'true_false',
        prompt: '题干不应被下发',
        visibleOptions: [{ key: 'true', label: '正确' }],
        attemptCount: 3,
        hintViewed: false,
      },
    })
    requestCoachReview.mockResolvedValueOnce({
      runId: 'run_review_cw',
      conversationId: 'conv_1',
      reviewBasis: 'judged',
    })
    getRun.mockResolvedValueOnce(runView({ runId: 'run_review_cw', state: 'completed' }))

    await store.startCoachReview({
      threadId: 'th_cw',
      threadRevision: 4,
      submissionRef: { kind: 'practice_pack_item', itemId: 'pack-item-1' },
    })

    expect(requestCoachReview).toHaveBeenCalledWith(
      {
        threadId: 'th_cw',
        threadRevision: 4,
        submissionRef: { kind: 'practice_pack_item', itemId: 'pack-item-1' },
        context: {
          centralWorkbench: {
            threadId: 'th_cw',
            tab: 'challenge',
            artifact: null,
            practiceItem: {
              itemId: 'pack-item-1',
              kind: 'true_false',
              prompt: '题干不应被下发',
              visibleOptions: [{ key: 'true', label: '正确' }],
              attemptCount: 3,
              hintViewed: false,
            },
          },
        },
      },
      expect.any(AbortSignal),
    )
    store.detach('panel-closed')
  })

  it('startCoachExplain 透传当前线程的中央工作台（#1073）', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_cw', conversationId: 'conv_1' })
    threadWorkbenchBridge.setCentralWorkbench('th_cw', {
      tab: 'explainer',
      artifact: null,
    })
    startCoachExplain.mockResolvedValueOnce({
      status: 'applied',
      threadId: 'th_cw',
      recommendationId: 'rec_cw',
      conversationId: 'conv_1',
      runId: 'run_explain_cw',
    })
    getRun.mockResolvedValueOnce(runView({ runId: 'run_explain_cw', state: 'completed' }))

    const result = await store.startCoachExplain('th_cw', 'rec_cw')

    expect(result).toEqual({ ok: true, runId: 'run_explain_cw', conversationId: 'conv_1' })
    expect(startCoachExplain).toHaveBeenCalledWith('th_cw', 'rec_cw', {
      signal: expect.any(AbortSignal),
      context: {
        centralWorkbench: { threadId: 'th_cw', tab: 'explainer', artifact: null },
      },
    })
    store.detach('panel-closed')
  })

  it('startCoachReview 区分 CONVERSATION_BUSY / MODEL_NOT_CONFIGURED / 版本过期 / 错题归属错误，且切走线程时丢弃迟到点评', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: 'conv_1' })

    requestCoachReview.mockRejectedValueOnce(
      new AgentApiError('busy', 'CONVERSATION_BUSY', 409, null, 'run_busy_1'),
    )
    const busyResult = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 2,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
    })
    expect(busyResult).toMatchObject({ ok: false, kind: 'busy', blockedRunId: 'run_busy_1' })

    requestCoachReview.mockRejectedValueOnce(
      new AgentApiError('missing model', 'MODEL_NOT_CONFIGURED', 422, 'no_credential'),
    )
    const modelResult = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 2,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
    })
    expect(modelResult).toMatchObject({
      ok: false,
      kind: 'model_not_configured',
      reason: 'no_credential',
    })

    requestCoachReview.mockRejectedValueOnce(
      new AgentApiError('stale', 'REVISION_CONFLICT', 409, 'thread_revision_stale'),
    )
    const staleResult = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 2,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
    })
    expect(staleResult).toMatchObject({
      ok: false,
      kind: 'thread_revision_stale',
      reason: 'thread_revision_stale',
    })

    requestCoachReview.mockRejectedValueOnce(
      new AgentApiError('not found', 'RESOURCE_NOT_FOUND', 404, 'submission_not_in_thread'),
    )
    const mismatchResult = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 2,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
    })
    expect(mismatchResult).toMatchObject({
      ok: false,
      kind: 'submission_not_in_thread',
      reason: 'submission_not_in_thread',
    })

    const pending = deferred<agent.RequestCoachReviewResult>()
    requestCoachReview.mockReturnValueOnce(pending.promise)
    const inFlightReview = store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 2,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_1' },
    })
    await store.bindStudyThread({ studyThreadId: 'th_2', conversationId: 'conv_2' })
    pending.resolve({ runId: 'run_late', conversationId: 'conv_1', reviewBasis: 'judged' })
    const lateResult = await inFlightReview
    expect(lateResult).toMatchObject({ ok: false, kind: 'failed' })
    expect(store.getSnapshot().conversationId).toBe('conv_2')
    expect(store.getSnapshot().run).toBeNull()
    store.detach('panel-closed')
  })

  it('同线程后台刷新 bindStudyThread(forceRefresh) 不会打断正在运行的教练点评（#351）', async () => {
    listMessages.mockResolvedValue(page([]))
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: {} })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })

    requestCoachReview.mockResolvedValueOnce({
      runId: 'run_keep',
      conversationId: 'conv_new_1',
      reviewBasis: 'judged',
    })
    getRun.mockResolvedValue(runView({ runId: 'run_keep', conversationId: 'conv_new_1', state: 'running' }))
    getRunEvents.mockResolvedValue({ runId: 'run_keep', events: [], nextCursor: 0, hasMore: false })

    const res = await store.startCoachReview({
      threadId: 'th_1',
      threadRevision: 4,
      submissionRef: { kind: 'practice_pack_item', itemId: 'item_2' },
    })
    expect(res.ok).toBe(true)

    await store.bindStudyThread({
      studyThreadId: 'th_1',
      conversationId: null,
      forceRefresh: true,
    })

    expect(store.getSnapshot().conversationId).toBe('conv_new_1')
    expect(store.getSnapshot().run?.runId).toBe('run_keep')
    store.detach('panel-closed')
  })
})


function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function artifactRef(artifactId: string) {
  return {
    artifactId,
    kind: 'artifact',
    artifactKind: 'openui',
    rendererKind: 'openui',
    title: `卡片 ${artifactId}`,
    revision: 1,
  }
}

function rememberConversation(conversationId: string) {
  localStorage.setItem(
    AGENT_SESSION_STORAGE_KEY,
    JSON.stringify({
      conversationId,
      runId: null,
      selection: { goalId: null, documentId: null, learningUnitId: null },
    }),
  )
}

describe('会话卡片恢复（刷新 / 切线程 / 竞态）', () => {
  it('刷新时合并消息 refs 与 run_events 窄投影，兼容旧消息形状并去重', async () => {
    rememberConversation('conv_A')
    listMessages.mockResolvedValue(
      page([
        message({
          id: 'm_new',
          conversationId: 'conv_A',
          refs: [{ kind: 'artifact', artifactId: 'art_new' }],
        }),
        message({
          id: 'm_old_shape',
          conversationId: 'conv_A',
          refs: [{ kind: 'openui', id: 'art_old_shape' }],
        }),
        // 迁移前的消息可能完全没有 refs，必须照常渲染、不报错。
        message({ id: 'm_plain', conversationId: 'conv_A', refs: [] }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([
      artifactRef('art_new'),
      artifactRef('art_projected'),
    ])
    const store = createAgentSessionStore()

    await store.recover()

    expect(listConversationArtifacts).toHaveBeenCalledWith('conv_A')
    expect(store.getSnapshot().artifactIds).toEqual([
      'art_new',
      'art_old_shape',
      'art_projected',
    ])
    store.detach('panel-closed')
  })

  it('旧卡片的 run 早于消息分页窗口时仍能从 run_events 窄投影恢复', async () => {
    rememberConversation('conv_A')
    // 最近一页消息里没有卡片：旧卡的恢复不能依赖 transcript 翻页深度。
    listMessages.mockResolvedValue(
      page([message({ conversationId: 'conv_A', refs: [] })]),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_ancient')])
    const store = createAgentSessionStore()

    await store.recover()

    expect(store.getSnapshot().artifactIds).toEqual(['art_ancient'])
    store.detach('panel-closed')
  })

  it('两个会话只恢复各自的卡片；新对话不会继承上一个会话的卡片', async () => {
    rememberConversation('conv_A')
    listMessages.mockResolvedValue(
      page([
        message({
          conversationId: 'conv_A',
          refs: [{ kind: 'artifact', artifactId: 'art_A' }],
        }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_A')])
    const store = createAgentSessionStore()

    await store.recover()
    expect(store.getSnapshot().artifactIds).toEqual(['art_A'])

    store.newConversation()
    expect(store.getSnapshot().artifactIds).toEqual([])

    rememberConversation('conv_B')
    listMessages.mockResolvedValue(
      page([
        message({
          conversationId: 'conv_B',
          refs: [{ kind: 'artifact', artifactId: 'art_B' }],
        }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_B')])
    await store.recover()

    expect(listConversationArtifacts).toHaveBeenLastCalledWith('conv_B')
    expect(store.getSnapshot().artifactIds).toEqual(['art_B'])
    store.detach('panel-closed')
  })

  it('切换会话后才返回的旧恢复结果不会注入卡片（竞态）', async () => {
    rememberConversation('conv_A')
    const pendingMessages = deferred<MessagePage>()
    listMessages.mockReturnValue(pendingMessages.promise)
    listConversationArtifacts.mockResolvedValue([artifactRef('art_A')])
    const store = createAgentSessionStore()

    const recovering = store.recover()
    await vi.waitFor(() => expect(listMessages).toHaveBeenCalled())
    store.newConversation()
    pendingMessages.resolve(
      page([
        message({
          conversationId: 'conv_A',
          refs: [{ kind: 'artifact', artifactId: 'art_A' }],
        }),
      ]),
    )

    await recovering
    expect(store.getSnapshot().artifactIds).toEqual([])
  })

  it('实时 artifact_ready 与之后的历史恢复去重，不重复记同一张卡', async () => {
    listMessages.mockResolvedValue(page([]))
    listConversationArtifacts.mockResolvedValue([])
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-16T00:00:00Z',
          payload: { artifactId: 'art_live', kind: 'openui', title: '诊断卡片', revision: 1 },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()

    expect(await store.send('出题考我')).toBe(true)
    await vi.waitFor(() => {
      expect(store.getSnapshot().artifactIds).toEqual(['art_live'])
    })

    // 模拟重开面板后的历史刷新：同一张卡同时出现在消息 refs 和窄投影里。
    store.detach('panel-closed')
    listMessages.mockResolvedValue(
      page([
        message({
          conversationId: 'conv_1',
          refs: [{ kind: 'artifact', artifactId: 'art_live' }],
        }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_live')])
    await store.recover()

    expect(store.getSnapshot().artifactIds).toEqual(['art_live'])
    expect(findOpenContentTab({ kind: 'openui', id: 'art_live' })).not.toBeNull()
    store.detach('panel-closed')
  })
})

describe('线程绑定：旧库历史卡片与未读图解（#130 × #133 接线）', () => {
  it('bindStudyThread 从 /artifacts 窄投影恢复旧库卡片，并与消息 refs 去重', async () => {
    listMessages.mockResolvedValue(
      page([
        message({
          conversationId: 'conv_thread',
          refs: [{ kind: 'artifact', artifactId: 'art_from_message' }],
        }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([
      artifactRef('art_from_message'),
      artifactRef('art_ancient'),
    ])
    const store = createAgentSessionStore()

    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: 'conv_thread' })

    expect(listConversationArtifacts).toHaveBeenCalledWith('conv_thread')
    // 消息 refs 先到、窄投影补旧库；同一张卡只出现一次。
    expect(store.getSnapshot().artifactIds).toEqual(['art_from_message', 'art_ancient'])
    expect(store.getSnapshot().context.selection.studyThreadId).toBe('th_1')
    store.detach('panel-closed')
  })

  it('线程内 artifact_ready 不抢中央焦点，只记 pendingArtifactIds；查看后清零', async () => {
    listMessages.mockResolvedValue(page([]))
    createRun.mockResolvedValue(runView({ state: 'running', finishReason: null }))
    getRunEvents.mockResolvedValue({
      runId: 'run_1',
      events: [
        {
          runId: 'run_1',
          seq: 1,
          type: 'artifact_ready',
          timestamp: '2026-11-18T00:00:00Z',
          payload: { artifactId: 'art_thread_only', kind: 'openui', title: '图解', revision: 1 },
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: null })

    expect(await store.send('给我一张对照图')).toBe(true)
    await vi.waitFor(() => {
      expect(store.getSnapshot().artifactIds).toContain('art_thread_only')
    })
    // 非抢焦：线程内绝不自动 openContent。
    expect(findOpenContentTab({ kind: 'openui', id: 'art_thread_only' })).toBeNull()
    expect(store.getSnapshot().pendingArtifactIds).toEqual(['art_thread_only'])

    store.markArtifactsViewed()
    expect(store.getSnapshot().pendingArtifactIds).toEqual([])
    // 已读不清卡片本身：右栏仍能回看。
    expect(store.getSnapshot().artifactIds).toContain('art_thread_only')
    store.detach('panel-closed')
  })

  it('两次 bind 交错时，先发起的那次结果不落地（generation 守卫）', async () => {
    // 用持有对象而不是 `let fn: Fn | null`：TS 不会跟踪闭包内的赋值，
    // 直接写 `fn?.(...)` 会被收窄成 `never`（tsc 报 TS2349）。
    const deferred: { resolve?: (value: MessagePage) => void } = {}
    listMessages.mockImplementationOnce(
      () =>
        new Promise<MessagePage>((resolve) => {
          deferred.resolve = resolve
        }),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_slow')])
    const store = createAgentSessionStore()

    const first = store.bindStudyThread({ studyThreadId: 'th_old', conversationId: 'conv_old' })

    listMessages.mockResolvedValue(
      page([
        message({
          conversationId: 'conv_new',
          refs: [{ kind: 'artifact', artifactId: 'art_new_thread' }],
        }),
      ]),
    )
    listConversationArtifacts.mockResolvedValue([artifactRef('art_new_thread')])
    await store.bindStudyThread({ studyThreadId: 'th_new', conversationId: 'conv_new' })

    deferred.resolve?.(page([]))
    await first

    expect(store.getSnapshot().context.selection.studyThreadId).toBe('th_new')
    expect(store.getSnapshot().conversationId).toBe('conv_new')
    expect(store.getSnapshot().artifactIds).toEqual(['art_new_thread'])
    store.detach('panel-closed')
  })
})

describe('离开线程与全局学习导航（#795）', () => {
  const GLOBAL_PREVIEW = {
    goal: null,
    material: null,
    thread: null,
    learningState: {
      observed: { scope: { kind: 'global', binding: 'none', label: '全局学习导航' } },
    },
    stamp: {
      snapshotAt: '2026-12-15T00:00:00Z',
      contextFingerprint: 'global-ctx',
    },
  }

  it('leaving a thread drops its binding, history and conversation; Today sends global scope only', async () => {
    getLearningContext.mockResolvedValue(GLOBAL_PREVIEW as never)
    listMessages.mockResolvedValue(page([message()]))
    listConversationArtifacts.mockResolvedValue([artifactRef('thread-art')])
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_52', conversationId: 'conv_1' })
    expect(store.getSnapshot().conversationId).toBe('conv_1')
    expect(store.getSnapshot().messages).toHaveLength(1)
    store.setDraft('线程里的草稿')

    store.releaseStudyThread(null)

    const afterLeave = store.getSnapshot()
    expect(afterLeave.context.selection.studyThreadId).toBeNull()
    expect(afterLeave.conversationId).toBeNull()
    expect(afterLeave.messages).toEqual([])
    expect(afterLeave.artifactIds).toEqual([])
    expect(afterLeave.context.preview).toBeNull()
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()

    await store.enterGlobalScope()
    expect(getLearningContext).toHaveBeenLastCalledWith(
      expect.objectContaining({ scope: 'global' }),
      expect.anything(),
    )
    createRun.mockResolvedValue(
      runView({ runId: 'run_global', conversationId: 'conv_global', state: 'running', finishReason: null }),
    )
    listMessages.mockResolvedValue({
      conversationId: 'conv_global',
      messages: [],
      nextCursor: 0,
      hasMore: false,
    })

    expect(await store.send('下一步学什么')).toBe(true)

    const input = createRun.mock.calls[0]![0]
    expect(input.conversationId).toBeUndefined()
    expect(input.context).toMatchObject({
      scope: 'global',
      snapshotAt: GLOBAL_PREVIEW.stamp.snapshotAt,
      contextFingerprint: 'global-ctx',
    })
    expect(input.context).not.toHaveProperty('studyThreadId')
    // 回到 Today 仍保留线程自己的输入草稿，不靠丢草稿来换隔离。
    expect(store.getDraft()).toBe('')
    store.detach('panel-closed')
  })

  it('a remembered thread binding is never restored as Today global context after restart', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: 'conv_52',
        runId: null,
        selection: {
          goalId: null,
          documentId: null,
          learningUnitId: null,
          studyThreadId: 'th_52',
        },
      }),
    )
    listMessages.mockResolvedValue(page([message({ conversationId: 'conv_52' })]))
    const store = createAgentSessionStore()

    // AgentDock 在 Today 路由上先解绑（路由上没有任何线程），再恢复。
    store.releaseStudyThread(null)
    await store.recover()

    expect(listMessages).not.toHaveBeenCalled()
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()
    const state = store.getSnapshot()
    expect(state.context.selection.studyThreadId ?? null).toBeNull()
    expect(state.conversationId).toBeNull()
    expect(state.messages).toEqual([])
  })

  it('recover alone also refuses a thread-bound memory instead of loading its conversation', async () => {
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: 'conv_52',
        runId: null,
        selection: { goalId: null, documentId: null, learningUnitId: null, studyThreadId: 'th_52' },
      }),
    )
    const store = createAgentSessionStore()

    await store.recover()

    expect(listMessages).not.toHaveBeenCalled()
    expect(localStorage.getItem(AGENT_SESSION_STORAGE_KEY)).toBeNull()
    expect(store.getSnapshot().conversationId).toBeNull()
  })

  it('drops a bind that resolves after the thread was released', async () => {
    const pending = deferred<MessagePage>()
    listMessages.mockReturnValueOnce(pending.promise)
    listConversationArtifacts.mockResolvedValue([artifactRef('late-art')])
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    const store = createAgentSessionStore()

    const binding = store.bindStudyThread({ studyThreadId: 'th_52', conversationId: 'conv_52' })
    await vi.waitFor(() => expect(listMessages).toHaveBeenCalled())
    store.releaseStudyThread(null)
    pending.resolve(page([message({ conversationId: 'conv_52' })]))

    await binding
    const state = store.getSnapshot()
    expect(state.context.selection.studyThreadId).toBeNull()
    expect(state.conversationId).toBeNull()
    expect(state.messages).toEqual([])
    expect(state.artifactIds).toEqual([])
  })

  it('drops a send that returns after leaving the thread and never writes its run into Today', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    listMessages.mockResolvedValue(page([]))
    const pending = deferred<RunView>()
    createRun.mockReturnValueOnce(pending.promise)
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_52', conversationId: 'conv_1' })

    const sending = store.send('线程中的问题')
    expect(store.getSnapshot().sending).toBe(true)
    store.releaseStudyThread(null)
    pending.resolve(runView({ runId: 'run_late', conversationId: 'conv_1' }))

    expect(await sending).toBe(false)
    const state = store.getSnapshot()
    expect(state.conversationId).toBeNull()
    expect(state.messages).toEqual([])
    expect(state.run).toBeNull()
    expect(state.sending).toBe(false)
  })

  it('switching threads also drops the old thread send that returns late', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    listMessages.mockResolvedValue(page([]))
    const pending = deferred<RunView>()
    createRun.mockReturnValueOnce(pending.promise)
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_old', conversationId: 'conv_old' })

    const sending = store.send('旧线程的问题')
    await store.bindStudyThread({ studyThreadId: 'th_new', conversationId: 'conv_new' })
    pending.resolve(runView({ runId: 'run_old', conversationId: 'conv_old' }))

    expect(await sending).toBe(false)
    const state = store.getSnapshot()
    expect(state.context.selection.studyThreadId).toBe('th_new')
    expect(state.conversationId).toBe('conv_new')
    expect(state.run).toBeNull()
  })

  it('explicitly returning to the thread restores its conversation, artifacts and preview', async () => {
    getLearningContext.mockResolvedValue({ goal: null, material: null, stamp: STAMP })
    listMessages.mockResolvedValue(page([message({ conversationId: 'conv_52' })]))
    listConversationArtifacts.mockResolvedValue([artifactRef('thread-art')])
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_52', conversationId: 'conv_52' })
    store.releaseStudyThread(null)
    expect(store.getSnapshot().messages).toEqual([])
    expect(store.getSnapshot().artifactIds).toEqual([])

    await store.bindStudyThread({ studyThreadId: 'th_52', conversationId: 'conv_52' })

    expect(store.getSnapshot().context.selection.studyThreadId).toBe('th_52')
    expect(store.getSnapshot().conversationId).toBe('conv_52')
    expect(store.getSnapshot().messages.map((item) => item.content)).toContain('二分查找每次把区间折半。')
    expect(store.getSnapshot().artifactIds).toContain('thread-art')
    store.detach('panel-closed')
  })
})
