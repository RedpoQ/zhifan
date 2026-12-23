import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

import {
  peekConversationArtifactSeed,
  resetThreadReadSeedsForTests,
  takeConversationTranscriptSeed,
  takeThreadListSeed,
} from '@/lib/clients/thread-read-seed'
import {
  getStudyThreadBootstrap,
  getStudyThreadBundle,
  peekStudyThreadBootstrap,
  resetStudyThreadBootstrapForTests,
  STUDY_THREAD_BOOTSTRAP_CACHE_MAX_AGE_MS,
  STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES,
  updateStudyThread,
} from './study-threads'

const THREAD_ID = 'thread-bootstrap-1'

const BUNDLE = {
  thread: {
    id: THREAD_ID,
    title: '网络分层',
    problemStatement: '理解网络分层',
    checkpointSummary: null,
    nextAction: null,
    revision: 3,
    sourceRef: null,
    noteId: null,
    conversationId: null,
    reviewSessionId: null,
    objectiveVersionId: null,
    createdAt: '2026-01-01T00:00:00+00:00',
    updatedAt: '2026-01-01T00:00:00+00:00',
  },
  artifactNoteState: { status: 'missing', note: null },
  sourceState: { status: 'none', source: null, detail: null },
  checkpoints: [],
  activeChallenge: null,
  latestSubmission: null,
  schedule: null,
}

const BOOTSTRAP = {
  threadId: THREAD_ID,
  threadRevision: 3,
  projectionVersion: 'learning_workspace_projection_v1',
  workspaceRevision: 3,
  workspaceStamp: 'sha256:abc',
  bundle: BUNDLE,
  workspaceProjection: { projectionVersion: 'learning_workspace_projection_v1', revision: 3, stamp: 'sha256:abc' },
  sourceRecovery: { threadId: THREAD_ID, source: null, oldReference: {}, currentVersion: null, candidates: [] },
  practicePack: {
    threadId: THREAD_ID,
    unitId: null,
    objectiveVersionId: null,
    status: 'missing',
    pack: null,
    reason: 'thread_has_no_source_unit',
    submissions: {},
  },
  practiceQuestions: {
    threadId: THREAD_ID,
    learningUnitId: null,
    sourceStatus: 'none',
    reason: 'thread_has_no_source_unit',
    questions: [],
  },
  threads: { threads: [], nextCursor: null },
  workspaceSnapshot: null,
  conversation: null,
  learningContext: { status: 'unavailable', error: { code: null, message: '' } },
  explainer: { status: 'missing', modelAvailable: true },
  sourceReading: null,
  release: {
    learning_unit_id: 'unit-1',
    state: 'learning',
    consecutive_independent_passes: 1,
    is_blind_spot: false,
    conditions: {
      in_session_independent_pass: true,
      cross_day_independent_passes: 0,
      required_cross_day_independent_passes: 2,
    },
  },
  objective: {
    versionId: 'ov-1',
    version: {
      id: 'ov-1',
      objective_id: 'obj-1',
      version_no: 1,
      action_text: '说明分层',
      content_text: '能说出每一层职责',
      condition_json: null,
      criterion_json: null,
      construct_family: 'recall',
      grounding: null,
      freshness: null,
      sealed_at: null,
      created_at: '2026-01-01T00:00:00+00:00',
    },
    evidence: { objectiveVersionId: 'ov-1', records: [] },
    claimProfile: { objectiveVersionId: 'ov-1', coverageStatus: 'unobserved' },
  },
}

function jsonResponse(body: unknown, status = 200) {
  return {
    status,
    contentType: 'application/json',
    text: JSON.stringify(body),
  }
}

describe('study-thread bootstrap session', () => {
  beforeEach(() => {
    sendMock.mockReset()
    resetStudyThreadBootstrapForTests()
    resetThreadReadSeedsForTests()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('coalesces concurrent bundle reads into one bootstrap request', async () => {
    let resolveSend!: (value: ReturnType<typeof jsonResponse>) => void
    sendMock.mockReturnValue(new Promise((resolve) => { resolveSend = resolve }))

    const first = getStudyThreadBundle(THREAD_ID)
    const second = getStudyThreadBundle(THREAD_ID)
    await Promise.resolve()

    expect(sendMock).toHaveBeenCalledTimes(1)
    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: `/api/study-threads/${THREAD_ID}/bootstrap`,
      }),
    )
    resolveSend(jsonResponse(BOOTSTRAP))

    const [a, b] = await Promise.all([first, second])
    expect(a).toBe(b)
    expect(a.thread.revision).toBe(3)
    expect(peekStudyThreadBootstrap(THREAD_ID)?.threadRevision).toBe(3)
  })

  it('normalizes every bootstrap fact and serves later reads from the session cache', async () => {
    sendMock.mockResolvedValue(jsonResponse(BOOTSTRAP))

    const bootstrap = await getStudyThreadBootstrap(THREAD_ID)
    expect(bootstrap.release?.learningUnitId).toBe('unit-1')
    expect(bootstrap.release?.conditions.requiredCrossDayIndependentPasses).toBe(2)
    expect(bootstrap.objective?.version.actionText).toBe('说明分层')
    expect(bootstrap.practicePack.status).toBe('missing')
    expect(bootstrap.sourceReading).toBeNull()
    expect(bootstrap.explainer).toEqual({ status: 'missing', modelAvailable: true })

    const again = await getStudyThreadBundle(THREAD_ID)
    expect(again).toEqual(BUNDLE)
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('replaces the cached snapshot on explicit refresh and coalesces concurrent refreshes', async () => {
    sendMock.mockResolvedValueOnce(jsonResponse(BOOTSTRAP))
    await getStudyThreadBootstrap(THREAD_ID)

    const refreshed = { ...BOOTSTRAP, threadRevision: 4, workspaceRevision: 4 }
    let resolveSend!: (value: ReturnType<typeof jsonResponse>) => void
    sendMock.mockReturnValueOnce(new Promise((resolve) => { resolveSend = resolve }))

    const first = getStudyThreadBootstrap(THREAD_ID, { fresh: true })
    const second = getStudyThreadBootstrap(THREAD_ID, { fresh: true })
    await Promise.resolve()
    expect(sendMock).toHaveBeenCalledTimes(2)
    resolveSend(jsonResponse(refreshed))

    const [a, b] = await Promise.all([first, second])
    expect(a.threadRevision).toBe(4)
    expect(b.threadRevision).toBe(4)
    expect(peekStudyThreadBootstrap(THREAD_ID)?.threadRevision).toBe(4)
  })

  it('does not cache a failed read and retries on the next call', async () => {
    sendMock.mockRejectedValueOnce(new Error('network down'))
    await expect(getStudyThreadBootstrap(THREAD_ID)).rejects.toThrow('network down')
    expect(peekStudyThreadBootstrap(THREAD_ID)).toBeNull()

    sendMock.mockResolvedValueOnce(jsonResponse(BOOTSTRAP))
    const bootstrap = await getStudyThreadBootstrap(THREAD_ID)
    expect(bootstrap.threadRevision).toBe(3)
    expect(sendMock).toHaveBeenCalledTimes(2)
  })

  it('invalidates the cached snapshot after a thread write', async () => {
    sendMock.mockResolvedValueOnce(jsonResponse(BOOTSTRAP))
    await getStudyThreadBootstrap(THREAD_ID)

    sendMock.mockResolvedValueOnce(
      jsonResponse({ status: 'applied', thread: { ...BUNDLE.thread, revision: 4 } }),
    )
    await updateStudyThread(THREAD_ID, {
      idempotencyKey: 'update-1',
      expectedThreadRevision: 3,
      nextAction: '继续',
    })
    expect(peekStudyThreadBootstrap(THREAD_ID)).toBeNull()

    sendMock.mockResolvedValueOnce(jsonResponse({ ...BOOTSTRAP, threadRevision: 4 }))
    const bootstrap = await getStudyThreadBundle(THREAD_ID)
    expect(bootstrap.thread.revision).toBe(3)
    expect(sendMock).toHaveBeenCalledTimes(3)
    expect(sendMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        path: `/api/study-threads/${THREAD_ID}/bootstrap`,
      }),
    )
  })

  it('does not reuse or repopulate an in-flight read invalidated by a write', async () => {
    let resolveStale!: (value: ReturnType<typeof jsonResponse>) => void
    let resolveFresh!: (value: ReturnType<typeof jsonResponse>) => void
    sendMock
      .mockReturnValueOnce(new Promise((resolve) => { resolveStale = resolve }))
      .mockResolvedValueOnce(
        jsonResponse({ status: 'applied', thread: { ...BUNDLE.thread, revision: 4 } }),
      )
      .mockReturnValueOnce(new Promise((resolve) => { resolveFresh = resolve }))

    const stale = getStudyThreadBootstrap(THREAD_ID)
    await Promise.resolve()
    await updateStudyThread(THREAD_ID, {
      idempotencyKey: 'update-while-reading',
      expectedThreadRevision: 3,
      nextAction: '继续',
    })
    expect(peekStudyThreadBootstrap(THREAD_ID)).toBeNull()

    const fresh = getStudyThreadBootstrap(THREAD_ID)
    await Promise.resolve()
    expect(sendMock).toHaveBeenCalledTimes(3)

    resolveStale(jsonResponse(BOOTSTRAP))
    await expect(stale).resolves.toMatchObject({ threadRevision: 3 })
    expect(peekStudyThreadBootstrap(THREAD_ID)).toBeNull()

    resolveFresh(jsonResponse({ ...BOOTSTRAP, threadRevision: 4, workspaceRevision: 4 }))
    await expect(fresh).resolves.toMatchObject({ threadRevision: 4 })
    expect(peekStudyThreadBootstrap(THREAD_ID)?.threadRevision).toBe(4)
  })

  it('keeps a shared read alive when one caller aborts', async () => {
    let resolveSend!: (value: ReturnType<typeof jsonResponse>) => void
    sendMock.mockReturnValue(new Promise((resolve) => { resolveSend = resolve }))

    const controller = new AbortController()
    const aborted = getStudyThreadBootstrap(THREAD_ID, { signal: controller.signal })
    const shared = getStudyThreadBootstrap(THREAD_ID)
    await Promise.resolve()
    expect(sendMock).toHaveBeenCalledTimes(1)

    controller.abort()
    await expect(aborted).rejects.toMatchObject({ name: 'AbortError' })
    expect(sendMock).toHaveBeenCalledTimes(1)

    resolveSend(jsonResponse(BOOTSTRAP))
    await expect(shared).resolves.toMatchObject({ threadRevision: 3 })
    expect(peekStudyThreadBootstrap(THREAD_ID)?.threadRevision).toBe(3)
    expect(sendMock).toHaveBeenCalledTimes(1)
  })

  it('rejects an already-aborted caller without starting a request', async () => {
    const controller = new AbortController()
    controller.abort()
    await expect(
      getStudyThreadBootstrap(THREAD_ID, { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' })
    expect(sendMock).not.toHaveBeenCalled()
  })

  it('expires cached snapshots after the maximum age', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00Z'))
    sendMock.mockResolvedValue(jsonResponse(BOOTSTRAP))
    await getStudyThreadBootstrap(THREAD_ID)
    expect(peekStudyThreadBootstrap(THREAD_ID)).not.toBeNull()

    vi.advanceTimersByTime(STUDY_THREAD_BOOTSTRAP_CACHE_MAX_AGE_MS + 1)
    expect(peekStudyThreadBootstrap(THREAD_ID)).toBeNull()
    await getStudyThreadBootstrap(THREAD_ID)
    expect(sendMock).toHaveBeenCalledTimes(2)
  })

  it('seeds the shell reads it answered so they are not requested twice', async () => {
    const conversation = {
      conversationId: 'conversation-1',
      messages: [],
      nextCursor: 0,
      hasMore: false,
      artifacts: [{ artifactId: 'artifact-1' }],
    }
    sendMock.mockResolvedValue(
      jsonResponse({ ...BOOTSTRAP, threads: { threads: [], nextCursor: null }, conversation }),
    )

    await getStudyThreadBootstrap(THREAD_ID)

    expect(await takeThreadListSeed(20)).toEqual({ threads: [], nextCursor: null })
    await expect(takeConversationTranscriptSeed('conversation-1', 0)).resolves.toMatchObject({
      hasMore: false,
    })
    expect(peekConversationArtifactSeed('conversation-1')).toEqual([{ artifactId: 'artifact-1' }])
  })

  it('bounds the number of cached thread snapshots', async () => {
    sendMock.mockImplementation(async (req) => {
      const id = decodeURIComponent(req.path.split('/')[3] ?? '')
      return jsonResponse({
        ...BOOTSTRAP,
        threadId: id,
        bundle: { ...BUNDLE, thread: { ...BUNDLE.thread, id } },
      })
    })

    for (let index = 0; index <= STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES; index += 1) {
      await getStudyThreadBootstrap(`thread-cache-${index}`)
    }

    expect(peekStudyThreadBootstrap('thread-cache-0')).toBeNull()
    expect(peekStudyThreadBootstrap(`thread-cache-${STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES}`))
      .not.toBeNull()
    expect(sendMock).toHaveBeenCalledTimes(STUDY_THREAD_BOOTSTRAP_CACHE_MAX_ENTRIES + 1)
  })
})
