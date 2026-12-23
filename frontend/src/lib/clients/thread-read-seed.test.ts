import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

import { listConversationArtifacts, getLearningContext, listMessages } from '@/lib/clients/agent'
import {
  dropThreadReadSeeds,
  peekThreadReadSeedForTests,
  resetThreadReadSeedsForTests,
  seedThreadReads,
  takeLearningContextSeed,
  takeThreadListSeed,
  trackPendingEntryRead,
} from '@/lib/clients/thread-read-seed'
import { getWorkspaceSnapshot } from '@/lib/clients/workspaces'
import { listStudyThreads, resetStudyThreadBootstrapForTests } from '@/lib/clients/study-threads'

const THREAD_ID = 'thread-1'
const CONVERSATION_ID = 'conversation-1'

const MESSAGE = {
  id: 'message-1',
  conversationId: CONVERSATION_ID,
  seq: 1,
  role: 'user',
  content: '怎么理解分层？',
  refs: [],
  createdAt: '2026-01-01T00:00:00+00:00',
}

function jsonResponse(body: unknown, status = 200) {
  return { status, contentType: 'application/json', text: JSON.stringify(body) }
}

function seed(overrides: Partial<Parameters<typeof seedThreadReads>[0]> = {}) {
  seedThreadReads({
    threadId: THREAD_ID,
    threadLimit: 20,
    threads: [{ id: 'thread-1' }],
    nextCursor: null,
    workspaceSnapshot: null,
    conversation: null,
    learningContext: null,
    ...overrides,
  })
}

describe('thread read seeds', () => {
  beforeEach(() => {
    sendMock.mockReset()
    resetThreadReadSeedsForTests()
    resetStudyThreadBootstrapForTests()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('answers the sidebar list from the entry read instead of asking again', async () => {
    seed({ threads: [{ id: THREAD_ID }], nextCursor: 'cursor-1' })

    const list = await listStudyThreads({ limit: 20 })

    expect(list.threads).toEqual([{ id: THREAD_ID }])
    expect(list.nextCursor).toBe('cursor-1')
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('reads the server for a window the entry read did not answer', async () => {
    seed({ threadLimit: 20, threads: [{ id: THREAD_ID }], nextCursor: null })
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))

    await listStudyThreads({ limit: 40 })

    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('advertises no cursor for a window the entry read filled page by page', async () => {
    seed({ threads: [{ id: THREAD_ID }], nextCursor: 'cursor-1' })
    expect(await takeThreadListSeed(20)).toEqual({
      threads: [{ id: THREAD_ID }],
      nextCursor: 'cursor-1',
    })
    // The seed is one-shot: a second caller asks the server.
    expect(await takeThreadListSeed(20)).toBeNull()
  })

  it('serves the layout snapshot once, then reads the server', async () => {
    const snapshot = {
      workspaceId: 'workspace_local',
      revision: 4,
      schemaVersion: 1,
      updatedAt: null,
      payload: null,
      resetRequired: false,
    }
    seed({ workspaceSnapshot: snapshot })

    expect(await getWorkspaceSnapshot('workspace_local')).toEqual(snapshot)
    expect(sendMock).not.toHaveBeenCalled()

    sendMock.mockResolvedValue(jsonResponse(snapshot))
    await getWorkspaceSnapshot('workspace_local')
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('serves one transcript page from the seed and keeps card refs shared', async () => {
    seed({
      conversation: {
        conversationId: CONVERSATION_ID,
        messages: [MESSAGE],
        nextCursor: 1,
        hasMore: true,
        artifacts: [{ artifactId: 'artifact-1' }],
      },
    })

    const page = await listMessages(CONVERSATION_ID, { cursor: 0, limit: 200 })
    expect(page.messages).toEqual([MESSAGE])
    expect(page.hasMore).toBe(true)
    expect(sendMock).not.toHaveBeenCalled()

    // Card refs are append-only within one entry read: two panes share them.
    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-1' }])
    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-1' }])
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('reads a later transcript page from the server', async () => {
    seed({
      conversation: {
        conversationId: CONVERSATION_ID,
        messages: [MESSAGE],
        nextCursor: 1,
        hasMore: true,
        artifacts: [],
      },
    })
    sendMock.mockResolvedValue(
      jsonResponse({ conversationId: CONVERSATION_ID, messages: [], nextCursor: 1, hasMore: false }),
    )

    await listMessages(CONVERSATION_ID, { cursor: 1, limit: 200 })
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('serves the coach preview for the thread binding only', async () => {
    const context = { goal: null, material: null, stamp: { snapshotAt: 'now' } } as never
    seed({ learningContext: context })

    expect(await takeLearningContextSeed(THREAD_ID)).toBe(context)
    expect(await takeLearningContextSeed(THREAD_ID)).toBeNull()

    seed({ learningContext: context })
    sendMock.mockResolvedValue(jsonResponse(context))
    await getLearningContext({ goalId: 'goal-1', studyThreadId: THREAD_ID })
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('waits for an entry read that is already on its way', async () => {
    let release!: (value: unknown) => void
    const pending = new Promise((resolve) => {
      release = resolve
    })
    void trackPendingEntryRead(pending)

    let settled = false
    const waiting = takeThreadListSeed(20).then((value) => {
      settled = true
      return value
    })
    await Promise.resolve()
    expect(settled).toBe(false)

    // The entry read lands: its seed answers the list only after it resolves.
    seed({ threads: [{ id: THREAD_ID }], nextCursor: null })
    release(null)
    expect(await waiting).toEqual({ threads: [{ id: THREAD_ID }], nextCursor: null })
  })

  it('drops the seeds when the thread read is invalidated', () => {
    seed({ threads: [{ id: THREAD_ID }], nextCursor: null })
    dropThreadReadSeeds(THREAD_ID)
    expect(peekThreadReadSeedForTests(THREAD_ID)).toBeNull()
  })
})
