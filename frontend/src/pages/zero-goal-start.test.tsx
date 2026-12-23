/**
 * #696 零 Goal 学习入口的整条用户路径回归：
 *
 *   `/` 输入一句话 → 创建线程（请求里没有任何 Goal / 资料绑定）→ 落在这个零目标线程
 *   → 写坑点草稿 → 模拟刷新 → 草稿仍在编辑器里并重新同步到服务端。
 *
 * 为什么单独一份：`TodayDeskPage.test.tsx` 只断言「建线程 + 跳转」，
 * `StudyThreadPage.draft-persistence.test.tsx` 只断言线程页内部的草稿恢复，两者都从
 * mock 好的中间状态开始。这条路径的失败方式是「串联处」断掉：首页多带一个 Goal 字段、
 * 或落地页不再是刚建的线程、或刷新后草稿只剩 localStorage 而没有写回编辑器。分开的
 * 两个文件都不会红。这里从一个真实起点走到刷新恢复之后，作为 #696 的回归证据。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { generateLearningUnits, getUnitsPolicy, uploadDocument } from '@/lib/api'
import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability } from '@/lib/clients/agent'
import { createNote, updateNote } from '@/lib/clients/notes'
import { getStudySelection, getTodayReviews } from '@/lib/clients/release'
import { getReviewSession, listReviewSessions, listTodayChecks } from '@/lib/clients/review'
import {
  compressStudyThreadTitle,
  createStudyThread,
  getStudyThreadBundle,
  listStudyThreads,
  type CreateStudyThreadResult,
  type StudyThreadBundle,
} from '@/lib/clients/study-threads'
import { STUDY_THREAD_DRAFT_KEY_PREFIX, studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { StudyThreadPage } from './StudyThreadPage'
import { TodayDeskPage } from './TodayDeskPage'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadDocument: vi.fn(),
    getDocumentById: vi.fn(),
    generateLearningUnits: vi.fn(),
    getUnitsPolicy: vi.fn(),
  }
})

vi.mock('@/lib/clients/release', () => ({
  getTodayReviews: vi.fn(),
  getStudySelection: vi.fn(),
}))

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return { ...actual, listReviewSessions: vi.fn(), listTodayChecks: vi.fn(), getReviewSession: vi.fn() }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    listStudyThreads: vi.fn(),
    compressStudyThreadTitle: vi.fn(),
    createStudyThread: vi.fn(),
    getStudyThreadBundle: vi.fn(),
  }
})

vi.mock('@/lib/clients/notes', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/notes')>()
  return { ...actual, updateNote: vi.fn(), createNote: vi.fn() }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, getAgentCapability: vi.fn() }
})

const compressTitleMock = vi.mocked(compressStudyThreadTitle)
const createThreadMock = vi.mocked(createStudyThread)
const listThreadsMock = vi.mocked(listStudyThreads)
const getBundleMock = vi.mocked(getStudyThreadBundle)
const listReviewsMock = vi.mocked(listReviewSessions)
const listChecksMock = vi.mocked(listTodayChecks)
const getTodayReviewsMock = vi.mocked(getTodayReviews)
const getStudySelectionMock = vi.mocked(getStudySelection)
const getReviewSessionMock = vi.mocked(getReviewSession)
const updateNoteMock = vi.mocked(updateNote)
const createNoteMock = vi.mocked(createNote)
const getCapabilityMock = vi.mocked(getAgentCapability)
const getUnitsPolicyMock = vi.mocked(getUnitsPolicy)
const uploadDocumentMock = vi.mocked(uploadDocument)
const generateUnitsMock = vi.mocked(generateLearningUnits)

const THREAD_ID = 'thread-zero-goal-1'
const NOTE_ID = 'note-zero-goal-1'
const SENTENCE = '为什么梯度下降会震荡？'
const DRAFT = '震荡的原因：步长与曲率不匹配，靠近最优点时来回跨过谷底。'

/**
 * 零目标线程的 bundle：`sourceRef: null`（没有资料）、`objectiveVersionId: null`
 * （没有能力目标）——这正是 #696 要保证能直接开始的那种线程。
 */
function makeZeroGoalBundle(options: { body?: string; revision?: number } = {}): StudyThreadBundle {
  const body = options.body ?? ''
  const revision = options.revision ?? 1
  return {
    thread: {
      id: THREAD_ID,
      title: SENTENCE,
      problemStatement: SENTENCE,
      checkpointSummary: null,
      nextAction: null,
      revision: 1,
      sourceRef: null,
      noteId: NOTE_ID,
      conversationId: 'conversation-zero-goal-1',
      reviewSessionId: null,
      objectiveVersionId: null,
      createdAt: '2026-12-12T00:00:00Z',
      updatedAt: '2026-12-12T00:00:00Z',
    },
    artifactNoteState: {
      status: 'ready',
      note: {
        id: NOTE_ID,
        title: SENTENCE,
        bodyMarkdown: body,
        revision,
        createdAt: '2026-12-12T00:00:00Z',
        updatedAt: '2026-12-12T00:00:00Z',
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

function makeCreateResult(): CreateStudyThreadResult {
  return { status: 'applied', bundle: makeZeroGoalBundle() }
}

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="route-probe">{`${loc.pathname}${loc.search}`}</output>
}

function renderHarness(initialEntries: string[] = ['/']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <LocationProbe />
      <Routes>
        <Route path="/" element={<TodayDeskPage />} />
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
        <Route path="/goals" element={<p>目标页</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  agentSession.reset()
  threadWorkbenchBridge.resetForTests()
  workbenchViewStore.resetForTests()
  studyThreadDraftStore.resetForTests()
  paneContentStore.resetForTests()
  resetUnitsPolicyCache()

  compressTitleMock.mockResolvedValue({ title: SENTENCE })
  listThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
  listReviewsMock.mockResolvedValue([])
  listChecksMock.mockResolvedValue([])
  getTodayReviewsMock.mockResolvedValue({
    items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
  })
  // 这条路径不涉及学习选择：#1183 接上的是第四个只读来源，这里给「没有依据」。
  getStudySelectionMock.mockResolvedValue({
    selectionVersion: 'zhifan_study_selection_v1',
    readOnly: true,
    status: 'unknown',
    mode: 'unknown',
    choice: null,
    reasonCodes: ['insufficient_basis'],
    items: [],
    limitations: [],
  })
  getReviewSessionMock.mockRejectedValue(new Error('本次路径不读复习会话'))
  getUnitsPolicyMock.mockResolvedValue({ onDemand: true })
  uploadDocumentMock.mockReset()
  generateUnitsMock.mockReset()
  createNoteMock.mockRejectedValue(new Error('本次路径不新建笔记'))
  vi.spyOn(agentSession, 'bindStudyThread').mockResolvedValue()
  getCapabilityMock.mockResolvedValue({
    runtime_ready: false,
    profile_ready: false,
    credential_configured: false,
    reason: 'no_runtime',
    activeProviderId: null,
    selectionReady: false,
  })
})

afterEach(() => {
  studyThreadDraftStore.resetForTests()
  vi.restoreAllMocks()
})

describe('#696 零 Goal 一句话开始学习', () => {
  it('首页一句话创建的线程请求里没有任何 Goal 或资料绑定，并且落在刚建的那条线程', async () => {
    createThreadMock.mockResolvedValue(makeCreateResult())
    getBundleMock.mockResolvedValue(makeZeroGoalBundle())
    renderHarness()

    const input = await screen.findByLabelText('想学的主题或问题')
    fireEvent.change(input, { target: { value: SENTENCE } })
    fireEvent.click(screen.getByRole('button', { name: '开始学习' }))

    await waitFor(() => expect(createThreadMock).toHaveBeenCalledTimes(1))
    const payload = createThreadMock.mock.calls[0]![0]
    // 键集合而不是 objectContaining：多带一个 goalId / objectiveId / sourceRef 也必须红。
    expect(Object.keys(payload).sort()).toEqual(['idempotencyKey', 'problemStatement', 'title'])
    expect(payload).toMatchObject({ title: SENTENCE, problemStatement: SENTENCE })
    expect(payload).not.toHaveProperty('sourceRef')
    expect(payload).not.toHaveProperty('goalId')
    expect(payload).not.toHaveProperty('objectiveVersionId')

    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent(`/threads/${THREAD_ID}`))
    // 落地页就是刚建的那条线程，默认停在「1. 建模理解」，不把可选目标推到你面前。
    expect(await screen.findByRole('heading', { name: SENTENCE })).toBeInTheDocument()
    expect(screen.queryByTestId('thread-objective-section')).toBeNull()
    expect(screen.queryByTestId('objective-action')).toBeNull()
    expect(screen.getByTestId('route-probe')).toHaveTextContent(`/threads/${THREAD_ID}`)
    expect(screen.getByTestId('route-probe').textContent).not.toContain('objective=')
  })

  it('零目标线程里写下的坑点草稿保存成功后，刷新从服务端正文回流到同一视图', async () => {
    const saved = makeZeroGoalBundle({ body: DRAFT, revision: 2 })
    createThreadMock.mockResolvedValue(makeCreateResult())
    // 首次读回的笔记是空的 rev.1；保存成功后服务端是 rev.2 带正文。
    getBundleMock.mockResolvedValueOnce(makeZeroGoalBundle({ revision: 1 }))
    updateNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: [NOTE_ID],
      revisions: { [NOTE_ID]: 2 },
      note: saved.artifactNoteState.note!,
    })

    const first = renderHarness()

    // 1) 从首页一句话进入零目标线程。
    const input = await screen.findByLabelText('想学的主题或问题')
    fireEvent.change(input, { target: { value: SENTENCE } })
    fireEvent.click(screen.getByRole('button', { name: '开始学习' }))
    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent(`/threads/${THREAD_ID}`))

    // 2) 用户自己切到「3. 坑点笔记」再写草稿（默认视图不展示编辑器）。
    fireEvent.click(await screen.findByTestId('workbench-view-pitfall'))
    const editor = await screen.findByLabelText('坑点笔记正文')
    fireEvent.change(editor, { target: { value: DRAFT } })

    // 3) 自动保存：正文进了服务端。
    await waitFor(() =>
      expect(updateNoteMock).toHaveBeenCalledWith(
        NOTE_ID,
        expect.objectContaining({ bodyMarkdown: DRAFT, expectedRevision: 1 }),
      ),
    )
    expect(await screen.findByText('已自动保存')).toBeInTheDocument()
    // 服务端已经拿到正文，本地刷新副本必须被删掉（否则下次刷新会拿旧副本覆盖新正文）。
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}${NOTE_ID}`)).toBeNull()

    // 4) 模拟刷新：丢掉进程内状态，重新读服务端。
    first.unmount()
    studyThreadDraftStore.resetForTests()
    agentSession.reset()
    paneContentStore.resetForTests()
    getBundleMock.mockReset()
    getBundleMock.mockResolvedValue(saved)

    // 5) 刷新后：同一线程、刷新前那个视图、编辑器里就是保存过的正文，且没有额外的写。
    updateNoteMock.mockClear()
    renderHarness([`/threads/${THREAD_ID}`])
    const restored = await screen.findByLabelText('坑点笔记正文')
    await waitFor(() => expect(restored).toHaveValue(DRAFT))
    expect(screen.getByTestId('route-probe')).toHaveTextContent(`/threads/${THREAD_ID}`)
    expect(screen.getByTestId('route-probe').textContent).not.toContain('objective=')
    expect(updateNoteMock).not.toHaveBeenCalled()
  })

  it('保存还没落库就刷新时，localStorage 里的草稿回到编辑器并补一次同步', async () => {
    createThreadMock.mockResolvedValue(makeCreateResult())
    getBundleMock.mockResolvedValue(makeZeroGoalBundle({ revision: 1 }))
    // 第一次 PUT 永远不返回：模拟「按下刷新时保存还在路上」。
    const stuck = new Promise<never>(() => {})
    updateNoteMock.mockReturnValueOnce(stuck as never)
    updateNoteMock.mockResolvedValue({
      status: 'applied',
      resourceIds: [NOTE_ID],
      revisions: { [NOTE_ID]: 2 },
      note: { ...makeZeroGoalBundle().artifactNoteState.note!, bodyMarkdown: DRAFT, revision: 2 },
    })

    const first = renderHarness([`/threads/${THREAD_ID}`])
    fireEvent.click(await screen.findByTestId('workbench-view-pitfall'))
    const editor = await screen.findByLabelText('坑点笔记正文')
    fireEvent.change(editor, { target: { value: DRAFT } })

    // 在途保存期间，本地副本必须已经存在，且带着重试用的幂等键。
    await waitFor(() => {
      const raw = window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}${NOTE_ID}`)
      expect(raw).not.toBeNull()
      const entry = JSON.parse(raw!)
      expect(entry).toMatchObject({ noteId: NOTE_ID, threadId: THREAD_ID, body: DRAFT, baseRevision: 1 })
      expect(entry.pendingIdempotencyKey).toEqual(expect.any(String))
    })

    first.unmount()
    // `resetForTests()` 同时会清 localStorage；真实刷新只清进程内状态，所以先把本地副本
    // 抓下来再放回去，模拟的才是「存储留着、内存没了」。
    const survivors = window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}${NOTE_ID}`)
    expect(survivors).not.toBeNull()
    studyThreadDraftStore.resetForTests()
    expect(window.localStorage.getItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}${NOTE_ID}`)).toBeNull()
    window.localStorage.setItem(`${STUDY_THREAD_DRAFT_KEY_PREFIX}${NOTE_ID}`, survivors!)
    agentSession.reset()
    paneContentStore.resetForTests()
    updateNoteMock.mockClear()

    renderHarness([`/threads/${THREAD_ID}`])
    const restored = await screen.findByLabelText('坑点笔记正文')
    await waitFor(() => expect(restored).toHaveValue(DRAFT))
    await waitFor(() =>
      expect(updateNoteMock).toHaveBeenCalledWith(NOTE_ID, expect.objectContaining({ bodyMarkdown: DRAFT })),
    )
  })
})
