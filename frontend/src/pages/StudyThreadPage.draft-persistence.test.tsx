import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability } from '@/lib/clients/agent'
import { NotesApiError, updateNote } from '@/lib/clients/notes'
import { getReviewSession } from '@/lib/clients/review'
import {
  getStudyThreadBundle,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import {
  STUDY_THREAD_DRAFT_KEY_PREFIX,
  studyThreadDraftStore,
  type PersistedDraftEntry,
} from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { StudyThreadPage } from './StudyThreadPage'

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadBundle: vi.fn(),
  }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return {
    ...actual,
    updateNote: vi.fn(),
    createNote: vi.fn(),
  }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return {
    ...actual,
    getReviewSession: vi.fn(),
  }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    getAgentCapability: vi.fn(),
  }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const updateNoteMock = vi.mocked(updateNote)
const getReviewSessionMock = vi.mocked(getReviewSession)
const getCapabilityMock = vi.mocked(getAgentCapability)

function makeBundle(options: {
  threadId?: string
  noteId?: string
  title?: string
  body?: string
  revision?: number
} = {}): StudyThreadBundle {
  const threadId = options.threadId ?? 'thread-wu1-1'
  const noteId = options.noteId ?? 'note-wu1-1'
  const title = options.title ?? 'WU1 实验课题'
  const body = options.body ?? '服务端原始草稿'
  const revision = options.revision ?? 2

  return {
    thread: {
      id: threadId,
      title,
      problemStatement: '验证快速切换与重启后草稿零丢失',
      checkpointSummary: null,
      nextAction: null,
      revision: 1,
      sourceRef: null,
      noteId,
      conversationId: `conv-${threadId}`,
      reviewSessionId: `rev-${threadId}`,
      createdAt: '2026-11-19T00:00:00Z',
      updatedAt: '2026-11-19T00:00:00Z',
    },
    artifactNoteState: {
      status: 'ready',
      note: {
        id: noteId,
        title,
        bodyMarkdown: body,
        revision,
        createdAt: '2026-11-19T00:00:00Z',
        updatedAt: '2026-11-19T00:00:00Z',
        deletedAt: null,
        folderId: null,
      },
    },
    sourceState: { status: 'none', source: null, detail: null },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function NavHarness({ initialEntries = ['/threads/thread-wu1-1'] }: { initialEntries?: string[] }) {
  return (
    <MemoryRouter initialEntries={initialEntries}>
      <nav aria-label="测试导航">
        <Link to="/upload">前往资料库</Link>
        <Link to="/threads/thread-wu1-1">回到线程A</Link>
        <Link to="/threads/thread-wu1-2">前往线程B</Link>
      </nav>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        <Route path="/upload" element={<div>资料库占位页</div>} />
      </Routes>
    </MemoryRouter>
  )
}

function TriggerSecondBundleLoad() {
  const navigate = useNavigate()
  return (
    <div>
      <button type="button" onClick={() => navigate('/threads/thread-wu1-1?tab=draft')}>
        再次触发加载
      </button>
      <StudyThreadPage />
    </div>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getBundleMock.mockReset()
  updateNoteMock.mockReset()
  getReviewSessionMock.mockReset()
  getCapabilityMock.mockReset()
  window.localStorage.clear()
  agentSession.reset()
  threadWorkbenchBridge.resetForTests()
  workbenchViewStore.resetForTests()
  studyThreadDraftStore.resetForTests()
  paneContentStore.resetForTests()
  // 本文件测的是草稿持久化，不是视图切换：把两个用例线程的视图预置成「坑点笔记」，
  // 让正文编辑区直接可见。视图存储仍是唯一所有者（这里只调它的写入口）。
  workbenchViewStore.setView('thread-wu1-1', 'pitfall')
  workbenchViewStore.setView('thread-wu1-2', 'pitfall')
  vi.spyOn(agentSession, 'bindStudyThread').mockResolvedValue()
  getCapabilityMock.mockResolvedValue({
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    activeProviderId: 'p1',
    selectionReady: true,
  })
  getReviewSessionMock.mockResolvedValue({
    id: 'rev-1',
    scopeKind: 'note',
    scope: { noteId: 'note-wu1-1' },
    state: 'active',
    revision: 1,
    activityId: null,
    title: null,
    createdAt: '2026-11-19T00:00:00Z',
    updatedAt: '2026-11-19T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: { prompts: [], hints: [], responses: [], teachingSegments: [] },
  })
})

afterEach(() => {
  vi.useRealTimers()
  studyThreadDraftStore.resetForTests()
})

/** 视图 3 的正文编辑器在有条目时默认收起：等笔记读回来后再按需展开它。 */
async function openNoteEditor(): Promise<HTMLTextAreaElement> {
  await screen.findByTestId('draft-save-status')
  const existing = screen.queryByLabelText('坑点笔记正文') as HTMLTextAreaElement | null
  if (existing) return existing
  const toggle = screen.queryByTestId('pitfall-editor-toggle')
  if (toggle) fireEvent.click(toggle)
  return (await screen.findByLabelText('坑点笔记正文')) as HTMLTextAreaElement
}

describe('StudyThreadPage draft persistence & recovery', () => {
  it('flushes dirty edits immediately on rapid navigation away and preserves text on return', async () => {
    const initial = makeBundle({ revision: 2, body: '原始正文' })
    const saved = makeBundle({ revision: 3, body: '原始正文 + 极速切页前输入的结尾' })
    getBundleMock.mockResolvedValueOnce(initial).mockResolvedValueOnce(saved)
    updateNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: ['note-wu1-1'],
      revisions: { 'note-wu1-1': 3 },
      note: saved.artifactNoteState.note!,
    })

    render(<NavHarness />)
    const textarea = await openNoteEditor()

    fireEvent.change(textarea, { target: { value: '原始正文 + 极速切页前输入的结尾' } })
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).not.toBeNull()

    // Navigate within milliseconds (well inside 900ms debounce)
    fireEvent.click(screen.getByRole('link', { name: '前往资料库' }))
    expect(await screen.findByText('资料库占位页')).toBeInTheDocument()

    await waitFor(() => {
      expect(updateNoteMock).toHaveBeenCalledTimes(1)
      expect(updateNoteMock).toHaveBeenCalledWith(
        'note-wu1-1',
        expect.objectContaining({
          expectedRevision: 2,
          bodyMarkdown: '原始正文 + 极速切页前输入的结尾',
        }),
      )
    })

    // Return to thread -> updated content is shown and localStorage cleared
    fireEvent.click(screen.getByRole('link', { name: '回到线程A' }))
    expect(await openNoteEditor()).toHaveValue('原始正文 + 极速切页前输入的结尾')
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).toBeNull()
  })

  it('isolates rapid switching between thread A and thread B even when A PUT resolves late', async () => {
    const bundleA = makeBundle({
      threadId: 'thread-wu1-1',
      noteId: 'note-a',
      title: '线程 A',
      body: 'A 初稿',
      revision: 2,
    })
    const bundleB = makeBundle({
      threadId: 'thread-wu1-2',
      noteId: 'note-b',
      title: '线程 B',
      body: 'B 独立正文',
      revision: 4,
    })
    getBundleMock.mockImplementation(async (id) => (id === 'thread-wu1-2' ? bundleB : bundleA))

    const putA = deferred<Awaited<ReturnType<typeof updateNote>>>()
    updateNoteMock.mockReturnValueOnce(putA.promise)

    render(<NavHarness />)
    const areaA = await openNoteEditor()
    fireEvent.change(areaA, { target: { value: 'A 刚修改的一段' } })

    fireEvent.click(screen.getByRole('link', { name: '前往线程B' }))
    expect(await openNoteEditor()).toHaveValue('B 独立正文')

    expect(updateNoteMock).toHaveBeenCalledWith(
      'note-a',
      expect.objectContaining({ bodyMarkdown: 'A 刚修改的一段', expectedRevision: 2 }),
    )

    await act(async () => {
      putA.resolve({
        status: 'applied',
        resourceIds: ['note-a'],
        revisions: { 'note-a': 3 },
        note: {
          ...bundleA.artifactNoteState.note!,
          bodyMarkdown: 'A 刚修改的一段',
          revision: 3,
        },
      })
      await Promise.resolve()
    })

    // Thread B remains untouched
    expect(await openNoteEditor()).toHaveValue('B 独立正文')
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-a`)).toBeNull()
  })

  it('drains edits typed while an earlier PUT is in-flight sequentially onto the next revision', async () => {
    const initial = makeBundle({ revision: 2, body: '起步' })
    getBundleMock.mockResolvedValue(initial)

    const put1 = deferred<Awaited<ReturnType<typeof updateNote>>>()
    const put2 = deferred<Awaited<ReturnType<typeof updateNote>>>()
    updateNoteMock.mockReturnValueOnce(put1.promise).mockReturnValueOnce(put2.promise)

    render(<NavHarness />)
    const area = await openNoteEditor()

    fireEvent.change(area, { target: { value: '第一次保存稿' } })
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))

    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(updateNoteMock.mock.calls[0]?.[1]).toMatchObject({
      expectedRevision: 2,
      bodyMarkdown: '第一次保存稿',
    })
    expect(screen.getByText('保存中…')).toBeInTheDocument()

    // Continue typing while PUT #1 is in-flight, then immediately navigate away
    fireEvent.change(area, { target: { value: '在途继续输入的第二版' } })
    expect(
      JSON.parse(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)!),
    ).toMatchObject({
      body: '在途继续输入的第二版',
      baseRevision: 2,
    })

    // Still only 1 PUT in-flight (strictly serialized)
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('link', { name: '前往资料库' }))
    expect(await screen.findByText('资料库占位页')).toBeInTheDocument()
    expect(updateNoteMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      put1.resolve({
        status: 'applied',
        resourceIds: ['note-wu1-1'],
        revisions: { 'note-wu1-1': 3 },
        note: { ...initial.artifactNoteState.note!, bodyMarkdown: '第一次保存稿', revision: 3 },
      })
    })

    await waitFor(() => {
      expect(updateNoteMock).toHaveBeenCalledTimes(2)
      expect(updateNoteMock.mock.calls[1]?.[1]).toMatchObject({
        expectedRevision: 3,
        bodyMarkdown: '在途继续输入的第二版',
      })
    })

    await act(async () => {
      put2.resolve({
        status: 'applied',
        resourceIds: ['note-wu1-1'],
        revisions: { 'note-wu1-1': 4 },
        note: {
          ...initial.artifactNoteState.note!,
          bodyMarkdown: '在途继续输入的第二版',
          revision: 4,
        },
      })
    })

    await waitFor(() => {
      expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).toBeNull()
    })
    expect(studyThreadDraftStore.getSnapshot('note-wu1-1')).toMatchObject({
      revision: 4,
      dirty: false,
      body: '在途继续输入的第二版',
    })
  })

  it('preserves draft on save failure and reuses the same idempotencyKey when user clicks 重试保存', async () => {
    const initial = makeBundle({ revision: 2, body: '旧稿' })
    getBundleMock.mockResolvedValue(initial)
    updateNoteMock
      .mockRejectedValueOnce(new NotesApiError(undefined, '网络异常（HTTP 503）', 503))
      .mockResolvedValueOnce({
        status: 'already_applied',
        resourceIds: ['note-wu1-1'],
        revisions: { 'note-wu1-1': 3 },
        note: { ...initial.artifactNoteState.note!, bodyMarkdown: '断网期间写下的草稿', revision: 3 },
      })

    render(<NavHarness />)
    const area = await openNoteEditor()
    fireEvent.change(area, { target: { value: '断网期间写下的草稿' } })
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('503')
    expect(area).toHaveValue('断网期间写下的草稿')
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).not.toBeNull()
    const failedKey = updateNoteMock.mock.calls[0]?.[1].idempotencyKey

    fireEvent.click(screen.getByRole('button', { name: '重试保存' }))
    await waitFor(() => {
      expect(updateNoteMock).toHaveBeenCalledTimes(2)
      expect(updateNoteMock.mock.calls[1]?.[1].idempotencyKey).toBe(failedKey)
    })
    expect(await screen.findByText('已自动保存')).toHaveAttribute('title', '已保存 rev.3')
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).toBeNull()
  })

  it('recovers persisted local draft after simulated restart (same revision auto-sync vs diverged conflict choices)', async () => {
    // Part 1: same baseRevision on restart -> restores immediately & auto-syncs with persisted key
    window.localStorage.setItem(
      `${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`,
      JSON.stringify({
        version: 1,
        threadId: 'thread-wu1-1',
        noteId: 'note-wu1-1',
        title: 'WU1 实验课题',
        body: '关闭窗口前留在 localStorage 的正文',
        baseRevision: 2,
        pendingIdempotencyKey: 'restart-idem-key-1',
        updatedAt: Date.now(),
      } satisfies PersistedDraftEntry),
    )
    const serverBundle = makeBundle({ revision: 2, body: '服务端旧内容' })
    getBundleMock.mockResolvedValue(serverBundle)
    updateNoteMock.mockResolvedValueOnce({
      status: 'applied',
      resourceIds: ['note-wu1-1'],
      revisions: { 'note-wu1-1': 3 },
      note: {
        ...serverBundle.artifactNoteState.note!,
        bodyMarkdown: '关闭窗口前留在 localStorage 的正文',
        revision: 3,
      },
    })

    const view1 = render(<NavHarness />)
    expect(await openNoteEditor()).toHaveValue('关闭窗口前留在 localStorage 的正文')
    await waitFor(() => {
      expect(updateNoteMock).toHaveBeenCalledWith('note-wu1-1', {
        expectedRevision: 2,
        idempotencyKey: 'restart-idem-key-1',
        title: 'WU1 实验课题',
        bodyMarkdown: '关闭窗口前留在 localStorage 的正文',
      })
    })
    expect(await screen.findByText('已自动保存')).toHaveAttribute('title', '已保存 rev.3')
    view1.unmount()

    // Part 2: diverged revision on restart -> shows conflict alert, NEVER overwrites until user chooses
    vi.clearAllMocks()
    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    window.localStorage.setItem(
      `${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`,
      JSON.stringify({
        version: 1,
        threadId: 'thread-wu1-1',
        noteId: 'note-wu1-1',
        title: 'WU1 实验课题',
        body: '离线分叉后的本地稿件',
        baseRevision: 2,
        pendingIdempotencyKey: 'restart-idem-key-2',
        updatedAt: Date.now(),
      } satisfies PersistedDraftEntry),
    )
    const divergedBundle = makeBundle({ revision: 5, body: '别处已保存 rev.5 正文' })
    getBundleMock.mockResolvedValue(divergedBundle)
    updateNoteMock.mockResolvedValueOnce({
      status: 'applied',
      resourceIds: ['note-wu1-1'],
      revisions: { 'note-wu1-1': 6 },
      note: {
        ...divergedBundle.artifactNoteState.note!,
        bodyMarkdown: '离线分叉后的本地稿件',
        revision: 6,
      },
    })

    const view2 = render(<NavHarness />)
    expect(await openNoteEditor()).toHaveValue('离线分叉后的本地稿件')
    expect(await screen.findByRole('alert')).toHaveTextContent('rev.5')
    expect(updateNoteMock).not.toHaveBeenCalled()

    // Explicit overwrite saves based on rev.5 -> rev.6
    fireEvent.click(screen.getByRole('button', { name: '用当前笔记保存为新版本' }))
    await waitFor(() => {
      expect(updateNoteMock).toHaveBeenCalledWith(
        'note-wu1-1',
        expect.objectContaining({
          expectedRevision: 5,
          bodyMarkdown: '离线分叉后的本地稿件',
        }),
      )
    })
    expect(await screen.findByText('已自动保存')).toHaveAttribute('title', '已保存 rev.6')
    view2.unmount()

    // Part 3: explicit reload discards local conflict draft & restores server text
    vi.clearAllMocks()
    studyThreadDraftStore.resetForTests()
    window.localStorage.setItem(
      `${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`,
      JSON.stringify({
        version: 1,
        threadId: 'thread-wu1-1',
        noteId: 'note-wu1-1',
        title: 'WU1 实验课题',
        body: '准备放弃的冲突本地稿',
        baseRevision: 2,
        pendingIdempotencyKey: 'restart-idem-key-3',
        updatedAt: Date.now(),
      } satisfies PersistedDraftEntry),
    )
    getBundleMock.mockResolvedValue(divergedBundle)

    render(<NavHarness />)
    expect(await openNoteEditor()).toHaveValue('准备放弃的冲突本地稿')
    fireEvent.click(screen.getByRole('button', { name: '重新载入最新笔记' }))
    expect(await openNoteEditor()).toHaveValue('别处已保存 rev.5 正文')
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}note-wu1-1`)).toBeNull()
  })

  it('ignores out-of-order stale getStudyThreadBundle responses', async () => {
    const firstSlow = deferred<StudyThreadBundle>()
    const secondFast = deferred<StudyThreadBundle>()
    getBundleMock.mockReturnValueOnce(firstSlow.promise).mockReturnValueOnce(secondFast.promise)

    render(
      <MemoryRouter initialEntries={['/threads/thread-wu1-1']}>
        <Routes>
          <Route path="/threads/:threadId" element={<TriggerSecondBundleLoad />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: '再次触发加载' }))

    // Second request resolves first with fresher revision 5
    await act(async () => {
      secondFast.resolve(makeBundle({ revision: 5, body: '较新服务端 rev.5 内容' }))
    })
    expect(await openNoteEditor()).toHaveValue('较新服务端 rev.5 内容')

    // First stale request resolves late with revision 2 -> must NOT overwrite UI
    await act(async () => {
      firstSlow.resolve(makeBundle({ revision: 2, body: '迟到的旧版 rev.2 内容' }))
    })
    expect(await openNoteEditor()).toHaveValue('较新服务端 rev.5 内容')
    expect(screen.getByText('已自动保存')).toHaveAttribute('title', '已保存 rev.5')
  })
})
