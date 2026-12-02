/**
 * 「先找后建」是单元 → 学习线程的唯一创建规则（Issue #288 P3）。
 *
 * 学习地图的「开始学习」与工作台内的知识导图都调用 `findOrCreateUnitThread`，
 * 所以这里断言的是共用的语义：同单元已有线程就重开，绝不再建第二个。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  createStudyThread,
  listStudyThreads,
  notifyStudyThreadsChanged,
  type StudyThreadBundle,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { findOrCreateUnitThread } from './open-unit-thread'

vi.mock('@/lib/clients/study-threads', () => ({
  createStudyThread: vi.fn(),
  listStudyThreads: vi.fn(),
  nextIdempotencyKey: vi.fn(() => 'open-unit-1'),
  notifyStudyThreadsChanged: vi.fn(),
}))

const UNIT = {
  id: 'lu-1',
  documentId: 'doc-1',
  title: '一、分层模型',
  summary: '摘要',
}

function threadSummary(overrides: Partial<StudyThreadSummary> = {}): StudyThreadSummary {
  return {
    id: 'thread-1',
    title: '一、分层模型',
    problemStatement: '摘要',
    checkpointSummary: null,
    nextAction: null,
    revision: 1,
    sourceRef: { documentId: 'doc-1', learningUnitId: 'lu-1' },
    noteId: null,
    conversationId: null,
    reviewSessionId: null,
    objectiveVersionId: null,
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z',
    schedule: null,
    ...overrides,
  }
}

function createdBundle(threadId: string): StudyThreadBundle {
  const thread = threadSummary({ id: threadId })
  return {
    thread,
    artifactNoteState: { status: 'missing', note: null },
    sourceState: { status: 'ready', source: thread.sourceRef, detail: null },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  }
}

const signal = new AbortController().signal

beforeEach(() => {
  vi.clearAllMocks()
})

describe('findOrCreateUnitThread', () => {
  it('creates the thread with the unit sourceRef when the unit has none', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
    vi.mocked(createStudyThread).mockResolvedValue({
      status: 'applied',
      bundle: createdBundle('thread-new'),
    })

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-new')

    expect(createStudyThread).toHaveBeenCalledTimes(1)
    expect(createStudyThread).toHaveBeenCalledWith({
      idempotencyKey: 'open-unit-1',
      title: '一、分层模型',
      problemStatement: '摘要',
      sourceRef: { documentId: 'doc-1', learningUnitId: 'lu-1' },
    })
    expect(notifyStudyThreadsChanged).toHaveBeenCalledTimes(1)
  })

  it('reopens the existing thread instead of creating a second one', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [threadSummary({ id: 'thread-existing' })],
      nextCursor: null,
    })

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-existing')

    expect(createStudyThread).not.toHaveBeenCalled()
    expect(notifyStudyThreadsChanged).not.toHaveBeenCalled()
  })

  it('does not reuse a thread of the same unit id from another document', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [
        threadSummary({
          id: 'thread-other-doc',
          sourceRef: { documentId: 'doc-2', learningUnitId: 'lu-1' },
        }),
      ],
      nextCursor: null,
    })
    vi.mocked(createStudyThread).mockResolvedValue({
      status: 'applied',
      bundle: createdBundle('thread-new'),
    })

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-new')
    expect(createStudyThread).toHaveBeenCalledTimes(1)
  })

  it('finds the thread on a later list page', async () => {
    vi.mocked(listStudyThreads)
      .mockResolvedValueOnce({
        threads: [
          threadSummary({
            id: 'thread-2',
            sourceRef: { documentId: 'doc-2', learningUnitId: 'lu-2' },
          }),
        ],
        nextCursor: 'page-2',
      })
      .mockResolvedValueOnce({ threads: [threadSummary({ id: 'thread-9' })], nextCursor: null })

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-9')
    expect(listStudyThreads).toHaveBeenCalledTimes(2)
    expect(createStudyThread).not.toHaveBeenCalled()
  })
})
