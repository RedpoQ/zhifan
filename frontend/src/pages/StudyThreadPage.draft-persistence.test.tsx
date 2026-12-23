import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability } from '@/lib/clients/agent'
import { NotesApiError, updateNote } from '@/lib/clients/notes'
import { getReviewSession } from '@/lib/clients/review'
import {
  getPracticePack,
  getStudyThreadBundle,
  type PracticePack,
  type StudyThreadBundle,
  type SubmitPracticePackItemResult,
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


// #1229：出题走会话链（发起 → 轮询 → 读题包）。这些用例断言的是面板行为，所以
// 把编排层接到同一个 `generatePracticePack` mock 上：一次返回即一次已完成的会话。
// 会话语义本身在 `lib/study-thread/practice-pack-generation.test.ts` 里断言。
vi.mock('@/lib/study-thread/practice-pack-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/practice-pack-generation')>()
  const { practicePackGenerationShim } = await import('@/test/practice-pack-session-shim')
  return { ...actual, ...practicePackGenerationShim }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    getStudyThreadBundle: vi.fn(),
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
    submitPracticePackItem: vi.fn(),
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
const getPracticePackMock = vi.mocked(getPracticePack)
const updateNoteMock = vi.mocked(updateNote)
const getReviewSessionMock = vi.mocked(getReviewSession)
const getCapabilityMock = vi.mocked(getAgentCapability)

function makeBundle(options: {
  threadId?: string
  noteId?: string
  title?: string
  body?: string
  revision?: number
  withSource?: boolean
  noteState?: 'ready' | 'missing' | 'deleted'
} = {}): StudyThreadBundle {
  const threadId = options.threadId ?? 'thread-wu1-1'
  const noteId = options.noteId ?? 'note-wu1-1'
  const title = options.title ?? 'WU1 实验课题'
  const body = options.body ?? '服务端原始草稿'
  const revision = options.revision ?? 2
  const note = {
    id: noteId,
    title,
    bodyMarkdown: body,
    revision,
    createdAt: '2026-11-19T00:00:00Z',
    updatedAt: '2026-11-19T00:00:00Z',
    deletedAt: null,
    folderId: null,
  }
  const noteState = options.noteState ?? 'ready'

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
      objectiveVersionId: null,
      createdAt: '2026-11-19T00:00:00Z',
      updatedAt: '2026-11-19T00:00:00Z',
    },
    artifactNoteState:
      noteState === 'missing'
        ? { status: 'missing', note: null }
        : noteState === 'deleted'
          ? { status: 'deleted', note }
          : { status: 'ready', note },
    sourceState: options.withSource
      ? {
          status: 'ready',
          source: { documentId: 'doc-939', learningUnitId: 'unit-939' },
          detail: null,
        }
      : { status: 'none', source: null, detail: null },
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

beforeEach(() => {
  vi.clearAllMocks()
  getBundleMock.mockReset()
  getPracticePackMock.mockReset()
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

/** 等笔记读回来拿到正文编辑器（视图 3 的正文始终可见）。 */
async function openNoteEditor(): Promise<HTMLTextAreaElement> {
  await screen.findByTestId('draft-save-status')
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

  it('ignores an out-of-order stale getStudyThreadBundle response', async () => {
    const firstSlow = deferred<StudyThreadBundle>()
    const secondFast = deferred<StudyThreadBundle>()
    getBundleMock.mockReturnValueOnce(firstSlow.promise).mockReturnValueOnce(secondFast.promise)

    // 换线程是真正会重读 bundle 的用户动作；`?tab=` 不再触发重读（R-11）。
    render(<NavHarness />)
    fireEvent.click(screen.getByRole('link', { name: '前往线程B' }))

    // 第二个请求先回来：线程 B 的 rev.5 笔记
    await act(async () => {
      secondFast.resolve(
        makeBundle({
          threadId: 'thread-wu1-2',
          noteId: 'note-wu1-2',
          revision: 5,
          body: '较新服务端 rev.5 内容',
        }),
      )
    })
    expect(await openNoteEditor()).toHaveValue('较新服务端 rev.5 内容')

    // 已经离开的线程 A 的迟到响应：不得覆盖当前线程的笔记
    await act(async () => {
      firstSlow.resolve(makeBundle({ revision: 2, body: '迟到的旧版 rev.2 内容' }))
    })
    expect(await openNoteEditor()).toHaveValue('较新服务端 rev.5 内容')
    expect(screen.getByText('已自动保存')).toHaveAttribute('title', '已保存 rev.5')
  })
})

const PRACTICE_PACK_939: PracticePack = {
  packId: 'pack-939',
  hint: null,
  items: [
    {
      itemId: 'item-1',
      questionId: 'q-1',
      kind: 'true_false',
      prompt: '第一题题干。',
      options: [
        { key: 'true', label: '正确' },
        { key: 'false', label: '错误' },
      ],
    },
    {
      itemId: 'item-2',
      questionId: 'q-2',
      kind: 'single_choice',
      prompt: '相关性可以直接推导因果性吗？',
      options: [
        { key: 'A', label: '可以' },
        { key: 'B', label: '不可以' },
      ],
    },
    {
      itemId: 'item-3',
      questionId: 'q-3',
      kind: 'single_choice',
      prompt: '第三题题干。',
      options: [
        { key: 'A', label: '甲' },
        { key: 'B', label: '乙' },
      ],
    },
    {
      itemId: 'item-4',
      questionId: 'q-4',
      kind: 'short_answer',
      prompt: '第四题题干。',
      options: [],
    },
  ],
}

const ITEM_TWO_TAKEAWAY_939 = '相关性不等于因果性。'
const ITEM_TWO_PROMPT_939 = PRACTICE_PACK_939.items[1]!.prompt
const ITEM_TWO_ENTRY_939 = `【练习复盘】${ITEM_TWO_PROMPT_939}\n要点：${ITEM_TWO_TAKEAWAY_939}`

function itemTwoResult(takeaway = ITEM_TWO_TAKEAWAY_939): SubmitPracticePackItemResult {
  return {
    status: 'applied',
    itemId: 'item-2',
    questionId: 'q-2',
    unitId: 'unit-939',
    cardId: 'card-2',
    result: 'correct',
    selectedKey: 'B',
    selectedLabel: '不可以',
    selectedKeys: ['B'],
    selectedLabels: ['不可以'],
    correctKey: 'B',
    correctLabel: '不可以',
    correctKeys: ['B'],
    correctLabels: ['不可以'],
    correctExplanation: '观察相关性不能直接推出因果关系。',
    answerText: '',
    expectedAnswer: '',
    judged: true,
    hintUsed: false,
    wrongOrHint: false,
    noteTakeaway: takeaway,
    review: null,
  }
}

function countOccurrences(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

async function openWorkbenchView939(name: '讲解' | '巩固测验' | '坑点笔记') {
  const tab = await screen.findByRole('tab', { name: new RegExp(name) })
  fireEvent.click(tab)
  return tab
}

async function openPractice939(): Promise<HTMLElement> {
  await openWorkbenchView939('巩固测验')
  return screen.findByRole('region', { name: '巩固测验' })
}

async function focusSecondPracticeItem939(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole('button', { name: '跳到第 2 题（回答正确）' }))
  return screen.findByTestId('practice-append-note-item-2')
}

describe('StudyThreadPage practice note dedupe (#939)', () => {
  function setupPracticeWorkspace(options: {
    body?: string
    revision?: number
    noteState?: 'ready' | 'missing' | 'deleted'
    submissions?: Record<string, SubmitPracticePackItemResult>
  } = {}) {
    let serverBody = options.body ?? '我自己的旧段落，别动。'
    let serverRevision = options.revision ?? 2
    const threadId = 'thread-wu1-1'
    const noteId = 'note-wu1-1'
    getBundleMock.mockImplementation(async () =>
      makeBundle({
        body: serverBody,
        revision: serverRevision,
        withSource: true,
        noteState: options.noteState,
      }),
    )
    getPracticePackMock.mockImplementation(async () => ({
      threadId,
      unitId: 'unit-939',
      status: 'ready',
      pack: PRACTICE_PACK_939,
      submissions: options.submissions ?? { 'item-2': itemTwoResult() },
    }))
    updateNoteMock.mockImplementation(async (_id, input) => {
      serverRevision += 1
      serverBody = input.bodyMarkdown ?? ''
      return {
        status: 'applied',
        resourceIds: [noteId],
        revisions: { [noteId]: serverRevision },
        note: makeBundle({ body: serverBody, revision: serverRevision }).artifactNoteState.note!,
      }
    })
    return {
      get serverBody() {
        return serverBody
      },
    }
  }

  it('刷新并在新浏览器会话重开同笔记时仍显示已记入，不再追加第二条', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    const server = setupPracticeWorkspace()
    const first = render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const addButton = await focusSecondPracticeItem939()
    expect(addButton).toHaveTextContent('记入笔记')
    fireEvent.click(addButton)

    await openWorkbenchView939('坑点笔记')
    const editor = await openNoteEditor()
    expect(editor.value).toContain(ITEM_TWO_ENTRY_939)
    expect(countOccurrences(editor.value, ITEM_TWO_ENTRY_939)).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))
    await screen.findByText('已自动保存')
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ITEM_TWO_ENTRY_939)).toBe(1)

    first.unmount()

    // 新浏览器会话：内存 store 与 localStorage 都清空，只保留服务端已保存的笔记。
    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    window.localStorage.clear()
    workbenchViewStore.resetForTests()
    workbenchViewStore.setView('thread-wu1-1', 'quiz')

    render(<NavHarness />)
    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const noted = await focusSecondPracticeItem939()
    expect(noted).toHaveTextContent('已记入 ✓')
    expect(noted).toBeDisabled()
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ITEM_TWO_ENTRY_939)).toBe(1)
  })

  it('连点同一条记入只落一份正文且只产生一次写请求', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    const server = setupPracticeWorkspace()
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const addButton = await focusSecondPracticeItem939()
    act(() => {
      fireEvent.click(addButton)
      fireEvent.click(addButton)
    })

    await openWorkbenchView939('坑点笔记')
    const editor = await openNoteEditor()
    expect(countOccurrences(editor.value, ITEM_TWO_ENTRY_939)).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))
    await screen.findByText('已自动保存')
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ITEM_TWO_ENTRY_939)).toBe(1)
  })

  it('区分草稿已追加、保存失败和保存成功；失败重试不再次追加', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    const server = setupPracticeWorkspace()
    const successSave = updateNoteMock.getMockImplementation()
    updateNoteMock
      .mockRejectedValueOnce(new NotesApiError(undefined, '网络异常（HTTP 503）', 503))
      .mockImplementation(successSave!)
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const addButton = await focusSecondPracticeItem939()
    fireEvent.click(addButton)

    const appended = await screen.findByRole('button', { name: '已记入（待保存）' })
    expect(appended).toBeDisabled()
    expect(appended).toHaveAttribute('data-note-entry-state', 'appended')

    await openWorkbenchView939('坑点笔记')
    const editor = await openNoteEditor()
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('503')
    expect(countOccurrences(editor.value, ITEM_TWO_ENTRY_939)).toBe(1)

    await openPractice939()
    await focusSecondPracticeItem939()
    const failed = await screen.findByRole('button', { name: '已追加 · 保存失败' })
    expect(failed).toBeDisabled()
    expect(failed).toHaveAttribute('data-note-entry-state', 'failed')

    fireEvent.click(screen.getByTestId('practice-retry-note-save-item-2'))
    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(2))
    const saved = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(saved).toBeDisabled()
    expect(saved).toHaveAttribute('data-note-entry-state', 'saved')
    const firstBody = updateNoteMock.mock.calls[0]?.[1].bodyMarkdown ?? ''
    const secondBody = updateNoteMock.mock.calls[1]?.[1].bodyMarkdown ?? ''
    expect(secondBody).toBe(firstBody)
    expect(countOccurrences(secondBody, ITEM_TWO_ENTRY_939)).toBe(1)
    expect(updateNoteMock.mock.calls[1]?.[1].idempotencyKey).toBe(
      updateNoteMock.mock.calls[0]?.[1].idempotencyKey,
    )
    expect(countOccurrences(server.serverBody, ITEM_TWO_ENTRY_939)).toBe(1)
  })

  it('用户主动删除该条并保存后允许重新记入，其它用户段落保持编辑后的内容', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    setupPracticeWorkspace({ body: '用户自己的段落：保留我。' })
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    fireEvent.click(await focusSecondPracticeItem939())

    await openWorkbenchView939('坑点笔记')
    const editor = await openNoteEditor()
    expect(countOccurrences(editor.value, ITEM_TWO_ENTRY_939)).toBe(1)
    const edited = editor.value.replace('保留我。', '保留我（已编辑）。')
    fireEvent.change(editor, { target: { value: edited } })

    fireEvent.click(screen.getByTestId('pitfall-remove-1'))
    expect(editor.value).not.toContain(ITEM_TWO_ENTRY_939)
    expect(editor.value).toContain('用户自己的段落：保留我（已编辑）。')
    fireEvent.click(screen.getByRole('button', { name: '立即保存' }))
    await screen.findByText('已自动保存')

    await openPractice939()
    const reAdd = await focusSecondPracticeItem939()
    expect(reAdd).toHaveTextContent('记入笔记')
    expect(reAdd).toBeEnabled()
    fireEvent.click(reAdd)

    await openWorkbenchView939('坑点笔记')
    const afterReAdd = await openNoteEditor()
    expect(afterReAdd.value).toContain('用户自己的段落：保留我（已编辑）。')
    expect(countOccurrences(afterReAdd.value, ITEM_TWO_ENTRY_939)).toBe(1)
  })

  it('相似题干但不同要点不误判为已记入', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    setupPracticeWorkspace({
      body: `另一段用户笔记。\n\n- ${ITEM_TWO_ENTRY_939}`,
      submissions: { 'item-2': itemTwoResult('同题干但完全不同的要点。') },
    })
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const addButton = await focusSecondPracticeItem939()
    expect(addButton).toHaveTextContent('记入笔记')
    expect(addButton).toBeEnabled()
  })

  it('历史重复正文不自动清理，且仍按已记入处理', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    setupPracticeWorkspace({
      body: `${ITEM_TWO_ENTRY_939}\n\n${ITEM_TWO_ENTRY_939}`,
    })
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const noted = await focusSecondPracticeItem939()
    expect(noted).toHaveTextContent('已记入 ✓')
    expect(noted).toBeDisabled()
    expect(updateNoteMock).not.toHaveBeenCalled()

    await openWorkbenchView939('坑点笔记')
    const editor = await openNoteEditor()
    expect(countOccurrences(editor.value, ITEM_TWO_ENTRY_939)).toBe(2)
  })

  it('笔记不可用时不显示成功也不发起写入', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    setupPracticeWorkspace({ noteState: 'missing' })
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    const addButton = await focusSecondPracticeItem939()
    expect(addButton).toHaveAttribute('data-note-entry-state', 'unavailable')
    expect(addButton).toBeDisabled()
    expect(addButton).not.toHaveTextContent('已记入')
    expect(updateNoteMock).not.toHaveBeenCalled()
  })

  it('换线程与笔记后不沿用其它笔记的记入状态', async () => {
    workbenchViewStore.setView('thread-wu1-1', 'quiz')
    workbenchViewStore.setView('thread-wu1-2', 'quiz')
    getBundleMock.mockImplementation(async (id) =>
      makeBundle({
        threadId: id,
        noteId: id === 'thread-wu1-2' ? 'note-b' : 'note-a',
        body: id === 'thread-wu1-2' ? '线程B的独立正文。' : ITEM_TWO_ENTRY_939,
        withSource: true,
      }),
    )
    getPracticePackMock.mockImplementation(async (id) => ({
      threadId: id,
      unitId: 'unit-939',
      status: 'ready',
      pack: PRACTICE_PACK_939,
      submissions: { 'item-2': itemTwoResult() },
    }))
    render(<NavHarness />)

    await screen.findByRole('tab', { name: /巩固测验/ })
    await openPractice939()
    expect(await focusSecondPracticeItem939()).toHaveTextContent('已记入 ✓')

    fireEvent.click(screen.getByRole('link', { name: '前往线程B' }))
    await waitFor(() =>
      expect(getBundleMock).toHaveBeenCalledWith('thread-wu1-2'),
    )
    await screen.findByRole('region', { name: '巩固测验' })
    const threadB = await focusSecondPracticeItem939()
    expect(threadB).toHaveTextContent('记入笔记')
    expect(threadB).toBeEnabled()

    fireEvent.click(screen.getByRole('link', { name: '回到线程A' }))
    await screen.findByRole('region', { name: '巩固测验' })
    expect(await focusSecondPracticeItem939()).toHaveTextContent('已记入 ✓')
  })
})
