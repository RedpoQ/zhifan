import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AGENT_SESSION_STORAGE_KEY, createAgentSessionStore } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import { AgentApiError } from '@/lib/clients/agent'
import type { LearningContextPreview, MessagePage, RunView } from '@/lib/clients/agent'
import type { ReadingSelectionRequest } from '@/lib/workspace/reading-selection'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    createRun: vi.fn(),
    getLearningContext: vi.fn(),
    getRun: vi.fn(),
    getRunEvents: vi.fn(),
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn(),
  }
})

const createRun = vi.mocked(agent.createRun)
const getLearningContext = vi.mocked(agent.getLearningContext)
const getRun = vi.mocked(agent.getRun)
const getRunEvents = vi.mocked(agent.getRunEvents)
const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)

const SELECTION: ReadingSelectionRequest = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  blockId: 'block-2',
  charStart: 0,
  charEnd: 9,
  quote: '相关性不等于因果性',
}

const SELECTION_VIEW = {
  ...SELECTION,
  documentTitle: '推理讲义',
  unitTitle: '第三节 相关性',
  section: '第一节 相关性',
  pageNumber: 3,
  chunkIds: ['chunk-1'],
  fingerprint: 'sel-hash',
}

const STAMP = {
  contextFingerprint: 'ctx-hash',
  selectionFingerprint: 'sel-hash',
  selectionDocumentId: 'doc_1',
  selectionLearningUnitId: 'unit_1',
  selectionRevisionId: 'rev_a',
  selectionBlockId: 'block-2',
}

function previewWithSelection(): LearningContextPreview {
  return {
    goal: null,
    material: null,
    selection: SELECTION_VIEW,
    thread: null,
    learningState: null,
    stamp: STAMP,
  }
}

function contextPreview(contextFingerprint: string): LearningContextPreview {
  return {
    goal: null,
    material: null,
    selection: null,
    thread: null,
    learningState: null,
    stamp: {
      contextFingerprint,
      snapshotAt: '2026-12-16T00:00:00Z',
      selectionFingerprint: null,
      selectionDocumentId: null,
      selectionLearningUnitId: null,
      selectionRevisionId: null,
      selectionBlockId: null,
    },
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve
    reject = onReject
  })
  return { promise, resolve, reject }
}

function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: 'run_1',
    conversationId: 'conv_1',
    state: 'running',
    runtimeKind: 'dsh',
    finishReason: null,
    errorCode: null,
    errorMessage: null,
    httpStatus: null,
    providerCode: null,
    lastSeq: 1,
    createdAt: '2026-12-16T00:00:00Z',
    updatedAt: '2026-12-16T00:00:01Z',
    ...overrides,
  }
}

const page = (
  messages: MessagePage['messages'],
  hasMore = false,
  nextCursor = 0,
): MessagePage => ({
  conversationId: 'conv_1',
  messages,
  nextCursor,
  hasMore,
})

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  listMessages.mockResolvedValue(page([]))
  listConversationArtifacts.mockResolvedValue([])
  getRun.mockResolvedValue(runView({ state: 'completed', finishReason: 'completed' }))
  getRunEvents.mockResolvedValue({ runId: 'run_1', events: [], nextCursor: 0, hasMore: false })
})

describe('reading selection -> agent run context (#831)', () => {
  it('previews the selection through the server, then sends descriptor + stamp', async () => {
    getLearningContext.mockResolvedValue(previewWithSelection())
    createRun.mockResolvedValue(runView())
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result).toEqual({ ok: true })
    expect(getLearningContext).toHaveBeenCalledWith(
      expect.objectContaining({
        selection: SELECTION,
        goalId: null,
        documentId: null,
        learningUnitId: null,
      }),
      expect.any(AbortSignal),
    )
    expect(createRun).toHaveBeenCalledTimes(1)
    const input = createRun.mock.calls[0]![0]
    expect(input.input).toBe('这里什么意思？')
    expect(input.context).toEqual({
      selection: SELECTION,
      ...STAMP,
    })
    expect(store.getSnapshot().context.selection.selection).toBeUndefined()
  })

  it('does not create a run when the server refuses the selection preview', async () => {
    getLearningContext.mockRejectedValue(
      new AgentApiError('选段与原文不一致', 'VALIDATION_FAILED', 422, null),
    )
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result).toEqual({ ok: false, message: '选段与原文不一致' })
    expect(createRun).not.toHaveBeenCalled()
    // Selection identifiers never leak into the local storage memory.
    expect(localStorage.getItem('zhifan.agent-session') ?? '').not.toContain(SELECTION.quote)
  })

  it('keeps the preview error instead of sending when the selection is not verified', async () => {
    getLearningContext.mockResolvedValue({
      goal: null,
      material: null,
      selection: null,
      stamp: STAMP,
    })
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result.ok).toBe(false)
    expect(createRun).not.toHaveBeenCalled()
  })

  it('confirms a selection from global scope without treating normalization as a switch', async () => {
    getLearningContext.mockImplementation((input) =>
      input.selection
        ? Promise.resolve(previewWithSelection())
        : Promise.resolve(contextPreview('global-ctx')),
    )
    createRun.mockResolvedValue(runView())
    const store = createAgentSessionStore()
    await store.enterGlobalScope()
    expect(store.getSnapshot().context.selection.scope).toBe('global')

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result).toEqual({ ok: true })
    expect(createRun).toHaveBeenCalledTimes(1)
    const input = createRun.mock.calls[0]![0]
    expect(input.input).toBe('这里什么意思？')
    expect(input.context).toMatchObject({ selection: SELECTION })
    expect(getLearningContext).toHaveBeenCalledWith(
      expect.objectContaining({ selection: SELECTION }),
      expect.any(AbortSignal),
    )
    expect(getLearningContext).not.toHaveBeenCalledWith(
      expect.objectContaining({ selection: SELECTION, scope: 'global' }),
      expect.any(AbortSignal),
    )
    const state = store.getSnapshot()
    expect(state.context.stale).toBe(false)
    expect(state.context.selection.selection).toBeUndefined()
  })

  it('does not send an empty question', async () => {
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '   ')

    expect(result.ok).toBe(false)
    expect(getLearningContext).not.toHaveBeenCalled()
    expect(createRun).not.toHaveBeenCalled()
  })
})

describe('stale preview invalidation (#832)', () => {
  it('never sends a selection preview that lands after its context was invalidated', async () => {
    const latePreview = deferred<LearningContextPreview>()
    getLearningContext.mockReturnValue(latePreview.promise)
    const store = createAgentSessionStore()

    const asking = store.askSelection(SELECTION, '这里什么意思？')
    await vi.waitFor(() => expect(getLearningContext).toHaveBeenCalledTimes(1))

    store.invalidateSelectionPreview()
    latePreview.resolve(previewWithSelection())

    const result = await asking
    expect(result.ok).toBe(false)
    expect(result.ok ? '' : result.message).toContain('没有发送')
    expect(createRun).not.toHaveBeenCalled()
    const state = store.getSnapshot()
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.selection ?? null).toBeNull()

    createRun.mockResolvedValue(runView())
    expect(await store.send('下一个问题')).toBe(true)
    expect(createRun.mock.calls[0]![0].context).toBeUndefined()
  })

  it('after a failed selection, re-preview and switching back never restore the old passage', async () => {
    getLearningContext.mockImplementation((input) =>
      input.selection
        ? Promise.resolve(previewWithSelection())
        : Promise.resolve(contextPreview(String(input.goalId ?? 'plain'))),
    )
    createRun.mockRejectedValueOnce(new Error('网络中断'))
    const store = createAgentSessionStore()

    const failed = await store.askSelection(SELECTION, '这里什么意思？')
    expect(failed.ok).toBe(false)
    expect(store.getSnapshot().context.selection.selection).toBeUndefined()

    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })
    expect(store.getSnapshot().context.selection.selection).toBeUndefined()
    await store.setContext({ goalId: null, documentId: null, learningUnitId: null })
    const afterSwitchBack = store.getSnapshot()
    expect(afterSwitchBack.context.selection.selection).toBeUndefined()
    expect(afterSwitchBack.context.preview?.selection ?? null).toBeNull()
    expect(createRun).toHaveBeenCalledTimes(1)
  })

  it('drops a refused selection so the next ordinary message does not carry it', async () => {
    getLearningContext.mockResolvedValue(previewWithSelection())
    createRun.mockRejectedValueOnce(new Error('网络中断'))
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result.ok).toBe(false)
    expect(createRun).toHaveBeenCalledTimes(1)
    expect(createRun.mock.calls[0]![0].context).toMatchObject({ selection: SELECTION })
    const afterFailure = store.getSnapshot()
    expect(afterFailure.context.selection.selection).toBeUndefined()
    expect(afterFailure.context.preview?.selection ?? null).toBeNull()

    createRun.mockResolvedValue(runView({ runId: 'run_2' }))
    expect(await store.send('下一问')).toBe(true)
    const nextInput = createRun.mock.calls[1]![0]
    expect(nextInput.context).toBeUndefined()
    expect(JSON.stringify(nextInput.context ?? {})).not.toContain(SELECTION.quote)
  })

  it('does not let a stale re-preview mark a newly selected context stale', async () => {
    const staleRepreview = deferred<LearningContextPreview>()
    let goalOneCalls = 0
    getLearningContext.mockImplementation((selection) => {
      if (selection.goalId === 'goal_1') {
        goalOneCalls += 1
        return goalOneCalls === 1
          ? Promise.resolve(contextPreview('ctx-goal-1'))
          : staleRepreview.promise
      }
      return Promise.resolve(contextPreview('ctx-goal-2'))
    })
    createRun.mockRejectedValueOnce(
      new AgentApiError('stale', 'STALE_CONTEXT', 409, null),
    )
    const store = createAgentSessionStore()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })

    const sending = store.send('解释一下')
    await vi.waitFor(() => expect(goalOneCalls).toBe(2))
    await store.setContext({ goalId: 'goal_2', documentId: null, learningUnitId: null })
    staleRepreview.resolve(contextPreview('ctx-goal-1'))

    expect(await sending).toBe(false)
    const state = store.getSnapshot()
    expect(state.context.selection.goalId).toBe('goal_2')
    expect(state.context.stale).toBe(false)
    expect(state.context.preview?.stamp.contextFingerprint).toBe('ctx-goal-2')
  })

  it('does not restore a superseded context preview that arrives late', async () => {
    const first = deferred<LearningContextPreview>()
    const second = deferred<LearningContextPreview>()
    getLearningContext.mockImplementation((selection) =>
      selection.goalId === 'goal_1' ? first.promise : second.promise,
    )
    const store = createAgentSessionStore()

    const firstSwitch = store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })
    const secondSwitch = store.setContext({ goalId: 'goal_2', documentId: null, learningUnitId: null })
    second.resolve(contextPreview('ctx-goal-2'))
    await secondSwitch
    first.resolve(contextPreview('ctx-goal-1'))
    await firstSwitch

    const state = store.getSnapshot()
    expect(state.context.selection.goalId).toBe('goal_2')
    expect(state.context.preview?.stamp.contextFingerprint).toBe('ctx-goal-2')
    expect(createRun).not.toHaveBeenCalled()
  })

  it('clears a stale selection after a 409 STALE_CONTEXT refusal and never auto-sends', async () => {
    getLearningContext
      .mockResolvedValueOnce(previewWithSelection())
      .mockRejectedValueOnce(new AgentApiError('stale', 'STALE_CONTEXT', 409, null))
    createRun.mockRejectedValueOnce(
      new AgentApiError('stale', 'STALE_CONTEXT', 409, null),
    )
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result.ok).toBe(false)
    expect(result.ok ? '' : result.message).toContain('没有发送')
    expect(createRun).toHaveBeenCalledTimes(1)
    const state = store.getSnapshot()
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.selection ?? null).toBeNull()
    expect(state.context.stale).toBe(false)
    await Promise.resolve()
    expect(createRun).toHaveBeenCalledTimes(1)

    createRun.mockResolvedValue(runView())
    expect(await store.send('下一问')).toBe(true)
    expect(createRun.mock.calls[1]![0].context).toBeUndefined()
  })

  it('switching context during a selection preview never carries the old selection forward', async () => {
    const previewingSelection = deferred<LearningContextPreview>()
    const goalPreview = deferred<LearningContextPreview>()
    getLearningContext.mockImplementation((selection) =>
      selection.selection ? previewingSelection.promise : goalPreview.promise,
    )
    const store = createAgentSessionStore()

    const asking = store.askSelection(SELECTION, '这里什么意思？')
    await vi.waitFor(() => expect(getLearningContext).toHaveBeenCalledTimes(1))
    expect(store.getSnapshot().context.selection.selection).toEqual(SELECTION)

    const switching = store.setContext({
      ...store.getSnapshot().context.selection,
      goalId: 'goal_2',
    })
    await vi.waitFor(() => expect(getLearningContext).toHaveBeenCalledTimes(2))
    const secondQuery = getLearningContext.mock.calls[1]![0]
    expect(secondQuery.selection).toBeUndefined()
    goalPreview.resolve(contextPreview('ctx-goal-2'))
    await switching
    previewingSelection.resolve(previewWithSelection())

    const result = await asking
    expect(result.ok).toBe(false)
    expect(createRun).not.toHaveBeenCalled()
    const state = store.getSnapshot()
    expect(state.context.selection.goalId).toBe('goal_2')
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.selection ?? null).toBeNull()
  })
})

describe('global scope selection recovery (#832)', () => {
  function mockGlobalAwarePreview(): void {
    getLearningContext.mockImplementation((input) => {
      if (input.selection) return Promise.resolve(previewWithSelection())
      if (input.scope === 'global') return Promise.resolve(contextPreview('global-ctx'))
      if (input.goalId === 'goal_1') return Promise.resolve(contextPreview('ctx-goal-1'))
      return Promise.resolve(contextPreview('plain'))
    })
  }

  const completedRun = () =>
    runView({ state: 'completed', finishReason: 'completed' })

  async function expectNextSendCarriesGlobal(store: ReturnType<typeof createAgentSessionStore>) {
    createRun.mockReset()
    createRun.mockResolvedValueOnce(completedRun())
    expect(await store.send('下一问')).toBe(true)
    const input = createRun.mock.calls[0]![0]
    expect(input.context).toMatchObject({
      scope: 'global',
      contextFingerprint: 'global-ctx',
    })
    expect(JSON.stringify(input.context)).not.toContain(SELECTION.quote)
  }

  it('keeps global scope and a valid preview after a confirmed selection succeeds', async () => {
    createRun.mockReset()
    mockGlobalAwarePreview()
    createRun.mockResolvedValueOnce(completedRun())
    const store = createAgentSessionStore()
    await store.enterGlobalScope()
    expect(store.getSnapshot().context.preview?.stamp.contextFingerprint).toBe(
      'global-ctx',
    )

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result).toEqual({ ok: true })
    const state = store.getSnapshot()
    expect(state.context.selection.scope).toBe('global')
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.stamp.contextFingerprint).toBe('global-ctx')
    expect(state.context.preview?.selection ?? null).toBeNull()
    expect(createRun.mock.calls[0]![0].context).toMatchObject({ selection: SELECTION })

    await expectNextSendCarriesGlobal(store)
  })

  it.each([
    [
      '409 STALE_CONTEXT',
      new AgentApiError('stale', 'STALE_CONTEXT', 409, null),
    ],
    [
      '503 unavailable',
      new AgentApiError('服务暂时不可用', 'SOURCE_UNAVAILABLE', 503, null),
    ],
    ['network failure', new Error('网络中断')],
  ])(
    'restores global scope and preview after %s so the next send still carries global',
    async (_label, error) => {
      createRun.mockReset()
      mockGlobalAwarePreview()
      createRun.mockRejectedValueOnce(error)
      const store = createAgentSessionStore()
      await store.enterGlobalScope()

      const result = await store.askSelection(SELECTION, '这里什么意思？')

      expect(result.ok).toBe(false)
      expect(createRun).toHaveBeenCalledTimes(1)
      const state = store.getSnapshot()
      expect(state.context.selection.scope).toBe('global')
      expect(state.context.selection.selection).toBeUndefined()
      expect(state.context.preview?.stamp.contextFingerprint).toBe('global-ctx')
      expect(state.context.preview?.selection ?? null).toBeNull()

      await expectNextSendCarriesGlobal(store)
    },
  )

  it('keeps local goal cleanup separate from global scope recovery', async () => {
    createRun.mockReset()
    mockGlobalAwarePreview()
    const store = createAgentSessionStore()
    await store.setContext({ goalId: 'goal_1', documentId: null, learningUnitId: null })
    expect(store.getSnapshot().context.preview?.stamp.contextFingerprint).toBe(
      'ctx-goal-1',
    )
    createRun.mockRejectedValueOnce(new Error('网络中断'))

    const result = await store.askSelection(SELECTION, '这里什么意思？')

    expect(result.ok).toBe(false)
    const state = store.getSnapshot()
    expect(state.context.selection.goalId).toBe('goal_1')
    expect(state.context.selection.scope).toBeUndefined()
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.stamp.contextFingerprint).toBe('ctx-goal-1')
    expect(state.context.preview?.selection ?? null).toBeNull()

    createRun.mockReset()
    createRun.mockResolvedValueOnce(completedRun())
    expect(await store.send('下一问')).toBe(true)
    const input = createRun.mock.calls[0]![0]
    expect(input.context).toMatchObject({
      goalId: 'goal_1',
      contextFingerprint: 'ctx-goal-1',
    })
    expect(JSON.stringify(input.context)).not.toContain(SELECTION.quote)
    expect((input.context as Record<string, unknown>).scope).toBeUndefined()
  })

  it('does not drop global scope when an in-flight selection preview is cancelled', async () => {
    createRun.mockReset()
    const pendingSelection = deferred<LearningContextPreview>()
    getLearningContext.mockImplementation((input) => {
      if (input.selection) return pendingSelection.promise
      return Promise.resolve(contextPreview('global-ctx'))
    })
    createRun.mockResolvedValue(completedRun())
    const store = createAgentSessionStore()
    await store.enterGlobalScope()

    const asking = store.askSelection(SELECTION, '这里什么意思？')
    await vi.waitFor(() => expect(getLearningContext).toHaveBeenCalledTimes(2))
    expect(store.getSnapshot().context.selection.selection).toEqual(SELECTION)

    store.invalidateSelectionPreview()
    await vi.waitFor(() =>
      expect(store.getSnapshot().context.preview?.stamp.contextFingerprint).toBe(
        'global-ctx',
      ),
    )
    pendingSelection.resolve(previewWithSelection())
    await asking

    const state = store.getSnapshot()
    expect(state.context.selection.scope).toBe('global')
    expect(state.context.selection.selection).toBeUndefined()
    expect(state.context.preview?.stamp.contextFingerprint).toBe('global-ctx')
    expect(createRun).not.toHaveBeenCalled()
    await expectNextSendCarriesGlobal(store)
  })
})

describe('draft step local hint (V4 A12)', () => {
  it('sends only the selected step and question into an isolated clean conversation', async () => {
    // 预置已有对话与历史内容：提示请求不能把它们带进模型请求。
    localStorage.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: 'conv_existing',
        runId: null,
        selection: { goalId: 'goal_1', documentId: null, learningUnitId: null },
      }),
    )
    listMessages.mockResolvedValue(
      page([
        {
          id: 'msg_1',
          conversationId: 'conv_existing',
          seq: 1,
          role: 'user',
          content: '草稿全文：第一步：设 $x>0$；第三步：比较系数',
          refs: [],
          createdAt: '2026-12-16T00:00:00Z',
        },
        {
          id: 'msg_2',
          conversationId: 'conv_existing',
          seq: 2,
          role: 'assistant',
          content: '线程里的旧结论：先展开再比较常数项',
          refs: [],
          createdAt: '2026-12-16T00:00:01Z',
        },
      ]),
    )
    getLearningContext.mockResolvedValue(contextPreview('ctx-draft'))
    createRun.mockResolvedValue(runView({ runId: 'run_hint', conversationId: 'conv_hint' }))
    const store = createAgentSessionStore()
    await store.recover()
    expect(store.getSnapshot().conversationId).toBe('conv_existing')
    expect(store.getSnapshot().messages).toHaveLength(2)

    const result = await store.askDraftStep(
      '第二步：展开 $(x+1)^2 = x^2 + 2x + 1$',
      '这一步为什么要平方？',
    )

    expect(result).toEqual({ ok: true })
    expect(createRun).toHaveBeenCalledTimes(1)
    const payload = createRun.mock.calls[0]![0]
    expect(payload.input).toBe(
      '这一步为什么要平方？\n\n【选中的一步】\n第二步：展开 $(x+1)^2 = x^2 + 2x + 1$',
    )
    // 干净隔离：无既有 conversationId、无学习上下文、无历史。
    expect(payload.conversationId).toBeUndefined()
    expect(payload.context).toBeUndefined()
    expect(Object.keys(payload).sort()).toEqual(['input', 'teachingMode'])
    const serialized = JSON.stringify(payload)
    expect(serialized).not.toContain('草稿全文')
    expect(serialized).not.toContain('线程里的旧结论')
    expect(serialized).not.toContain('第一步')
    expect(serialized).not.toContain('第三步')
    // 面板当前对话与消息不被这次提示接管，也不写回既有对话。
    const state = store.getSnapshot()
    expect(state.conversationId).toBe('conv_existing')
    expect(state.messages).toHaveLength(2)
    expect(state.sending).toBe(false)
    expect(state.error).toBeNull()
    expect(listMessages).toHaveBeenCalledTimes(1)
  })

  it('does not send a bound study thread history or write into the bound thread', async () => {
    getLearningContext.mockResolvedValue(contextPreview('ctx-thread'))
    listMessages.mockResolvedValue(
      page([
        {
          id: 'msg_t1',
          conversationId: 'conv_thread',
          seq: 1,
          role: 'user',
          content: '线程里的旧问题：为什么平方？',
          refs: [],
          createdAt: '2026-12-16T00:00:00Z',
        },
      ]),
    )
    createRun.mockResolvedValue(runView({ runId: 'run_hint', conversationId: 'conv_hint' }))
    const store = createAgentSessionStore()
    await store.bindStudyThread({ studyThreadId: 'th_1', conversationId: 'conv_thread' })
    expect(store.getSnapshot().conversationId).toBe('conv_thread')

    const result = await store.askDraftStep('选中一步：比较常数项', '给点提示')

    expect(result).toEqual({ ok: true })
    const payload = createRun.mock.calls[0]![0]
    expect(payload.conversationId).toBeUndefined()
    expect(payload.context).toBeUndefined()
    expect(JSON.stringify(payload)).not.toContain('为什么平方')
    expect(JSON.stringify(payload)).not.toContain('th_1')
    const afterHint = store.getSnapshot()
    expect(afterHint.conversationId).toBe('conv_thread')
    expect(afterHint.context.selection.studyThreadId).toBe('th_1')
    expect(afterHint.messages).toHaveLength(1)

    // 正常线程发送仍用线程自己的对话与上下文，不退化。
    createRun.mockResolvedValue(
      runView({ runId: 'run_thread', conversationId: 'conv_thread' }),
    )
    expect(await store.send('继续线程里的问题')).toBe(true)
    const threadPayload = createRun.mock.calls[1]![0]
    expect(threadPayload.conversationId).toBe('conv_thread')
    expect(threadPayload.context).toMatchObject({ studyThreadId: 'th_1' })
    store.detach('panel-closed')
  })

  it('refuses an empty step without creating a run', async () => {
    const store = createAgentSessionStore()

    const result = await store.askDraftStep('   ', '给点提示')

    expect(result).toEqual({ ok: false, message: '先选中草稿里的一步。' })
    expect(createRun).not.toHaveBeenCalled()
  })

  it('surfaces the run error when the hint request cannot be accepted', async () => {
    createRun.mockRejectedValueOnce(new Error('模型未配置'))
    const store = createAgentSessionStore()

    const result = await store.askDraftStep('第一步内容', '给点提示')

    expect(result.ok).toBe(false)
    expect(createRun).toHaveBeenCalledTimes(1)
    expect(store.getSnapshot().error).toContain('模型未配置')
  })
})
