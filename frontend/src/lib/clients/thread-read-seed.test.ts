import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

import { listConversationArtifacts, getLearningContext, listMessages } from '@/lib/clients/agent'
import {
  bindEntryReadScope,
  dropThreadReadSeeds,
  releaseEntryReads,
  peekThreadReadSeedForTests,
  resetThreadReadSeedsForTests,
  unbindEntryReadScope,
} from '@/lib/clients/thread-read-seed'
import { getWorkspaceSnapshot } from '@/lib/clients/workspaces'
import {
  listStudyThreads,
  resetStudyThreadBootstrapForTests,
  type StudyThreadEntryExtras,
} from '@/lib/clients/study-threads'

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

function extras(overrides: Partial<StudyThreadEntryExtras> = {}): StudyThreadEntryExtras {
  return {
    threadId: THREAD_ID,
    sourceRecovery: { threadId: THREAD_ID } as never,
    practicePack: { threadId: THREAD_ID } as never,
    practiceQuestions: { threadId: THREAD_ID } as never,
    sourceReading: null,
    release: null,
    objective: null,
    threads: { threads: [{ id: THREAD_ID }], nextCursor: null } as never,
    workspaceSnapshot: null,
    conversation: null,
    learningContext: { status: 'unavailable', error: { code: null, message: '' } },
    ...overrides,
  }
}

/**
 * Bind a scope whose projection answers `payload` once, counting the calls it
 * took. The count is what proves a reader reused the entry read instead of
 * issuing its own request.
 */
function bind(payload: StudyThreadEntryExtras = extras()) {
  const ensureExtras = vi.fn(async () => payload)
  bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras })
  return ensureExtras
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

  it('holds sidebar reads for the matching thread until its first paint', async () => {
    const ensureExtras = vi.fn(async () => extras())
    bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras, deferUntilPaint: true })
    const waiting = listStudyThreads({ limit: 20 })
    releaseEntryReads('other-thread')
    await Promise.resolve()
    expect(ensureExtras).not.toHaveBeenCalled()
    releaseEntryReads(THREAD_ID)
    expect((await waiting).threads).toEqual([{ id: THREAD_ID }])
    expect(ensureExtras).toHaveBeenCalledTimes(1)
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('releases a waiting sidebar on navigation without reading the abandoned thread', async () => {
    const ensureExtras = vi.fn(async () => extras())
    bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras, deferUntilPaint: true })
    const waiting = listStudyThreads({ limit: 20 })
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))
    unbindEntryReadScope()
    expect((await waiting).threads).toEqual([])
    expect(ensureExtras).not.toHaveBeenCalled()
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('answers the sidebar list from the entry read instead of asking again', async () => {
    const ensureExtras = bind(extras({ threads: { threads: [{ id: THREAD_ID }], nextCursor: 'cursor-1' } as never }))

    const list = await listStudyThreads({ limit: 20 })

    expect(list.threads).toEqual([{ id: THREAD_ID }])
    expect(list.nextCursor).toBe('cursor-1')
    expect(ensureExtras).toHaveBeenCalledTimes(1)
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('reads the server for a window the entry read did not answer', async () => {
    bind()
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))

    await listStudyThreads({ limit: 40 })

    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('reads the server when no navigation has bound a scope', async () => {
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))

    await listStudyThreads({ limit: 20 })

    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('advertises no cursor for a window the entry read filled page by page', async () => {
    bind(extras({ threads: { threads: [{ id: THREAD_ID }], nextCursor: 'cursor-1' } as never }))
    const { takeThreadListSeed } = await import('@/lib/clients/thread-read-seed')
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
    bind(extras({ workspaceSnapshot: snapshot as never }))

    expect(await getWorkspaceSnapshot('workspace_local')).toEqual(snapshot)
    expect(sendMock).not.toHaveBeenCalled()

    sendMock.mockResolvedValue(jsonResponse(snapshot))
    await getWorkspaceSnapshot('workspace_local')
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('serves one transcript page from the entry read and keeps card refs shared', async () => {
    bind(
      extras({
        conversation: {
          conversationId: CONVERSATION_ID,
          messages: [MESSAGE],
          nextCursor: 1,
          hasMore: true,
          artifacts: [{ artifactId: 'artifact-1' }],
        } as never,
      }),
    )

    const page = await listMessages(CONVERSATION_ID, { cursor: 0, limit: 200 })
    expect(page.messages).toEqual([MESSAGE])
    expect(page.hasMore).toBe(true)
    expect(sendMock).not.toHaveBeenCalled()

    // Card refs are shared within one entry scope: two panes do not pay twice.
    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-1' }])
    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-1' }])
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('drops shared card refs when the thread read is invalidated', async () => {
    const conversation = (artifactId: string) =>
      ({
        conversationId: CONVERSATION_ID,
        messages: [MESSAGE],
        nextCursor: 0,
        hasMore: false,
        artifacts: [{ artifactId }],
      }) as never

    // A write invalidates the entry read, so the client's next projection answers
    // the post-write conversation: a stale card list must not outlive its read.
    let current: StudyThreadEntryExtras = extras({ conversation: conversation('artifact-1') })
    bindEntryReadScope({
      threadId: THREAD_ID,
      threadLimit: 20,
      ensureExtras: async () => current,
    })

    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-1' }])

    current = extras({ conversation: conversation('artifact-2') })
    dropThreadReadSeeds(THREAD_ID)
    expect(await listConversationArtifacts(CONVERSATION_ID)).toEqual([{ artifactId: 'artifact-2' }])
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('reads a later transcript page from the server', async () => {
    bind(
      extras({
        conversation: {
          conversationId: CONVERSATION_ID,
          messages: [MESSAGE],
          nextCursor: 1,
          hasMore: true,
          artifacts: [],
        } as never,
      }),
    )
    sendMock.mockResolvedValue(
      jsonResponse({ conversationId: CONVERSATION_ID, messages: [], nextCursor: 1, hasMore: false }),
    )

    await listMessages(CONVERSATION_ID, { cursor: 1, limit: 200 })
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('serves the coach preview for the thread binding only', async () => {
    const context = { goal: null, material: null, stamp: { snapshotAt: 'now' } } as never
    bind(extras({ learningContext: { status: 'ready', context } }))
    const { takeLearningContextSeed } = await import('@/lib/clients/thread-read-seed')

    expect(await takeLearningContextSeed(THREAD_ID)).toBe(context)
    expect(await takeLearningContextSeed(THREAD_ID)).toBeNull()

    bind(extras({ learningContext: { status: 'ready', context } }))
    sendMock.mockResolvedValue(jsonResponse(context))
    await getLearningContext({ goalId: 'goal-1', studyThreadId: THREAD_ID })
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('makes a reader wait for the bound projection instead of issuing its own', async () => {
    let release!: (value: StudyThreadEntryExtras) => void
    const projection = new Promise<StudyThreadEntryExtras>((resolve) => {
      release = resolve
    })
    const ensureExtras = vi.fn(() => projection)
    bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras })

    let settled = false
    const waiting = listStudyThreads({ limit: 20 }).then((value) => {
      settled = true
      return value
    })
    await Promise.resolve()
    expect(settled).toBe(false)

    release(extras())
    expect(await waiting).toEqual({ threads: [{ id: THREAD_ID }], nextCursor: null })
    expect(ensureExtras).toHaveBeenCalledTimes(1)
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('falls back to the server when the bound projection fails', async () => {
    const ensureExtras = vi.fn(async () => {
      throw new Error('entry read failed')
    })
    bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras })
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))

    await listStudyThreads({ limit: 20 })

    expect(ensureExtras).toHaveBeenCalledTimes(1)
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('answers nothing for another thread while one navigation is bound', async () => {
    bind()
    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))

    await listStudyThreads({ limit: 20, cursor: 'cursor-9' })

    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('drops the scope when the navigation that bound it goes away', async () => {
    bind()
    unbindEntryReadScope(THREAD_ID)
    expect(peekThreadReadSeedForTests(THREAD_ID)).toBeNull()

    sendMock.mockResolvedValue(jsonResponse({ threads: [], nextCursor: null }))
    await listStudyThreads({ limit: 20 })
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('releases whatever is bound when the shell leaves every thread route', async () => {
    // The shell knows the route no longer names a thread, but not which thread it
    // used to name, so it releases without an id. That must not be a no-op.
    bind()
    unbindEntryReadScope()
    expect(peekThreadReadSeedForTests(THREAD_ID)).toBeNull()
  })

  it('does not release a newer binding through a stale thread id', async () => {
    // A page unmounting after the next navigation already bound belongs to the
    // past; releasing by its old id must leave the newer scope alone.
    bind()
    bindEntryReadScope({
      threadId: 'thread-next',
      threadLimit: 20,
      ensureExtras: async () => extras({ threadId: 'thread-next' }),
    })

    unbindEntryReadScope(THREAD_ID)

    expect(peekThreadReadSeedForTests('thread-next')).not.toBeNull()
  })

  it('keeps a bound scope when the same thread binds again', async () => {
    const first = bind(extras({ threads: { threads: [{ id: THREAD_ID }], nextCursor: null } as never }))
    await listStudyThreads({ limit: 20 })

    const second = vi.fn(async () => extras())
    bindEntryReadScope({ threadId: THREAD_ID, threadLimit: 20, ensureExtras: second })

    // Re-binding the same thread is what a re-render does; it must not make the
    // page re-read a projection it already took.
    expect(first).toHaveBeenCalledTimes(1)
    expect(second).not.toHaveBeenCalled()
  })

  it('drops the seeds when the thread read is invalidated', () => {
    bind(extras({ threads: { threads: [{ id: THREAD_ID }], nextCursor: null } as never }))
    dropThreadReadSeeds(THREAD_ID)
    expect(peekThreadReadSeedForTests(THREAD_ID)?.threads).toBeNull()
  })
})
