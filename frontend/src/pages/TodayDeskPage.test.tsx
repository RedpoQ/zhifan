import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { generateLearningUnits, getUnitsPolicy, uploadDocument } from '@/lib/api'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { publishReviewCount, resetPaletteRecentCache, useReviewCount } from '@/lib/chrome/palette-recent-cache'
import { getStudySelection, getTodayReviews, type StudySelection, type TodayReviews } from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks, type ReviewSession, type TodayCheckItem } from '@/lib/clients/review'
import {
  compressStudyThreadTitle,
  createStudyThread,
  generatePracticePack,
  getPracticePack,
  listStudyThreads,
  notifyStudyThreadsChanged,
  type CreateStudyThreadResult,
  type PracticePack,
  type PracticePackReadResponse,
  type StudyThreadSummary,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import { workspaceStore } from '@/lib/workspace/workspace-store'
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

vi.mock('@/lib/clients/review', () => ({
  listReviewSessions: vi.fn(),
  listTodayChecks: vi.fn(),
}))

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return {
    ...actual,
    listStudyThreads: vi.fn(),
    compressStudyThreadTitle: vi.fn(),
    createStudyThread: vi.fn(),
    getPracticePack: vi.fn(),
    generatePracticePack: vi.fn(),
  }
})

const uploadDocumentMock = vi.mocked(uploadDocument)
const generateLearningUnitsMock = vi.mocked(generateLearningUnits)
const getTodayReviewsMock = vi.mocked(getTodayReviews)
const getStudySelectionMock = vi.mocked(getStudySelection)
const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listTodayChecksMock = vi.mocked(listTodayChecks)
const listStudyThreadsMock = vi.mocked(listStudyThreads)
const compressStudyThreadTitleMock = vi.mocked(compressStudyThreadTitle)
const createStudyThreadMock = vi.mocked(createStudyThread)
const getPracticePackMock = vi.mocked(getPracticePack)
const generatePracticePackMock = vi.mocked(generatePracticePack)

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="route-probe">{loc.pathname}{loc.search}</output>
}

function renderTodayDesk() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <LocationProbe />
      <Routes>
        <Route path="/" element={<TodayDeskPage />} />
        <Route path="/threads/:threadId" element={<p>线程工作台</p>} />
        <Route path="/analysis/:documentId" element={<p>学习地图页</p>} />
        <Route path="/learning" element={<p>中央工作区</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

function makeReviewSession(index: number, state: ReviewSession['state'] = 'prepared'): ReviewSession {
  return {
    id: `rs-${index}`,
    scopeKind: 'concept',
    scope: { conceptId: `c-${index}`, label: `复查概念 ${index}` },
    state,
    revision: 1,
    activityId: null,
    title: `复查项目 ${index}`,
    createdAt: '2026-11-28T00:00:00Z',
    updatedAt: '2026-11-28T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
  }
}

function makeThreadResult(threadId: string, title: string): CreateStudyThreadResult {
  return {
    status: 'applied',
    bundle: {
      thread: {
        id: threadId,
        title,
        problemStatement: title,
        checkpointSummary: null,
        nextAction: null,
        revision: 1,
        sourceRef: null,
        noteId: 'note-1',
        conversationId: null,
        reviewSessionId: null,
        objectiveVersionId: null,
        createdAt: '2026-11-28T00:00:00Z',
        updatedAt: '2026-11-28T00:00:00Z',
      },
      artifactNoteState: { status: 'missing', note: null },
      sourceState: { status: 'none', source: null, detail: null },
      checkpoints: [],
      activeChallenge: null,
      latestSubmission: null,
      schedule: null,
    },
  }
}

function makeCheck(index: number, overrides: Partial<TodayCheckItem> = {}): TodayCheckItem {
  return {
    scheduleId: `sch-${index}`,
    sessionId: `rs-${index}`,
    dueAt: '2026-01-02T09:00:00Z',
    dueStatus: 'due',
    state: 'scheduled',
    revision: 1,
    scopeKind: 'note',
    scope: { noteId: 'note-1', title: `排期 ${index}` },
    title: `排期 ${index}`,
    sessionState: 'completed',
    sourceStatus: 'ready',
    threadId: null,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function makeDueReview(cardId: string, unitTitle: string): TodayReviews['items'][number] {
  return {
    cardId,
    targetKind: 'unit',
    learningUnitId: cardId,
    objectiveVersionId: null,
    unitTitle,
    dueAt: '2026-01-02T00:00:00Z',
    coverage: null,
    materialState: 'current',
  }
}

/** 选择投影夹具的默认值：没有依据（unknown），此时计划就按各来源自己的顺序排。 */
function makeSelection(overrides: Partial<StudySelection> = {}): StudySelection {
  return {
    selectionVersion: 'zhifan_study_selection_v1',
    readOnly: true,
    status: 'unknown',
    mode: 'unknown',
    choice: null,
    reasonCodes: ['insufficient_basis'],
    items: [],
    limitations: [],
    ...overrides,
  }
}

describe('TodayDeskPage (S1 + S2)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    compressStudyThreadTitleMock.mockResolvedValue({ title: '红黑树旋转' })
    localStorage.clear()
    resetPaletteRecentCache()
    listReviewSessionsMock.mockResolvedValue([])
    listTodayChecksMock.mockResolvedValue([])
    getTodayReviewsMock.mockResolvedValue({
      items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    getStudySelectionMock.mockResolvedValue(makeSelection())
    listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
    getPracticePackMock.mockReset()
    getPracticePackMock.mockResolvedValue({
      threadId: '',
      unitId: null,
      status: 'missing',
      pack: null,
      submissions: {},
    })
    generatePracticePackMock.mockReset()
    // 允许"立即拆章"的一侧：这些用例描述的是前端一步进入第 1 章的能力。
    // 开关在模块内缓存，先清缓存再给答案，否则同一文件里后面的用例会读到上一轮的值。
    resetUnitsPolicyCache()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: false })
  })

  it('offers a quiet first start only once all three sources and recent threads are empty', async () => {
    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今天' })).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: '想先弄懂什么？' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '现在先做' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('today-suggestion-basis')).not.toBeInTheDocument()
    expect(screen.queryByTestId('today-suggestion-completion')).not.toBeInTheDocument()
    expect(screen.queryByTestId('today-suggestion-progress')).not.toBeInTheDocument()
    expect(screen.queryByTestId('today-review-card')).not.toBeInTheDocument()
    expect(screen.queryByText('接着上次')).not.toBeInTheDocument()
    expect(screen.queryByText('还没有进行中的学习记录。')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '全部记录' })).toHaveAttribute('href', '/threads')

    fireEvent.click(screen.getByRole('button', { name: /试试/ }))
    expect(screen.getByLabelText('想学的主题或问题')).toHaveFocus()
    expect(screen.getByRole('button', { name: '开始学习' })).toBeEnabled()
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })

  it('creates a thread directly from the quick-start topic input', async () => {
    createStudyThreadMock.mockResolvedValue(makeThreadResult('thread-quick-1', '理解红黑树旋转'))
    renderTodayDesk()

    const input = await screen.findByLabelText('想学的主题或问题')
    expect(screen.queryByRole('button', { name: '开始学习' })).not.toBeInTheDocument()

    fireEvent.change(input, { target: { value: '理解红黑树旋转' } })
    const submitBtn = screen.getByRole('button', { name: '开始学习' })
    expect(submitBtn).toBeEnabled()
    fireEvent.click(submitBtn)

    await waitFor(() => expect(createStudyThreadMock).toHaveBeenCalledTimes(1))
    expect(createStudyThreadMock).toHaveBeenCalledWith(
      expect.objectContaining({
        title: '红黑树旋转',
        problemStatement: '理解红黑树旋转',
      }),
    )
    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/thread-quick-1'))
  })

  it('validates file format (rejects .txt, accepts .pptx/.md) and navigates 1-step into unit 1 on drop', async () => {
    renderTodayDesk()

    const quickStart = await screen.findByTestId('today-quick-start')
    fireEvent.drop(quickStart, {
      dataTransfer: { files: [new File(['plain text'], 'notes.txt')] },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('支持的格式：PDF / Markdown / PPTX / DOCX')
    expect(uploadDocumentMock).not.toHaveBeenCalled()

    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-md-1',
      title: '主动回忆',
      fileName: 'active.md',
      pageCount: 1,
      chunkCount: 2,
      status: 'ready',
      errorMessage: null,
    })
    generateLearningUnitsMock.mockResolvedValue({
      documentId: 'doc-md-1',
      generated: 2,
      units: [
        {
          id: 'unit-1',
          documentId: 'doc-md-1',
          title: '第 1 节 主动回忆机制',
          summary: '检索强化记忆链路',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
        {
          id: 'unit-2',
          documentId: 'doc-md-1',
          title: '第 2 节 间隔效应',
          summary: '分散练习',
          keyPoints: [],
          difficulties: [],
          sourceRefs: [],
          status: 'ready',
        },
      ],
    })
    createStudyThreadMock.mockResolvedValue(makeThreadResult('thread-unit-1', '第 1 节 主动回忆机制'))

    fireEvent.drop(quickStart, {
      dataTransfer: { files: [new File(['# Active recall'], 'active.md')] },
    })

    await waitFor(() => expect(uploadDocumentMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(generateLearningUnitsMock).toHaveBeenCalledWith('doc-md-1'))
    await waitFor(() =>
      expect(createStudyThreadMock).toHaveBeenCalledWith(
        expect.objectContaining({
          title: '第 1 节 主动回忆机制',
          problemStatement: '检索强化记忆链路',
          sourceRef: { documentId: 'doc-md-1', learningUnitId: 'unit-1' },
        }),
      ),
    )
    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/thread-unit-1'))
    expect(JSON.parse(localStorage.getItem('zhifan.current-document')!).id).toBe('doc-md-1')
  })

  it('落地产品默认：按需组织时导入只进资料，不自动拆章也不建线程', async () => {
    resetUnitsPolicyCache()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: true })
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-md-2',
      title: '主动回忆',
      fileName: 'active.md',
      pageCount: 1,
      chunkCount: 2,
      status: 'ready',
      errorMessage: null,
    })

    renderTodayDesk()
    const quickStart = await screen.findByTestId('today-quick-start')
    fireEvent.drop(quickStart, {
      dataTransfer: { files: [new File(['# Active recall'], 'active.md')] },
    })

    await waitFor(() =>
      expect(screen.getByTestId('route-probe')).toHaveTextContent('/analysis/doc-md-2'),
    )
    // 产品默认是「组织是显式动作」：这两个调用不发生才是对的。
    expect(generateLearningUnitsMock).not.toHaveBeenCalled()
    expect(createStudyThreadMock).not.toHaveBeenCalled()
  })

  it('states what each quick-start entry produces and never promises a prepared study unit', async () => {
    uploadDocumentMock.mockResolvedValue({
      documentId: 'doc-ready-1',
      title: '新资料',
      fileName: 'fresh.md',
      pageCount: 1,
      chunkCount: 1,
      status: 'ready',
      errorMessage: null,
    })
    // 卡在「取单元/建线程」之前：只有这时能读到导入的最后一个相位文案。
    generateLearningUnitsMock.mockReturnValue(new Promise(() => {}))
    renderTodayDesk()

    // 两条入口的差别必须写在一句话里：主题建线程，文件只产资料。
    const difference = await screen.findByTestId('today-quick-start-difference')
    expect(difference).toHaveTextContent(/开始学习/)
    expect(difference).toHaveTextContent(/资料库/)

    const quickStart = screen.getByTestId('today-quick-start')
    fireEvent.drop(quickStart, {
      dataTransfer: { files: [new File(['# Fresh'], 'fresh.md')] },
    })

    const progress = await screen.findByText(/正在完成导入/)
    // 按需组织时导入不会准备学习单元：进度句不能先承诺它。
    expect(progress.textContent).not.toMatch(/学习单元|章节/)
  })

  it('没有记录和断点的空线程不占据续学入口，保留有下一步的线程', async () => {
    const empty = {
      state: 'no_records', threadId: 'blank', version: '1', withdrawnCount: 0,
      items: [], progress: [], needsHelp: [], toVerify: [], limitations: [],
      counts: { progress: 0, needsHelp: 0, toVerify: 0 },
    }
    listStudyThreadsMock.mockResolvedValue({
      nextCursor: null,
      threads: [
        makeSummaryThread('blank', { nextAction: null, recordSummary: empty }),
        makeSummaryThread('started', { recordSummary: { ...empty, threadId: 'started' } }),
      ],
    })
    renderTodayDesk()
    expect(await screen.findByRole('region', { name: '现在先做' })).toHaveTextContent('线程 started')
    expect(screen.queryByText('线程 blank')).toBeNull()
    expect(screen.getByRole('link', { name: '全部记录' })).toBeVisible()
  })

  it('已撤回的线程不推荐续学，关联会话保留复习入口并区分来源', async () => {
    listStudyThreadsMock.mockResolvedValue({
      nextCursor: null,
      threads: [
        makeSummaryThread('hidden', {
          reviewSessionId: 'rs-1',
          recordSummary: {
            state: 'withdrawn', threadId: 'hidden', version: '1', withdrawnCount: 0,
            items: [], progress: [], needsHelp: [], toVerify: [], limitations: [],
            counts: { progress: 0, needsHelp: 0, toVerify: 0 },
          },
        }),
        makeSummaryThread('visible'),
      ],
    })
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(1, 'active')])
    renderTodayDesk()
    const card = await screen.findByRole('region', { name: '现在先做' })
    expect(card).toHaveTextContent('线程 visible')
    expect(card).not.toHaveTextContent(/约\s*\d+\s*分钟/)
    expect(screen.queryByText('线程 hidden')).toBeNull()
    const reviews = screen.getByTestId('today-review-list')
    expect(reviews).toHaveTextContent('关联线程已撤回')
    expect(reviews).not.toHaveTextContent('复查项目 1')
    expect(within(reviews).getByRole('button')).toBeEnabled()
  })

  it('shows at most 5 active/prepared review sessions without overdue totals or red error text', async () => {
    listReviewSessionsMock.mockResolvedValue([
      makeReviewSession(1, 'active'),
      makeReviewSession(2, 'prepared'),
      makeReviewSession(3, 'completed'),
      makeReviewSession(4, 'prepared'),
      makeReviewSession(5, 'active'),
      makeReviewSession(6, 'prepared'),
      makeReviewSession(7, 'prepared'),
    ])

    renderTodayDesk()

    const list = await screen.findByTestId('today-review-list')
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(5)
    expect(list).not.toHaveTextContent('复查项目 3')
    expect(list).not.toHaveTextContent('复查项目 7')

    const reviewCard = screen.getByTestId('today-review-card')
    expect(reviewCard.textContent).not.toMatch(/逾期|积压/)
    expect(reviewCard.innerHTML).not.toContain('--error-text')
    expect(reviewCard.innerHTML).not.toContain('--error-bg')
  })

  it('asks the server for open sessions so newer closed ones cannot hide an older todo', async () => {
    // 20 条更新的已结束会话后面才是一条更旧的待办：服务端按状态筛完再分页，
    // 这条待办才回得来；客户端筛一个已经截断的窗口永远看不到它。
    listReviewSessionsMock.mockImplementation(async (options = {}) => {
      if (!options.states || !options.states.includes('prepared')) return []
      return [makeReviewSession(1, 'prepared')]
    })

    renderTodayDesk()

    const list = await screen.findByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(list).toHaveTextContent('复查项目 1')

    // 请求本身就带上了状态选择：筛选不是客户端在一个被截断的窗口上补做的。
    expect(listReviewSessionsMock).toHaveBeenCalledWith(
      expect.objectContaining({
        states: ['prepared', 'active'],
        limit: 20,
      }),
    )
  })

  it('keeps prepared/active sessions and adds clickable server queue cards with unit titles', async () => {
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(1, 'active')])
    getTodayReviewsMock.mockResolvedValue({
      items: [
        {
          cardId: 'card-1', targetKind: 'unit', learningUnitId: 'u1',
          objectiveVersionId: null, unitTitle: '水的沸点',
          dueAt: '2026-01-02T00:00:00Z', coverage: null, materialState: 'current',
        },
      ],
      remainingToday: 1,
      deferredReason: 'daily_limit',
      recoverableItems: [], needsReviewItems: [],
    })

    renderTodayDesk()

    const sessions = await screen.findByTestId('today-review-list')
    expect(within(sessions).getByText('复查项目 1')).toBeInTheDocument()
    const dueList = await screen.findByTestId('today-due-list')
    expect(within(dueList).getByRole('link')).toHaveAttribute('href', '/review/due/card-1')
    expect(within(dueList).getByText('水的沸点')).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: '现在先做' })).not.toHaveTextContent(/约\s*\d+\s*分钟/)
    expect(screen.getByRole('heading', { name: '今日复习 · 2 项' })).toBeInTheDocument()
    expect(screen.getByText('受每日复习上限限制，部分项目已延后。')).toBeInTheDocument()
    expect(screen.getByTestId('today-review-card').textContent).not.toMatch(/逾期|积压/)
  })

  it('counts an open session with a due schedule once and keeps the schedule destination', async () => {
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(1)])
    listTodayChecksMock.mockResolvedValue([makeCheck(1, { sessionState: 'prepared', threadId: 't-1' })])
    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日复习 · 1 项' })).toBeInTheDocument()
    const queue = within(screen.getByTestId('today-review-card'))
    expect(queue.getAllByRole('listitem')).toHaveLength(1)
    expect(queue.getByTestId('today-check-status')).toHaveTextContent('已到期')
    expect(screen.queryByRole('button', { name: '换个安排' })).not.toBeInTheDocument()
    fireEvent.click(queue.getByRole('button'))
    expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/t-1')
  })

  it('keeps all actionable rows visible when changing the suggestion and starts the selected destination', async () => {
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(1, 'active')])
    listTodayChecksMock.mockResolvedValue([makeCheck(2, { threadId: 't-2' })])
    getTodayReviewsMock.mockResolvedValue({
      items: ['card:3', 'card:4'].map((cardId) => ({
        cardId, targetKind: 'unit', learningUnitId: cardId, objectiveVersionId: null,
        unitTitle: '复习 ' + cardId, dueAt: '2026-01-02T00:00:00Z', coverage: null,
        materialState: 'current',
      })),
      remainingToday: 2, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    renderTodayDesk()

    const suggestion = await screen.findByRole('region', { name: '现在先做' })
    const queue = screen.getByTestId('today-review-card')
    expect(within(queue).getByRole('heading')).toHaveTextContent('今日复习 · 4 项')
    expect(within(queue).getByRole('link', { name: '连续复习 2 张卡' }))
      .toHaveAttribute('href', '/review/due/card%3A3')
    expect(suggestion).toHaveTextContent('复习 card:3')
    fireEvent.click(within(suggestion).getByRole('button', { name: '换个安排' }))
    expect(suggestion).toHaveTextContent('复习 card:4')
    expect(within(queue).getAllByRole('listitem')).toHaveLength(4)
    fireEvent.click(within(suggestion).getByRole('button', { name: '换个安排' }))
    fireEvent.click(within(suggestion).getByRole('button', { name: '开始复习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/t-2')
  })

  it('keeps available sources usable and hides the total on a failed queue read', async () => {
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(3)])
    getTodayReviewsMock.mockRejectedValueOnce(new Error('到期卡暂不可用'))
    renderTodayDesk()
    const queue = screen.getByTestId('today-review-card')
    expect(await within(queue).findByRole('alert')).toHaveTextContent('到期卡暂不可用')
    expect(within(queue).getByRole('heading')).toHaveTextContent(/^今日复习$/)
    expect(within(queue).getByText('复查项目 3')).toBeInTheDocument()
    fireEvent.click(within(queue).getByRole('button', { name: '重试' }))
    expect(await within(queue).findByRole('heading', { name: '今日复习 · 1 项' })).toBeInTheDocument()
    expect(listReviewSessionsMock).toHaveBeenCalledTimes(1)
  })

  it('shows #286 coverage for an objective target without turning it into a verdict', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [
        {
          cardId: 'release:objective:ov-1', targetKind: 'objective', learningUnitId: null,
          objectiveVersionId: 'ov-1', unitTitle: '回忆三个必要条件',
          dueAt: '2026-01-02T00:00:00Z',
          coverage: { status: 'unknown', reasonCodes: ['material_set_source_revision_stale'] },
          materialState: 'current',
        },
        {
          cardId: 'release:objective:ov-2', targetKind: 'objective', learningUnitId: null,
          objectiveVersionId: 'ov-2', unitTitle: '写出定义域',
          dueAt: '2026-01-02T00:00:00Z',
          coverage: { status: 'observed', reasonCodes: [] },
          materialState: 'current',
        },
      ],
      remainingToday: 2,
      deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })

    renderTodayDesk()

    const dueList = await screen.findByTestId('today-due-list')
    expect(within(dueList).getByText('回忆三个必要条件')).toBeInTheDocument()
    const badges = within(dueList).getAllByTestId('today-due-coverage')
    expect(badges.map((badge) => badge.getAttribute('data-coverage'))).toEqual([
      'unknown',
      'observed',
    ])
    // 覆盖状态不是判定：不出现“通过”“掌握”一类结论词。
    expect(dueList.textContent).not.toMatch(/通过|掌握|已掌握/)
  })

  it('opens a today review session in the central workspace instead of a retired /review page', async () => {
    workspaceStore.reset()
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(1, 'active')])

    renderTodayDesk()

    const list = await screen.findByTestId('today-review-list')
    // `/review` 已下线（Issue #159）：首页是复查的唯一入口，点一条就把会话开进工作区。
    const rowButton = within(list).getAllByRole('button')[0]
    expect(rowButton).toHaveAttribute('title', '在中央工作区打开这次复习')
    fireEvent.click(rowButton)

    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/learning'))
    const contents = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) =>
      pane.tabs.map((tab) => tab.content),
    )
    expect(contents).toEqual([{ kind: 'review', id: 'rs-1' }])
  })

  it('shows recent threads with last checkpoint summary and refreshes on thread changes', async () => {
    // 有一条到期复习占住「现在先做」，最近线程因此完整留在「接着上次」列表里。
    getTodayReviewsMock.mockResolvedValue({
      items: [
        {
          cardId: 'card-1',
          targetKind: 'unit',
          learningUnitId: 'lu-1',
          objectiveVersionId: null,
          unitTitle: '到期复查卡片',
          dueAt: '2026-11-28T00:00:00Z',
          coverage: null,
          materialState: 'current',
        },
      ],
      remainingToday: 1,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    listStudyThreadsMock
      .mockResolvedValueOnce({
        threads: [
          {
            id: 't-1',
            title: '线性代数 · 特征值',
            problemStatement: '特征值几何意义',
            checkpointSummary: '已区分相似矩阵与对角化条件',
            nextAction: '补做一道反例验证',
            revision: 2,
            sourceRef: null,
            noteId: 'n-1',
            conversationId: null,
            reviewSessionId: null,
            objectiveVersionId: null,
            createdAt: '2026-11-28T00:00:00Z',
            updatedAt: '2026-11-28T01:00:00Z',
            schedule: null,
          },
        ],
        nextCursor: null,
      })
      .mockResolvedValueOnce({
        threads: [
          {
            id: 't-2',
            title: '新学习线程',
            problemStatement: '新断点',
            checkpointSummary: '刚完成第 1 轮阅读',
            nextAction: null,
            revision: 1,
            sourceRef: null,
            noteId: 'n-2',
            conversationId: null,
            reviewSessionId: null,
            objectiveVersionId: null,
            createdAt: '2026-11-28T02:00:00Z',
            updatedAt: '2026-11-28T02:00:00Z',
            schedule: null,
          },
        ],
        nextCursor: null,
      })

    renderTodayDesk()

    const continueList = await screen.findByTestId('today-continue-list')
    expect(continueList).toHaveTextContent('线性代数 · 特征值')
    expect(continueList).toHaveTextContent('上次断点：已区分相似矩阵与对角化条件 · 下一步：补做一道反例验证')
    expect(within(continueList).getByRole('link')).toHaveAttribute('href', '/threads/t-1')

    act(() => {
      notifyStudyThreadsChanged()
    })

    await waitFor(() => expect(screen.getByTestId('today-continue-list')).toHaveTextContent('新学习线程'))
  })

  it('excludes the thread already featured in "现在先做" from "接着上次" (P1-5)', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [
        {
          id: 't-1',
          title: '线性代数 · 特征值',
          problemStatement: '特征值几何意义',
          checkpointSummary: '已区分相似矩阵',
          nextAction: '补做一道反例验证',
          revision: 2,
          sourceRef: null,
          noteId: 'n-1',
          conversationId: null,
          reviewSessionId: null,
          objectiveVersionId: null,
          createdAt: '2026-11-28T00:00:00Z',
          updatedAt: '2026-11-28T02:00:00Z',
          schedule: null,
        },
        {
          id: 't-2',
          title: '概率论 · 贝叶斯定理',
          problemStatement: '条件概率直觉',
          checkpointSummary: '完成基础推导',
          nextAction: null,
          revision: 1,
          sourceRef: null,
          noteId: 'n-2',
          conversationId: null,
          reviewSessionId: null,
          objectiveVersionId: null,
          createdAt: '2026-11-28T00:00:00Z',
          updatedAt: '2026-11-28T01:00:00Z',
          schedule: null,
        },
      ],
      nextCursor: null,
    })

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('线性代数 · 特征值')

    const continueList = await screen.findByTestId('today-continue-list')
    expect(continueList).not.toHaveTextContent('线性代数 · 特征值')
    expect(continueList).toHaveTextContent('概率论 · 贝叶斯定理')
  })

  it('distinguishes load errors from empty states and supports retry on both cards', async () => {
    listReviewSessionsMock.mockRejectedValueOnce(new Error('复查接口不可达')).mockResolvedValueOnce([])
    listStudyThreadsMock
      .mockRejectedValueOnce(new Error('线程接口不可达'))
      .mockResolvedValueOnce({ threads: [], nextCursor: null })

    renderTodayDesk()

    const reviewCard = screen.getByTestId('today-review-card')
    const continueCard = screen.getByTestId('today-continue-card')

    expect(await within(reviewCard).findByRole('alert')).toHaveTextContent('复查接口不可达')
    expect(await within(continueCard).findByRole('alert')).toHaveTextContent('线程接口不可达')

    fireEvent.click(within(reviewCard).getByRole('button', { name: '重试' }))
    fireEvent.click(within(continueCard).getByRole('button', { name: '重试' }))

    expect(await screen.findByText('想先弄懂什么？')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(listReviewSessionsMock).toHaveBeenCalledTimes(2)
    expect(listStudyThreadsMock).toHaveBeenCalledTimes(2)
  })


  it('shows 5 aggregated todos while the continuous card round is only 3 cards', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: ['1', '2', '3'].map((index) => ({
        cardId: `card-${index}`,
        targetKind: 'unit' as const,
        learningUnitId: `u-${index}`,
        objectiveVersionId: null,
        unitTitle: `到期卡 ${index}`,
        dueAt: '2026-12-18T00:00:00Z',
        coverage: null,
        materialState: 'current' as const,
      })),
      remainingToday: 3,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock.mockResolvedValue([
      makeCheck(1, { sessionState: 'active', title: '排期 S', scope: { noteId: 'n-s', title: '排期 S' } }),
    ])
    listReviewSessionsMock.mockResolvedValue([
      makeReviewSession(1, 'active'),
      makeReviewSession(2, 'prepared'),
    ])

    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日复习 · 5 项' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '连续复习 3 张卡' }))
      .toHaveAttribute('href', '/review/due/card-1')
    expect(within(screen.getByTestId('today-due-list')).getAllByRole('listitem')).toHaveLength(3)
    expect(within(screen.getByTestId('today-check-list')).getAllByRole('listitem')).toHaveLength(1)
    expect(within(screen.getByTestId('today-review-list')).getAllByRole('listitem')).toHaveLength(1)
  })

  it('labels preview truncation separately from the loaded todo total', async () => {
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 7 }, (_, index) => makeReviewSession(index + 1, 'prepared')),
    )

    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日复习 · 7 项' })).toBeInTheDocument()
    const list = screen.getByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(5)
    expect(await screen.findByTestId('today-preview-note')).toHaveTextContent(/预览 5 项.*共 7 项/)
  })

  it('keeps the total unknown when one read fails and another loaded source is preview-truncated', async () => {
    publishReviewCount(0, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(2)
    listTodayChecksMock.mockRejectedValueOnce(new Error('排期暂不可用'))
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 7 }, (_, index) => makeReviewSession(index + 1, 'prepared')),
    )
    renderTodayDesk()

    expect(await screen.findByTestId('today-check-error')).toHaveTextContent('排期暂不可用')
    const list = await screen.findByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(5)
    expect(list).toHaveTextContent('复查项目 1')
    expect(within(screen.getByTestId('today-review-card')).getByRole('heading'))
      .toHaveTextContent(/^今日复习$/)
    expect(screen.queryByTestId('today-preview-note')).not.toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)
    expect(screen.getByTestId('today-review-card').textContent)
      .not.toMatch(/今日复习\s*·\s*\d+\s*项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('keeps loaded sources visible and hides the total when one read fails', async () => {
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(3)])
    listTodayChecksMock.mockRejectedValueOnce(new Error('排期暂不可用'))
    renderTodayDesk()

    expect(await screen.findByTestId('today-check-error')).toHaveTextContent('排期暂不可用')
    expect(within(screen.getByTestId('today-review-list')).getByText('复查项目 3')).toBeInTheDocument()
    expect(within(screen.getByTestId('today-review-card')).getByRole('heading')).toHaveTextContent(/^今日复习$/)
  })

  it('shows an overdue manual check the session list cannot show, and returns to its thread', async () => {
    // #119：源会话已结束，所以「复习会话」不会列出它；到期信息只在排期里。
    listReviewSessionsMock.mockResolvedValue([])
    listTodayChecksMock.mockResolvedValue([
      makeCheck(1, { threadId: 't-9', title: '子网掩码边界' }),
    ])

    renderTodayDesk()

    const list = await screen.findByTestId('today-check-list')
    expect(list).toHaveTextContent('子网掩码边界')
    expect(within(list).getByTestId('today-check-status')).toHaveAttribute('data-due-status', 'due')
    expect(within(list).getByTestId('today-check-status')).toHaveTextContent('已到期')
    expect(within(list).getByRole('button')).toHaveAttribute('title', '回到来源学习记录')

    fireEvent.click(within(list).getByRole('button'))
    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/t-9'))
  })

  it('keeps due, later and undated manual checks apart instead of counting them as zero', async () => {
    listTodayChecksMock.mockResolvedValue([
      makeCheck(1),
      makeCheck(2, { dueAt: '2026-01-03T09:00:00Z', dueStatus: 'future' }),
      makeCheck(3, { dueAt: null, dueStatus: 'unknown' }),
    ])

    renderTodayDesk()

    const list = await screen.findByTestId('today-check-list')
    const other = screen.getByTestId('today-other-checks')
    const rows = [...within(list).getAllByRole('listitem'), ...within(other).getAllByRole('listitem')]
    const statuses = rows.map((row) => within(row).getByTestId('today-check-status'))
    expect(statuses.map((badge) => badge.getAttribute('data-due-status'))).toEqual([
      'due',
      'future',
      'unknown',
    ])
    expect(statuses[0]).toHaveTextContent('已到期')
    expect(statuses[1]).toHaveTextContent(/2026-01-03 复习/)
    // 没日期不是「今天 0 条」：它带着自己的词出现。
    expect(statuses[2]).toHaveTextContent('日期未知')
    expect(screen.getByRole('heading', { name: '今日复习 · 1 项' })).toBeInTheDocument()
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)

    // FSRS 队列与手动排期是两张分得开的列表：手动排期行是按钮，FSRS 行才是卡片链接。
    expect(within(list).queryByRole('link')).not.toBeInTheDocument()
    expect(screen.queryByTestId('today-due-list')).not.toBeInTheDocument()
  })

  it('opens a manual check without a thread as the review session in the workspace', async () => {
    workspaceStore.reset()
    listTodayChecksMock.mockResolvedValue([makeCheck(4, { threadId: null })])

    renderTodayDesk()

    const list = await screen.findByTestId('today-check-list')
    const row = within(list).getByRole('button')
    expect(row).toHaveAttribute('title', '在中央工作区打开这次复习')
    fireEvent.click(row)

    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/learning'))
    const contents = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) =>
      pane.tabs.map((tab) => tab.content),
    )
    expect(contents).toEqual([{ kind: 'review', id: 'rs-4' }])
  })

  it('does not turn a manual check without a usable source into a link', async () => {
    listTodayChecksMock.mockResolvedValue([
      makeCheck(5, { sessionId: null, sourceStatus: 'missing', threadId: null }),
    ])

    renderTodayDesk()

    const unavailable = await screen.findByTestId('today-check-unavailable')
    expect(unavailable).toHaveTextContent('排期 5')
    expect(unavailable).toHaveTextContent('来源已不可用')
    expect(within(unavailable).queryByRole('button')).not.toBeInTheDocument()
    expect(within(unavailable).queryByRole('link')).not.toBeInTheDocument()
  })

  it('reports a manual schedule read failure instead of an empty list and retries it', async () => {
    listTodayChecksMock
      .mockRejectedValueOnce(new Error('排期接口不可达'))
      .mockResolvedValueOnce([])

    renderTodayDesk()

    const reviewCard = screen.getByTestId('today-review-card')
    expect(await within(reviewCard).findByTestId('today-check-error')).toHaveTextContent(
      '排期接口不可达',
    )
    expect(within(reviewCard).queryByTestId('today-check-empty')).not.toBeInTheDocument()

    fireEvent.click(within(within(reviewCard).getByTestId('today-check-error')).getByRole('button'))

    expect(await screen.findByText('想先弄懂什么？')).toBeInTheDocument()
    expect(listTodayChecksMock).toHaveBeenCalledTimes(2)
    expect(getTodayReviewsMock).toHaveBeenCalledTimes(1)
  })

  it('shows a reprocessed due card as view-only recovery with a link to the retained reading', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [{
        cardId: 'card-old', targetKind: 'unit', learningUnitId: 'u1',
        objectiveVersionId: null, unitTitle: '旧版章节',
        dueAt: '2026-01-02T00:00:00Z', documentId: 'doc-1',
        contentRevisionId: 'revision_old', canRead: true,
        reason: 'MATERIAL_CONTENT_CHANGED',
        message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
      }],
      needsReviewItems: [],
    })
    renderTodayDesk()

    const recoverable = await screen.findByTestId('today-recoverable-list')
    const row = within(recoverable).getByTestId('today-recoverable-item')
    expect(within(row).getByRole('link')).toHaveAttribute('href', '/read/doc-1/u1')
    expect(within(row).getByTestId('today-recoverable-status')).toHaveTextContent('仅可回看')
    expect(within(row).getByText('旧版章节')).toBeInTheDocument()
    expect(within(row).getByText(/仅可回看旧版章节/)).toBeInTheDocument()
    expect(screen.queryByTestId('today-review-empty')).not.toBeInTheDocument()
  })

  it('shows unit-less pack items needing review with a one-step link to the original item', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [],
      needsReviewItems: [{
        threadId: 'thread-1',
        threadTitle: '函数定义复习',
        itemId: 'item-1',
        promptSummary: '函数定义必须同时满足哪一组要求？',
        needsReview: true,
        lastRevealedAt: '2026-03-01T08:00:00+00:00',
      }],
    })
    renderTodayDesk()

    const list = await screen.findByTestId('today-needs-review-list')
    const row = within(list).getByTestId('today-needs-review-item')
    expect(within(row).getByText('函数定义复习')).toBeInTheDocument()
    expect(within(row).getByText('函数定义必须同时满足哪一组要求？')).toBeInTheDocument()
    expect(within(row).getByTestId('today-needs-review-badge')).toHaveTextContent('需回看')
    const link = within(row).getByRole('link')
    expect(link).toHaveAttribute('href', '/threads/thread-1?tab=challenge&item=item-1')
    expect(screen.queryByTestId('today-review-empty')).not.toBeInTheDocument()

    fireEvent.click(link)

    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      '/threads/thread-1?tab=challenge&item=item-1',
    )
    expect(screen.getByText('线程工作台')).toBeInTheDocument()
  })

  it('does not render the needs-review section when there are no items', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'u1',
        objectiveVersionId: null, unitTitle: '水的沸点',
        dueAt: '2026-01-02T00:00:00Z', coverage: null,
        materialState: 'current',
      }],
      remainingToday: 1,
      deferredReason: null,
      recoverableItems: [],
      needsReviewItems: [],
    })
    renderTodayDesk()

    expect(await screen.findByTestId('today-due-list')).toBeInTheDocument()
    expect(screen.queryByTestId('today-needs-review-list')).not.toBeInTheDocument()
  })

  it('keeps a same-content reprocessed due card answerable and says why it remains', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'u1',
        objectiveVersionId: null, unitTitle: '水的沸点',
        dueAt: '2026-01-02T00:00:00Z', coverage: null,
        materialState: 'retained_same_content',
      }],
      remainingToday: 1,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    renderTodayDesk()

    const dueList = await screen.findByTestId('today-due-list')
    const link = within(dueList).getByRole('link')
    expect(link).toHaveAttribute('href', '/review/due/card-1')
    expect(link).toHaveAttribute('data-material-state', 'retained_same_content')
    expect(link).toHaveTextContent('资料已重新解析（内容一致），仍可作答')
  })

  it('keeps an unreadable retained card explicit without rendering a dead reading link', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [{
        cardId: 'card-old', targetKind: 'unit', learningUnitId: 'u1',
        objectiveVersionId: null, unitTitle: '旧版章节',
        dueAt: '2026-01-02T00:00:00Z', documentId: 'doc-1',
        contentRevisionId: 'revision_old', canRead: false,
        reason: 'SOURCE_NOT_READABLE',
        message: '资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。',
      }],
      needsReviewItems: [],
    })
    renderTodayDesk()

    const row = await screen.findByTestId('today-recoverable-item')
    expect(within(row).queryByRole('link')).not.toBeInTheDocument()
    expect(within(row).getByTestId('today-recoverable-status')).toHaveTextContent('不可回看')
  })

  it('keeps the 20-session window preview but hides the exact total (24 open sessions with due check S)', async () => {
    publishReviewCount(10, 9)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(19)
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => makeReviewSession(index + 1, 'prepared')),
    )
    listTodayChecksMock.mockResolvedValue([
      makeCheck(11, {
        sessionId: 'rs-24',
        title: '跨窗口排期 S',
        scope: { noteId: 'n-s', title: '跨窗口排期 S' },
        sessionState: 'active',
      }),
    ])
    renderTodayDesk()

    const checkList = await screen.findByTestId('today-check-list')
    expect(within(checkList).getByText('跨窗口排期 S')).toBeInTheDocument()
    expect(within(checkList).getAllByRole('listitem')).toHaveLength(1)
    const list = await screen.findByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(5)
    expect(within(screen.getByTestId('today-review-card')).getByRole('heading'))
      .toHaveTextContent(/^今日复习$/)
    expect(screen.queryByTestId('today-preview-note')).not.toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)
    expect(screen.getByTestId('today-review-card').textContent)
      .not.toMatch(/今日复习\s*·\s*\d+\s*项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('shows the exact mixed total below the windows with deduplicated S (19 sessions)', async () => {
    const { result } = renderHook(useReviewCount)
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 19 }, (_, index) => makeReviewSession(index + 1, 'prepared')),
    )
    listTodayChecksMock.mockResolvedValue([makeCheck(1, { sessionState: 'prepared' })])
    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日复习 · 19 项' })).toBeInTheDocument()
    const list = await screen.findByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(5)
    expect(within(list).queryByText('复查项目 1')).not.toBeInTheDocument()
    expect(await screen.findByTestId('today-preview-note'))
      .toHaveTextContent(/预览 6 项.*共 19 项/)
    await waitFor(() => expect(result.current).toBe(19))
  })

  it('keeps all 10 loaded checks visible but hides the total at the check window limit', async () => {
    publishReviewCount(5, 5)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(10)
    listTodayChecksMock.mockResolvedValue(
      Array.from({ length: 10 }, (_, index) =>
        makeCheck(index + 1, { threadId: `t-${index + 1}` })),
    )
    renderTodayDesk()

    const list = await screen.findByTestId('today-check-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(10)
    expect(within(screen.getByTestId('today-review-card')).getByRole('heading'))
      .toHaveTextContent(/^今日复习$/)
    expect(screen.queryByTestId('today-preview-note')).not.toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('keeps loaded preview and clears the total when a read fails while sessions fill the window', async () => {
    publishReviewCount(5, 5)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(10)
    listTodayChecksMock.mockRejectedValueOnce(new Error('排期暂不可用'))
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => makeReviewSession(index + 1, 'prepared')),
    )
    renderTodayDesk()

    expect(await screen.findByTestId('today-check-error')).toHaveTextContent('排期暂不可用')
    const list = await screen.findByTestId('today-review-list')
    expect(within(list).getAllByRole('listitem')).toHaveLength(5)
    expect(list).toHaveTextContent('复查项目 1')
    expect(screen.queryByTestId('today-preview-note')).not.toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('treats a non-array checks payload as a failed source, keeps loaded cards and sessions, and retries', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock
      .mockResolvedValueOnce(null as unknown as TodayCheckItem[])
      .mockResolvedValueOnce([makeCheck(1, { threadId: 'thread-1' })])
    listReviewSessionsMock.mockResolvedValue([makeReviewSession(2, 'prepared')])
    renderTodayDesk()

    expect(await screen.findByTestId('today-check-error')).toHaveTextContent('读取排期复习失败')
    expect(within(screen.getByTestId('today-due-list')).getByText('到期卡 1')).toBeInTheDocument()
    expect(within(screen.getByTestId('today-review-list')).getByText('复查项目 2')).toBeInTheDocument()
    expect(screen.getByTestId('today-review-card').textContent).not.toMatch(/今日复习\s*·\s*\d+\s*项/)
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())

    fireEvent.click(within(screen.getByTestId('today-check-error')).getByRole('button'))
    expect(await screen.findByText('排期 1')).toBeInTheDocument()
    expect(screen.queryByTestId('today-check-error')).not.toBeInTheDocument()
    await waitFor(() => expect(result.current).toBe(3))
  })

  it('treats a non-array sessions payload as a failed source, keeps loaded cards and checks, and retries', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock.mockResolvedValue([makeCheck(1, { threadId: 'thread-1' })])
    listReviewSessionsMock
      .mockResolvedValueOnce(null as unknown as ReviewSession[])
      .mockResolvedValueOnce([makeReviewSession(2, 'prepared')])
    renderTodayDesk()

    expect(await screen.findByTestId('today-review-error')).toHaveTextContent('读取复习安排失败')
    expect(within(screen.getByTestId('today-due-list')).getByText('到期卡 1')).toBeInTheDocument()
    expect(within(screen.getByTestId('today-check-list')).getByText('排期 1')).toBeInTheDocument()
    expect(screen.getByTestId('today-review-card').textContent).not.toMatch(/今日复习\s*·\s*\d+\s*项/)
    expect(document.body.textContent).not.toMatch(/共 \d+ 项/)

    fireEvent.click(within(screen.getByTestId('today-review-error')).getByRole('button'))
    expect(await screen.findByTestId('today-review-list')).toHaveTextContent('复查项目 2')
    expect(screen.queryByTestId('today-review-error')).not.toBeInTheDocument()
  })
  it('把选择投影排好的卡片顺序接到「现在先做」，优先依据来自后端判定（#1183）', async () => {
    // 夹具与 backend/tests/test_study_selection.py 的积压恢复同形：已释放的卡判
    // `retention`，未释放的判 `training`；后端按 `choice` 把 retention 排在最前。
    getTodayReviewsMock.mockResolvedValue({
      items: [
        makeDueReview('card:training', '未释放单元'),
        makeDueReview('card:retention', '已释放单元'),
      ],
      remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    getStudySelectionMock.mockResolvedValue(makeSelection({
      status: 'known',
      mode: 'backlog_recovery',
      choice: 'retention',
      reasonCodes: ['interruption_backlog_recovery', 'retention_preferred'],
      items: [
        {
          cardId: 'card:retention', unitTitle: '已释放单元', dueAt: '2026-01-02T00:00:00Z',
          activityKind: 'retention', reasonCodes: ['released_retention_review'],
        },
        {
          cardId: 'card:training', unitTitle: '未释放单元', dueAt: '2026-01-02T00:00:00Z',
          activityKind: 'training', reasonCodes: ['unreleased_material_training'],
        },
      ],
    }))
    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('复查「已释放单元」')
    expect(within(hero).getByTestId('today-suggestion-selection-basis'))
      .toHaveTextContent('停了两周以上，先恢复；先做保持')

    // 「换个安排」只换建议：依据属于被换下来的那个动作，不能跟到下一个上面。
    fireEvent.click(within(hero).getByRole('button', { name: '换个安排' }))
    expect(hero).toHaveTextContent('复查「未释放单元」')
    expect(within(hero).queryByTestId('today-suggestion-selection-basis')).toBeNull()
  })

  it('选择投影读不到时只点名这一块，真实到期卡照常显示，重试后补上依据', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [makeDueReview('card:1', '水的沸点')],
      remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    getStudySelectionMock.mockReset()
    getStudySelectionMock.mockRejectedValueOnce(new Error('学习选择暂不可用'))
    getStudySelectionMock.mockResolvedValue(makeSelection({
      status: 'known',
      mode: 'steady_state',
      choice: 'retention',
      reasonCodes: ['steady_state_existing_queue_order'],
      items: [{
        cardId: 'card:1', unitTitle: '水的沸点', dueAt: '2026-01-02T00:00:00Z',
        activityKind: 'retention', reasonCodes: ['released_retention_review'],
      }],
    }))
    renderTodayDesk()

    const error = await screen.findByTestId('today-selection-error')
    expect(error).toHaveTextContent('学习选择暂不可用')
    // 读不到选择不等于读不到到期卡：真实事项继续显示，只是不声称优先。
    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('复查「水的沸点」')
    expect(within(hero).queryByTestId('today-suggestion-selection-basis')).toBeNull()

    fireEvent.click(within(error).getByRole('button', { name: '重试' }))

    const basis = await screen.findByTestId('today-suggestion-selection-basis')
    expect(basis).toHaveTextContent('按现有队列顺序；先做保持')
    expect(screen.queryByTestId('today-selection-error')).not.toBeInTheDocument()
    expect(getStudySelectionMock).toHaveBeenCalledTimes(2)
    // 重试只重读失败的那个来源，其它来源不跟着重来。
    expect(getTodayReviewsMock).toHaveBeenCalledTimes(1)
  })
})


function makeSummaryThread(
  id: string,
  overrides: Partial<StudyThreadSummary> = {},
): StudyThreadSummary {
  return {
    id,
    title: `线程 ${id}`,
    problemStatement: `线程 ${id} 的核心问题`,
    checkpointSummary: null,
    nextAction: '继续下一步',
    revision: 1,
    sourceRef: null,
    noteId: null,
    conversationId: null,
    reviewSessionId: null,
    objectiveVersionId: null,
    createdAt: '2026-12-18T00:00:00Z',
    updatedAt: '2026-12-18T01:00:00Z',
    schedule: null,
    ...overrides,
  }
}

function makeSubmitted(itemId: string, overrides: Partial<SubmitPracticePackItemResult> = {}): SubmitPracticePackItemResult {
  return {
    status: 'applied',
    itemId,
    questionId: `q-${itemId}`,
    unitId: null,
    cardId: null,
    result: 'correct',
    selectedKey: 'A',
    selectedLabel: '选项甲',
    selectedKeys: ['A'],
    selectedLabels: ['选项甲'],
    correctKey: 'A',
    correctLabel: '选项甲',
    correctKeys: ['A'],
    correctLabels: ['选项甲'],
    correctExplanation: '解释',
    answerText: '',
    expectedAnswer: '',
    judged: true,
    hintUsed: false,
    wrongOrHint: false,
    review: null,
    ...overrides,
  }
}

function makePack(items: string[]): PracticePack {
  return {
    packId: 'pack-home-949',
    hint: null,
    items: items.map((itemId, index) => ({
      itemId,
      questionId: `q-${itemId}`,
      kind: 'single_choice' as const,
      prompt: `第 ${index + 1} 题题干`,
      options: [
        { key: 'A', label: '选项甲' },
        { key: 'B', label: '选项乙' },
      ],
    })),
  }
}

function readyPackResponse(
  threadId: string,
  items: string[],
  submissions: Record<string, SubmitPracticePackItemResult>,
): PracticePackReadResponse {
  return {
    threadId,
    unitId: null,
    status: 'ready',
    pack: makePack(items),
    submissions,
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

describe('首页推荐线程续学进度与落点（#949）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    resetPaletteRecentCache()
    listReviewSessionsMock.mockReset()
    listTodayChecksMock.mockReset()
    getTodayReviewsMock.mockReset()
    listStudyThreadsMock.mockReset()
    createStudyThreadMock.mockReset()
    listReviewSessionsMock.mockResolvedValue([])
    listTodayChecksMock.mockResolvedValue([])
    getTodayReviewsMock.mockResolvedValue({
      items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
    getPracticePackMock.mockReset()
    getPracticePackMock.mockResolvedValue({
      threadId: '',
      unitId: null,
      status: 'missing',
      pack: null,
      submissions: {},
    })
    generatePracticePackMock.mockReset()
    resetUnitsPolicyCache()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: false })
  })

  it('does not invent a recent record for a thread with no checkpoint or next action', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-empty', { checkpointSummary: null, nextAction: null })],
      nextCursor: null,
    })

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero.textContent).toContain('还没有记录断点，进入后可继续阅读或记下问题。')
    expect(hero.textContent).not.toContain('来自最近的一条学习记录')
  })

  it('shows real answered progress for the hero thread and lands on the truly unanswered item (answered 1&3 -> item-2)', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3', 'item-4'], {
        'item-1': makeSubmitted('item-1'),
        'item-3': makeSubmitted('item-3'),
      }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 2 / 4 题'))
    expect(hero.textContent).not.toMatch(/掌握|100%/)
    expect(getPracticePackMock).toHaveBeenCalledTimes(1)
    expect(getPracticePackMock).toHaveBeenCalledWith('t-1', expect.any(AbortSignal))
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      '/threads/t-1?tab=challenge&item=item-2',
    )
  })

  it('does not count unsubmitted drafts as completed and does not label hint assistance as mastery', async () => {
    window.localStorage.setItem(
      'zhifan.practice-draft:v1:local:thread:t-1:pack-home-949',
      JSON.stringify({ version: 1, picks: { 'item-2': ['A'] }, texts: { 'item-4': '未提交草稿' } }),
    )
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3', 'item-4'], {
        'item-1': makeSubmitted('item-1', {
          hintUsed: true,
          hintState: {
            state: 'shown',
            source: 'practice_pack',
            scope: { kind: 'practice_pack_group', groupScoped: true },
          },
        }),
        'item-3': makeSubmitted('item-3', { result: 'wrong', wrongOrHint: true }),
      }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 2 / 4 题'))
    expect(hero.textContent).not.toMatch(/掌握|100%/)
    expect(hero.textContent).not.toMatch(/全部作答/)
    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      '/threads/t-1?tab=challenge&item=item-2',
    )
  })

  it('offers the summary when every item is submitted instead of restarting at question 1', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3', 'item-4'], {
        'item-1': makeSubmitted('item-1'),
        'item-2': makeSubmitted('item-2'),
        'item-3': makeSubmitted('item-3'),
        'item-4': makeSubmitted('item-4'),
      }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() =>
      expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 4 / 4 题'),
    )
    expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent(/小结/)
    expect(hero.textContent).not.toMatch(/掌握|100%/)
    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      '/threads/t-1?tab=challenge&summary=1',
    )
  })

  const fallbackCases: Array<{ name: string; response: () => Promise<PracticePackReadResponse> }> = [
    {
      name: 'missing pack',
      response: async () => ({
        threadId: 't-1',
        unitId: null,
        status: 'missing',
        pack: null,
        reason: 'not_generated',
        submissions: {},
      }),
    },
    {
      name: 'failed read',
      response: async () => { throw new Error('读取题包失败') },
    },
    {
      name: 'thread identity mismatch',
      response: async () =>
        readyPackResponse('other-thread', ['item-1', 'item-2'], {
          'item-1': makeSubmitted('item-1'),
        }),
    },
    {
      name: 'target identity mismatch',
      response: async () => ({
        ...readyPackResponse('t-1', ['item-1', 'item-2'], { 'item-1': makeSubmitted('item-1') }),
        unitId: 'unit-other',
      }),
    },
  ]
  it.each(fallbackCases)('keeps the plain study thread entry for $name without fabricating progress', async ({ response }) => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [
        makeSummaryThread('t-1', {
          sourceRef: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        }),
      ],
      nextCursor: null,
    })
    getPracticePackMock.mockImplementation(response)

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByTestId('today-suggestion-progress')).toBeNull())
    expect(getPracticePackMock).toHaveBeenCalledWith('t-1', expect.any(AbortSignal))
    expect(generatePracticePackMock).not.toHaveBeenCalled()

    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/t-1')
    expect(screen.getByTestId('route-probe').textContent).toBe('/threads/t-1')
  })

  it('keeps the plain entry while loading, aborts stale reads, and never fabricates progress', async () => {
    const pending = deferred<PracticePackReadResponse>()
    let capturedSignal: AbortSignal | undefined
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    getPracticePackMock.mockImplementation((_threadId, signal) => {
      capturedSignal = signal
      return pending.promise
    })

    const first = renderTodayDesk()
    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledTimes(1))
    expect(screen.queryByTestId('today-suggestion-progress')).toBeNull()
    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe').textContent).toBe('/threads/t-1')

    first.unmount()
    expect(capturedSignal?.aborted).toBe(true)
  })

  it('reads the pack only for the main recommended thread and never batches or generates', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [
        makeSummaryThread('t-1'),
        makeSummaryThread('t-2'),
        makeSummaryThread('t-3'),
      ],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2'], {
        'item-1': makeSubmitted('item-1'),
      }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 2 题'))
    expect(getPracticePackMock).toHaveBeenCalledTimes(1)
    expect(getPracticePackMock.mock.calls[0]?.[0]).toBe('t-1')
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('defers to an existing due review recommendation without reading any thread pack', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-1',
        targetKind: 'unit',
        learningUnitId: 'lu-1',
        objectiveVersionId: null,
        unitTitle: '到期复查卡片',
        dueAt: '2026-12-18T00:00:00Z',
        coverage: null,
        materialState: 'current',
      }],
      remainingToday: 1,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('到期复查卡片')
    await waitFor(() => expect(screen.getByTestId('today-due-list')).toBeInTheDocument())
    expect(getPracticePackMock).not.toHaveBeenCalled()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('ignores an out-of-order stale pack response after the recommended thread changes', async () => {
    const slowA = deferred<PracticePackReadResponse>()
    const fastB = deferred<PracticePackReadResponse>()
    listStudyThreadsMock
      .mockResolvedValueOnce({ threads: [makeSummaryThread('t-a')], nextCursor: null })
      .mockResolvedValueOnce({ threads: [makeSummaryThread('t-b')], nextCursor: null })
    getPracticePackMock.mockImplementation((threadId) =>
      threadId === 't-a' ? slowA.promise : fastB.promise,
    )

    renderTodayDesk()
    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('线程 t-a')
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledWith('t-a', expect.any(AbortSignal)))

    act(() => {
      notifyStudyThreadsChanged()
    })
    await waitFor(() => expect(hero).toHaveTextContent('线程 t-b'))
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledWith('t-b', expect.any(AbortSignal)))

    await act(async () => {
      fastB.resolve(
        readyPackResponse('t-b', ['item-b1', 'item-b2'], {
          'item-b1': makeSubmitted('item-b1'),
        }),
      )
      await Promise.resolve()
    })
    await waitFor(() =>
      expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 2 题'),
    )

    await act(async () => {
      slowA.resolve(
        readyPackResponse('t-a', ['item-a1', 'item-a2'], {
          'item-a1': makeSubmitted('item-a1'),
          'item-a2': makeSubmitted('item-a2'),
        }),
      )
      await Promise.resolve()
    })
    expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 2 题')
    expect(within(hero).getByTestId('today-suggestion-progress')).not.toHaveTextContent(/全部作答/)
    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      '/threads/t-b?tab=challenge&item=item-b2',
    )
  })

  it('同时有到期复习和未完成实践时先给有依据的到期行动，再按用户选择回到真正未答题', async () => {
    window.localStorage.setItem(
      'zhifan.practice-draft:v1:local:thread:t-1:pack-home-949',
      JSON.stringify({ version: 1, picks: { 'item-2': ['A'] }, texts: {} }),
    )
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-due-1', targetKind: 'unit', learningUnitId: 'lu-1',
        objectiveVersionId: null, unitTitle: '到期复查卡片',
        dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1', {
        title: '分类练习',
        checkpointSummary: '已确认分类规则',
        nextAction: '补做剩余分类题',
        sourceRef: null,
        objectiveVersionId: null,
      })],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3'], {
        'item-1': makeSubmitted('item-1'),
      }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    expect(hero).toHaveTextContent('到期复查卡片')
    expect(within(hero).getByTestId('today-suggestion-basis')).toHaveTextContent(/到期/)
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent(/提交这张卡/)
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent(/跳过或延后/)
    expect(within(hero).queryByTestId('today-suggestion-progress')).toBeNull()
    expect(getPracticePackMock).not.toHaveBeenCalled()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    expect(within(screen.getByTestId('today-due-list')).getByText('到期复查卡片')).toBeInTheDocument()

    fireEvent.click(within(hero).getByRole('button', { name: '换个安排' }))
    await waitFor(() => expect(hero).toHaveTextContent('分类练习'))
    await waitFor(() =>
      expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 3 题'),
    )
    expect(within(hero).getByTestId('today-suggestion-basis')).toHaveTextContent('上次断点：已确认分类规则')
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent('提交剩余 2 题')
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent(/草稿、跳过或延后不计为已作答/)
    expect(getPracticePackMock).toHaveBeenCalledTimes(1)
    expect(getPracticePackMock).toHaveBeenCalledWith('t-1', expect.any(AbortSignal))
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    expect(within(screen.getByTestId('today-due-list')).getByText('到期复查卡片')).toBeInTheDocument()

    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe')).toHaveTextContent('/threads/t-1?tab=challenge&item=item-2')
  })

  it('没有目标或可用题包时仍给出真实断点与完成标准，不生成题包', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-zero', {
        title: '整理测试目录',
        checkpointSummary: '已列出测试目录文件',
        nextAction: '按扩展名分类文件',
        objectiveVersionId: null,
        sourceRef: null,
      })],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue({
      threadId: 't-zero',
      unitId: null,
      status: 'missing',
      pack: null,
      reason: 'not_generated',
      submissions: {},
    })

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledTimes(1))
    expect(hero).toHaveTextContent('整理测试目录')
    expect(within(hero).getByTestId('today-suggestion-basis')).toHaveTextContent('上次断点：已列出测试目录文件')
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent('完成这一步：按扩展名分类文件')
    expect(within(hero).queryByTestId('today-suggestion-progress')).toBeNull()
    expect(generatePracticePackMock).not.toHaveBeenCalled()
    fireEvent.click(within(hero).getByRole('button', { name: '继续学习' }))
    expect(screen.getByTestId('route-probe').textContent).toBe('/threads/t-zero')
  })

  it('延后的到期卡保持延后，不冒充已作答或其他进度', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [], remainingToday: 2, deferredReason: 'daily_limit', recoverableItems: [], needsReviewItems: [],
    })
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-defer', { title: '复习线程', nextAction: '再做一题' })],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-defer', ['a', 'b'], { a: makeSubmitted('a') }),
    )

    renderTodayDesk()

    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() =>
      expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 2 题'),
    )
    expect(within(hero).getByTestId('today-suggestion-completion')).toHaveTextContent('提交剩余 1 题')
    expect(screen.getByTestId('today-due-preview-note')).toHaveTextContent(/其余延后/)
    expect(hero.textContent).not.toMatch(/全部作答|已完成/)
  })

  it('刷新后只重读主推荐线程的已有题包，不生成也不逐线程读取', async () => {
    listStudyThreadsMock.mockResolvedValue({
      threads: [makeSummaryThread('t-1'), makeSummaryThread('t-2'), makeSummaryThread('t-3')],
      nextCursor: null,
    })
    getPracticePackMock.mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2'], {
        'item-1': makeSubmitted('item-1'),
      }),
    )

    const first = renderTodayDesk()
    const hero = await screen.findByRole('region', { name: '现在先做' })
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledTimes(1))
    expect(within(hero).getByTestId('today-suggestion-progress')).toHaveTextContent('已作答 1 / 2 题')
    first.unmount()

    renderTodayDesk()
    await waitFor(() => expect(getPracticePackMock).toHaveBeenCalledTimes(2))
    expect(getPracticePackMock.mock.calls.map((call) => call[0])).toEqual(['t-1', 't-1'])
    expect(generatePracticePackMock).not.toHaveBeenCalled()
  })

  it('deduplicates duplicate schedules, duplicate scope sessions, and overlapping unit due cards on the home desk', async () => {
    workspaceStore.reset()
    getTodayReviewsMock.mockResolvedValue({
      items: [{
        cardId: 'card-u1',
        targetKind: 'unit',
        learningUnitId: 'u-1',
        objectiveVersionId: null,
        unitTitle: '单元一到期卡',
        dueAt: '2026-12-18T00:00:00Z',
        coverage: null,
        materialState: 'current',
      }],
      remainingToday: 1,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock.mockResolvedValue([
      makeCheck(1, {
        scheduleId: 'sch-future',
        sessionId: 'rs-check',
        dueStatus: 'future',
        dueAt: '2026-12-20T00:00:00Z',
        title: '排期概念',
      }),
      makeCheck(2, {
        scheduleId: 'sch-due',
        sessionId: 'rs-check',
        dueStatus: 'due',
        dueAt: '2026-12-18T00:00:00Z',
        title: '排期概念',
      }),
      makeCheck(3, {
        scheduleId: 'sch-u1',
        sessionId: 'rs-u1',
        scopeKind: 'resource_section',
        scope: { documentId: 'doc-1', unitId: 'u-1', title: '单元一重复排期' },
        title: '单元一重复排期',
      }),
      makeCheck(4, {
        scheduleId: 'sch-later-only',
        sessionId: 'rs-later-only',
        dueStatus: 'future',
        dueAt: '2026-12-21T00:00:00Z',
        title: '未来排期会话',
      }),
    ])
    listReviewSessionsMock.mockResolvedValue([
      {
        ...makeReviewSession(10, 'prepared'),
        id: 'rs-later-only',
        title: '未来排期会话',
      },
      {
        ...makeReviewSession(11, 'prepared'),
        id: 'rs-u1-open',
        scopeKind: 'resource_section',
        scope: { documentId: 'doc-1', unitId: 'u-1', title: '单元一重复会话' },
        title: '单元一重复会话',
      },
      {
        ...makeReviewSession(12, 'prepared'),
        id: 'rs-dup-prep',
        scopeKind: 'note',
        scope: { noteId: 'note-dup', title: '重复笔记' },
        title: '重复笔记旧',
        updatedAt: '2026-12-19T00:00:00Z',
      },
      {
        ...makeReviewSession(13, 'active'),
        id: 'rs-dup-active',
        scopeKind: 'note',
        scope: { noteId: 'note-dup', title: '重复笔记' },
        title: '重复笔记进行中',
        updatedAt: '2026-12-18T00:00:00Z',
      },
    ])

    renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日复习 · 3 项' })).toBeInTheDocument()
    expect(within(screen.getByTestId('today-due-list')).getAllByRole('listitem')).toHaveLength(1)
    expect(within(screen.getByTestId('today-check-list')).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByTestId('today-check-list')).toHaveTextContent('排期概念')
    const reviewList = screen.getByTestId('today-review-list')
    expect(within(reviewList).getAllByRole('listitem')).toHaveLength(1)
    expect(reviewList).toHaveTextContent('重复笔记进行中')
    expect(within(screen.getByTestId('today-other-checks')).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByTestId('today-other-checks')).toHaveTextContent('未来排期会话')

    fireEvent.click(within(reviewList).getByRole('button'))
    await waitFor(() => expect(screen.getByTestId('route-probe')).toHaveTextContent('/learning'))
    const contents = Object.values(workspaceStore.getSnapshot().layout.panes).flatMap((pane) =>
      pane.tabs.map((tab) => tab.content),
    )
    expect(contents).toEqual([{ kind: 'review', id: 'rs-dup-active' }])
  })
})

describe('TodayDeskPage 需回看队列刷新（#1079）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    resetPaletteRecentCache()
    listReviewSessionsMock.mockResolvedValue([])
    listTodayChecksMock.mockResolvedValue([])
    listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
    getPracticePackMock.mockResolvedValue({
      threadId: '',
      unitId: null,
      status: 'missing',
      pack: null,
      submissions: {},
    })
    generatePracticePackMock.mockReset()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: false })
  })

  it('独立复测核销后重新打开 Today 不再显示该需回看条目', async () => {
    getTodayReviewsMock.mockResolvedValueOnce({
      items: [],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [],
      needsReviewItems: [{
        threadId: 'thread-1',
        threadTitle: '函数定义复习',
        itemId: 'item-1',
        promptSummary: '函数定义必须同时满足哪一组要求？',
        needsReview: true,
        lastRevealedAt: '2026-03-01T08:00:00+00:00',
      }],
    })
    const first = renderTodayDesk()
    expect(await screen.findByTestId('today-needs-review-list')).toHaveTextContent(
      '函数定义必须同时满足哪一组要求？',
    )
    first.unmount()

    getTodayReviewsMock.mockResolvedValueOnce({
      items: [],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [],
      needsReviewItems: [],
    })
    renderTodayDesk()
    expect(await screen.findByRole('heading', { name: '今天' })).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('today-needs-review-list')).not.toBeInTheDocument()
    })
  })
})
