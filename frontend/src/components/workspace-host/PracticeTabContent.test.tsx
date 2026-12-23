import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { PracticeTabContent } from './PracticeTabContent'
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
import { studyThreadDraftStore } from '@/lib/study-thread/draft-persistence'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { workbenchViewStore } from '@/lib/study-thread/workbench-view'
import { StudyThreadPage } from '@/pages/StudyThreadPage'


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
  return { ...actual, getReviewSession: vi.fn() }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, getAgentCapability: vi.fn() }
})

const getBundleMock = vi.mocked(getStudyThreadBundle)
const getPracticePackMock = vi.mocked(getPracticePack)
const updateNoteMock = vi.mocked(updateNote)
const getReviewSessionMock = vi.mocked(getReviewSession)
const getCapabilityMock = vi.mocked(getAgentCapability)

const THREAD_ID = 'thread-939-tab'
const NOTE_ID = 'note-939-tab'
const PROMPT = '相关性可以直接推导因果性吗？'
const TAKEAWAY = '相关性不等于因果性。'
const ENTRY = `【练习复盘】${PROMPT}\n要点：${TAKEAWAY}`
const OTHER_PARAGRAPH = '用户自己的段落：保留我。'

function makeBundle(options: {
  body?: string
  revision?: number
  noteState?: 'ready' | 'missing'
} = {}): StudyThreadBundle {
  const body = options.body ?? ''
  const revision = options.revision ?? 2
  const noteState = options.noteState ?? 'ready'
  const note = {
    id: NOTE_ID,
    title: 'WU1 实验课题',
    bodyMarkdown: body,
    revision,
    createdAt: '2026-12-18T00:00:00Z',
    updatedAt: '2026-12-18T00:00:00Z',
    deletedAt: null,
    folderId: null,
  }
  return {
    thread: {
      id: THREAD_ID,
      title: 'WU1 实验课题',
      problemStatement: '验证两个练习入口共用笔记状态',
      checkpointSummary: null,
      nextAction: null,
      revision: 1,
      sourceRef: null,
      noteId: NOTE_ID,
      conversationId: `conv-${THREAD_ID}`,
      reviewSessionId: `rev-${THREAD_ID}`,
      objectiveVersionId: null,
      createdAt: '2026-12-18T00:00:00Z',
      updatedAt: '2026-12-18T00:00:00Z',
    },
    artifactNoteState:
      noteState === 'missing'
        ? { status: 'missing', note: null }
        : { status: 'ready', note },
    sourceState: {
      status: 'ready',
      source: { documentId: 'doc-939', learningUnitId: 'unit-939' },
      detail: null,
    },
    checkpoints: [],
    activeChallenge: null,
    latestSubmission: null,
    schedule: null,
  } as unknown as StudyThreadBundle
}

const PACK: PracticePack = {
  packId: 'pack-939-tab',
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
      prompt: PROMPT,
      options: [
        { key: 'A', label: '可以' },
        { key: 'B', label: '不可以' },
      ],
    },
  ],
}

function itemTwoResult(): SubmitPracticePackItemResult {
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
    noteTakeaway: TAKEAWAY,
    review: null,
  }
}

function countOccurrences(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1
}

function setupServer(options: { body?: string; revision?: number; noteState?: 'ready' | 'missing' } = {}) {
  let serverBody = options.body ?? ''
  let serverRevision = options.revision ?? 2
  const noteState = options.noteState
  getBundleMock.mockImplementation(async () =>
    makeBundle({ body: serverBody, revision: serverRevision, noteState }),
  )
  getPracticePackMock.mockImplementation(async () => ({
    threadId: THREAD_ID,
    unitId: 'unit-939',
    status: 'ready',
    pack: PACK,
    submissions: { 'item-2': itemTwoResult() },
  }))
  updateNoteMock.mockImplementation(async (_id, input) => {
    serverRevision += 1
    serverBody = input.bodyMarkdown ?? ''
    return {
      status: 'applied',
      resourceIds: [NOTE_ID],
      revisions: { [NOTE_ID]: serverRevision },
      note: makeBundle({ body: serverBody, revision: serverRevision }).artifactNoteState.note!,
    }
  })
  return {
    get serverBody() {
      return serverBody
    },
  }
}

function renderWorkspace() {
  return render(
    <MemoryRouter>
      <PracticeTabContent
        content={{ kind: 'practice', id: THREAD_ID }}
        paneId="pane-1"
        tabId="tab-1"
        active
        adapter={null}
      />
    </MemoryRouter>,
  )
}

function renderThreadPage() {
  return render(
    <MemoryRouter initialEntries={[`/threads/${THREAD_ID}`]}>
      <Routes>
        <Route path="/threads/:threadId" element={<StudyThreadPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

async function openPracticeItemTwo(buttonName: '记入笔记' | '已记入（待保存）' | '已追加 · 保存失败' | '已记入 ✓') {
  await screen.findByRole('button', { name: '跳到第 2 题（回答正确）' })
  fireEvent.click(screen.getByRole('button', { name: '跳到第 2 题（回答正确）' }))
  const button = await screen.findByTestId('practice-append-note-item-2')
  await waitFor(() => expect(button).toHaveTextContent(buttonName))
  return button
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
  workbenchViewStore.setView(THREAD_ID, 'quiz')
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
    scope: { noteId: NOTE_ID },
    state: 'active',
    revision: 1,
    activityId: null,
    title: null,
    createdAt: '2026-12-18T00:00:00Z',
    updatedAt: '2026-12-18T00:00:00Z',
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

describe('PracticeTabContent 工作区练习入口与线程页共用笔记状态 (#939)', () => {
  it('StudyThreadPage 记入并保存后，工作区 practice 标签刷新仍显示已记入且不再追加', async () => {
    const server = setupServer({ body: OTHER_PARAGRAPH, revision: 2 })
    const threadView = renderThreadPage()
    await screen.findByRole('tab', { name: /巩固测验/ })
    fireEvent.click(screen.getByRole('tab', { name: /巩固测验/ }))
    const addButton = await openPracticeItemTwo('记入笔记')
    fireEvent.click(addButton)
    await screen.findByRole('button', { name: '已记入（待保存）' })

    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(1), { timeout: 3000 })
    await waitFor(() => expect(server.serverBody).toContain(ENTRY), { timeout: 3000 })
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
    threadView.unmount()

    const workspace = renderWorkspace()
    const noted = await openPracticeItemTwo('已记入 ✓')
    expect(noted).toBeDisabled()
    expect(noted).toHaveAttribute('data-note-entry-state', 'saved')
    expect(noted).toHaveAttribute('data-noted', 'true')
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)

    workspace.unmount()
    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    renderWorkspace()
    const afterRefresh = await openPracticeItemTwo('已记入 ✓')
    expect(afterRefresh).toBeDisabled()
    expect(afterRefresh).toHaveAttribute('data-note-entry-state', 'saved')
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
  })

  it('工作区 practice 标签追加后先显示待保存，保存成功再进入线程页也显示已记入且仅一份', async () => {
    const server = setupServer({ body: OTHER_PARAGRAPH, revision: 2 })
    const workspace = renderWorkspace()
    const addButton = await openPracticeItemTwo('记入笔记')
    fireEvent.click(addButton)

    const appended = await screen.findByRole('button', { name: '已记入（待保存）' })
    expect(appended).toBeDisabled()
    expect(appended).toHaveAttribute('data-note-entry-state', 'appended')
    expect(appended).not.toHaveTextContent('已记入 ✓')

    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(1), { timeout: 3000 })
    const saved = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(saved).toBeDisabled()
    expect(saved).toHaveAttribute('data-note-entry-state', 'saved')
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
    workspace.unmount()

    renderThreadPage()
    await screen.findByRole('tab', { name: /巩固测验/ })
    fireEvent.click(screen.getByRole('tab', { name: /巩固测验/ }))
    const noted = await openPracticeItemTwo('已记入 ✓')
    expect(noted).toBeDisabled()
    expect(noted).toHaveAttribute('data-note-entry-state', 'saved')
    expect(updateNoteMock).toHaveBeenCalledTimes(1)
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
  })

  it('保存失败后工作区如实显示失败并可重试，重试复用幂等键且不再次追加', async () => {
    const server = setupServer({ body: OTHER_PARAGRAPH, revision: 2 })
    const successSave = updateNoteMock.getMockImplementation()
    updateNoteMock
      .mockRejectedValueOnce(new NotesApiError(undefined, '网络异常（HTTP 503）', 503))
      .mockImplementation(successSave!)
    renderWorkspace()

    const addButton = await openPracticeItemTwo('记入笔记')
    fireEvent.click(addButton)
    await screen.findByRole('button', { name: '已记入（待保存）' })

    const failed = await screen.findByRole('button', { name: '已追加 · 保存失败' }, { timeout: 3000 })
    expect(failed).toBeDisabled()
    expect(failed).toHaveAttribute('data-note-entry-state', 'failed')
    const retry = await screen.findByTestId('practice-retry-note-save-item-2')

    fireEvent.click(retry)
    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(2), { timeout: 3000 })
    const saved = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(saved).toBeDisabled()
    expect(saved).toHaveAttribute('data-note-entry-state', 'saved')
    const first = updateNoteMock.mock.calls[0]?.[1]
    const second = updateNoteMock.mock.calls[1]?.[1]
    expect(second?.bodyMarkdown).toBe(first?.bodyMarkdown)
    expect(second?.idempotencyKey).toBe(first?.idempotencyKey)
    expect(countOccurrences(second?.bodyMarkdown ?? '', ENTRY)).toBe(1)
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
  })

  it('用户删除已记入条目并保存后，工作区允许重新记入并保留其它编辑', async () => {
    const server = setupServer({ body: `${OTHER_PARAGRAPH}\n\n${ENTRY}`, revision: 3 })
    renderWorkspace()
    const noted = await openPracticeItemTwo('已记入 ✓')
    expect(noted).toBeDisabled()

    await act(async () => {
      studyThreadDraftStore.edit(THREAD_ID, NOTE_ID, { body: OTHER_PARAGRAPH })
      await studyThreadDraftStore.flush(NOTE_ID)
    })
    await waitFor(() => expect(server.serverBody).toBe(OTHER_PARAGRAPH))
    const reAdd = await openPracticeItemTwo('记入笔记')
    expect(reAdd).toBeEnabled()
    expect(reAdd).toHaveAttribute('data-note-entry-state', 'ready')
    fireEvent.click(reAdd)

    await waitFor(() => expect(updateNoteMock).toHaveBeenCalledTimes(2), { timeout: 3000 })
    const saved = await screen.findByRole('button', { name: '已记入 ✓' })
    expect(saved).toBeDisabled()
    expect(server.serverBody).toContain(OTHER_PARAGRAPH)
    expect(countOccurrences(server.serverBody, ENTRY)).toBe(1)
  })

  it('笔记不可用时不误报成功也不发起写入', async () => {
    setupServer({ noteState: 'missing' })
    renderWorkspace()

    const addButton = await openPracticeItemTwo('记入笔记')
    expect(addButton).toHaveAttribute('data-note-entry-state', 'unavailable')
    expect(addButton).toBeDisabled()
    expect(addButton).not.toHaveTextContent('已记入')
    expect(updateNoteMock).not.toHaveBeenCalled()
  })

  it('刷新重新挂载后直接读取服务端正文判定已记入，不产生额外写请求', async () => {
    setupServer({ body: `${OTHER_PARAGRAPH}\n\n${ENTRY}`, revision: 3 })
    const first = renderWorkspace()
    const noted = await openPracticeItemTwo('已记入 ✓')
    expect(noted).toBeDisabled()
    expect(noted).toHaveAttribute('data-note-entry-state', 'saved')
    expect(updateNoteMock).not.toHaveBeenCalled()
    first.unmount()

    studyThreadDraftStore.resetForTests()
    paneContentStore.resetForTests()
    renderWorkspace()
    const afterRefresh = await openPracticeItemTwo('已记入 ✓')
    expect(afterRefresh).toBeDisabled()
    expect(afterRefresh).toHaveAttribute('data-note-entry-state', 'saved')
    expect(updateNoteMock).not.toHaveBeenCalled()
  })
})

describe('PracticeTabContent 无模型时隐藏模型入口', () => {
  it('能力无可用模型时练习与挑战区展示阻塞说明', async () => {
    setupServer()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: false,
      reason: 'no_credential',
      selectionReady: false,
    } as never)

    renderWorkspace()

    const blocked = await screen.findByTestId('practice-model-blocked')
    expect(within(blocked).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_credential',
    )
    expect(screen.queryByRole('button', { name: /换一组练习/ })).not.toBeInTheDocument()
  })
})
