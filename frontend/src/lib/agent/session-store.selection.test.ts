import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createAgentSessionStore } from '@/lib/agent/session-store'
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

const page = (messages: never[], hasMore = false, nextCursor = 0): MessagePage => ({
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

  it('does not send an empty question', async () => {
    const store = createAgentSessionStore()

    const result = await store.askSelection(SELECTION, '   ')

    expect(result.ok).toBe(false)
    expect(getLearningContext).not.toHaveBeenCalled()
    expect(createRun).not.toHaveBeenCalled()
  })
})
