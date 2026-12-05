import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { generateLearningUnits, getUnitsPolicy, uploadDocument } from '@/lib/api'
import { resetUnitsPolicyCache } from '@/lib/units-policy'
import { getTodayReviews } from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks, type ReviewSession, type TodayCheckItem } from '@/lib/clients/review'
import {
  createStudyThread,
  listStudyThreads,
  notifyStudyThreadsChanged,
  type CreateStudyThreadResult,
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
    createStudyThread: vi.fn(),
  }
})

const uploadDocumentMock = vi.mocked(uploadDocument)
const generateLearningUnitsMock = vi.mocked(generateLearningUnits)
const getTodayReviewsMock = vi.mocked(getTodayReviews)
const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listTodayChecksMock = vi.mocked(listTodayChecks)
const listStudyThreadsMock = vi.mocked(listStudyThreads)
const createStudyThreadMock = vi.mocked(createStudyThread)

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="route-probe">{loc.pathname}</output>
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

describe('TodayDeskPage (S1 + S2)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    listReviewSessionsMock.mockResolvedValue([])
    listTodayChecksMock.mockResolvedValue([])
    getTodayReviewsMock.mockResolvedValue({
      items: [], remainingToday: 0, deferredReason: null,
    })
    listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
    // 允许"立即拆章"的一侧：这些用例描述的是前端一步进入第 1 章的能力。
    // 开关在模块内缓存，先清缓存再给答案，否则同一文件里后面的用例会读到上一轮的值。
    resetUnitsPolicyCache()
    vi.mocked(getUnitsPolicy).mockResolvedValue({ onDemand: false })
  })

  it('renders quick-start bar, two body cards, empty states, and removes the long problem form', async () => {
    const { container } = renderTodayDesk()

    expect(await screen.findByRole('heading', { name: '今日学习台' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '今日 3 分钟复习' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '接着上次继续' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '全部记录' })).toHaveTextContent(/^全部记录$/)

    expect(screen.queryByText(/我现在卡在哪件事/)).not.toBeInTheDocument()
    expect(screen.getByText('今天暂时没有待复习项目。')).toBeInTheDocument()
    expect(screen.getByText(/还没有进行中的学习记录/)).toBeInTheDocument()

    const primaryButtons = Array.from(container.querySelectorAll('button, a')).filter((el) =>
      (el.getAttribute('class') ?? '').includes('bg-[var(--primary)]'),
    )
    expect(primaryButtons).toHaveLength(1)
    expect(primaryButtons[0]).toHaveTextContent('开始学习')
  })

  it('creates a thread directly from the quick-start topic input', async () => {
    createStudyThreadMock.mockResolvedValue(makeThreadResult('thread-quick-1', '理解红黑树旋转'))
    renderTodayDesk()

    const input = await screen.findByLabelText('想学的主题或问题')
    const submitBtn = screen.getByRole('button', { name: '开始学习' })
    expect(submitBtn).toBeDisabled()

    fireEvent.change(input, { target: { value: '理解红黑树旋转' } })
    expect(submitBtn).toBeEnabled()
    fireEvent.click(submitBtn)

    await waitFor(() => expect(createStudyThreadMock).toHaveBeenCalledTimes(1))
    expect(createStudyThreadMock).toHaveBeenCalledWith(
      expect.objectContaining({
        title: '理解红黑树旋转',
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
          dueAt: '2026-01-02T00:00:00Z', coverage: null,
        },
      ],
      remainingToday: 1,
      deferredReason: 'daily_limit',
    })

    renderTodayDesk()

    const sessions = await screen.findByTestId('today-review-list')
    expect(within(sessions).getByText('复查项目 1')).toBeInTheDocument()
    const dueList = await screen.findByTestId('today-due-list')
    expect(within(dueList).getByRole('link')).toHaveAttribute('href', '/review/due/card-1')
    expect(within(dueList).getByText('水的沸点')).toBeInTheDocument()
    expect(screen.getByText('今日待复习 1 项')).toBeInTheDocument()
    expect(screen.getByText('受每日复习上限限制，部分项目已延后。')).toBeInTheDocument()
    expect(screen.getByTestId('today-review-card').textContent).not.toMatch(/逾期|积压/)
  })

  it('shows #286 coverage for an objective target without turning it into a verdict', async () => {
    getTodayReviewsMock.mockResolvedValue({
      items: [
        {
          cardId: 'release:objective:ov-1', targetKind: 'objective', learningUnitId: null,
          objectiveVersionId: 'ov-1', unitTitle: '回忆三个必要条件',
          dueAt: '2026-01-02T00:00:00Z',
          coverage: { status: 'unknown', reasonCodes: ['material_set_source_revision_stale'] },
        },
        {
          cardId: 'release:objective:ov-2', targetKind: 'objective', learningUnitId: null,
          objectiveVersionId: 'ov-2', unitTitle: '写出定义域',
          dueAt: '2026-01-02T00:00:00Z',
          coverage: { status: 'observed', reasonCodes: [] },
        },
      ],
      remainingToday: 2,
      deferredReason: null,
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

    expect(await within(reviewCard).findByText('今天暂时没有待复习项目。')).toBeInTheDocument()
    expect(await within(continueCard).findByText(/还没有进行中的学习记录/)).toBeInTheDocument()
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
    const rows = within(list).getAllByRole('listitem')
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
    expect(screen.getByText('1 项已到期')).toBeInTheDocument()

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

    expect(await within(reviewCard).findByText('没有排期复习。')).toBeInTheDocument()
  })
})
