/**
 * 「一个资料单元只有一条学习线程」是服务端裁决的（Issue #389）。
 *
 * 学习地图的「开始学习」与工作台内的知识导图都调用 `findOrCreateUnitThread`，
 * 所以这里断言的是共用的语义：普通打开只发一次请求，落到服务端给出的那条线程；
 * 重复打开不会再建第二条，也不会把「复用」当成新建去通知线程列表刷新。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  notifyStudyThreadsChanged,
  openUnitThread,
  type OpenUnitThreadResult,
  type StudyThreadBundle,
  type StudyThreadSummary,
} from '@/lib/clients/study-threads'
import { findOrCreateUnitThread } from './open-unit-thread'

vi.mock('@/lib/clients/study-threads', () => ({
  nextIdempotencyKey: vi.fn(() => 'open-unit-1'),
  notifyStudyThreadsChanged: vi.fn(),
  openUnitThread: vi.fn(),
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

function opened(threadId: string, status: OpenUnitThreadResult['status']): OpenUnitThreadResult {
  const thread = threadSummary({ id: threadId })
  const bundle: StudyThreadBundle = {
    thread,
    artifactNoteState: { status: 'missing', note: null },
    sourceState: { status: 'ready', source: thread.sourceRef, detail: null },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  }
  return { status, bundle }
}

const signal = new AbortController().signal

beforeEach(() => {
  vi.clearAllMocks()
})

describe('findOrCreateUnitThread', () => {
  it('asks the server to open the unit instead of listing threads first', async () => {
    vi.mocked(openUnitThread).mockResolvedValue(opened('thread-new', 'applied'))

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-new')

    expect(openUnitThread).toHaveBeenCalledTimes(1)
    expect(openUnitThread).toHaveBeenCalledWith(
      {
        idempotencyKey: 'open-unit-1',
        title: '一、分层模型',
        problemStatement: '摘要',
        sourceRef: { documentId: 'doc-1', learningUnitId: 'lu-1' },
      },
      signal,
    )
    expect(notifyStudyThreadsChanged).toHaveBeenCalledTimes(1)
  })

  it('reopens the thread the server already had without announcing a new one', async () => {
    vi.mocked(openUnitThread).mockResolvedValue(opened('thread-existing', 'reused'))

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-existing')

    expect(openUnitThread).toHaveBeenCalledTimes(1)
    expect(notifyStudyThreadsChanged).not.toHaveBeenCalled()
  })

  it('does not announce a new thread when the server replays the same command', async () => {
    vi.mocked(openUnitThread).mockResolvedValue(opened('thread-replayed', 'already_applied'))

    await expect(findOrCreateUnitThread(UNIT, signal)).resolves.toBe('thread-replayed')

    expect(notifyStudyThreadsChanged).not.toHaveBeenCalled()
  })

  it('sends the document so two documents sharing a unit label stay apart', async () => {
    vi.mocked(openUnitThread).mockResolvedValue(opened('thread-other-doc', 'applied'))

    await findOrCreateUnitThread({ ...UNIT, documentId: 'doc-2' }, signal)

    expect(vi.mocked(openUnitThread).mock.calls[0][0].sourceRef).toEqual({
      documentId: 'doc-2',
      learningUnitId: 'lu-1',
    })
  })

  it('lets two concurrent opens converge on the thread the server returns', async () => {
    const gate: { release?: () => void } = {}
    const released = new Promise<void>((resolve) => {
      gate.release = resolve
    })
    vi.mocked(openUnitThread).mockImplementation(async () => {
      // Both calls are in flight before either answer arrives, which is what two
      // browser tabs clicking 「开始学习」 at the same moment look like.
      await released
      return opened('thread-shared', 'reused')
    })

    const first = findOrCreateUnitThread(UNIT, signal)
    const second = findOrCreateUnitThread(UNIT, signal)
    gate.release?.()

    await expect(Promise.all([first, second])).resolves.toEqual([
      'thread-shared',
      'thread-shared',
    ])
    expect(openUnitThread).toHaveBeenCalledTimes(2)
    expect(notifyStudyThreadsChanged).not.toHaveBeenCalled()
  })

  it('surfaces a failed open instead of pretending a thread exists', async () => {
    vi.mocked(openUnitThread).mockRejectedValue(new Error('读取学习线程失败'))

    await expect(findOrCreateUnitThread(UNIT, signal)).rejects.toThrow('读取学习线程失败')
    expect(notifyStudyThreadsChanged).not.toHaveBeenCalled()
  })
})
