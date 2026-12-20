import { fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createDueRecall, submitAnswer } from '@/lib/api'
import { publishReviewCount, resetPaletteRecentCache, useReviewCount } from '@/lib/chrome/palette-recent-cache'
import { notifyUnitReleaseChanged } from '@/lib/study-thread/release-badge'
import { generateDueReviewVariant, getDueReviewTarget, getTodayReviews, type DueReviewTarget } from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks, type ReviewSession, type TodayCheckItem } from '@/lib/clients/review'
import { listStudyThreads, type StudyThreadSummary } from '@/lib/clients/study-threads'
import { DueReviewPage } from './DueReviewPage'

vi.mock('@/lib/api', () => ({ createDueRecall: vi.fn(), submitAnswer: vi.fn() }))
vi.mock('@/lib/study-thread/release-badge', () => ({ notifyUnitReleaseChanged: vi.fn() }))
vi.mock('@/lib/clients/release', () => ({
  generateDueReviewVariant: vi.fn(),
  getDueReviewTarget: vi.fn(),
  getTodayReviews: vi.fn(),
}))
vi.mock('@/lib/clients/review', () => ({
  listTodayChecks: vi.fn(),
  listReviewSessions: vi.fn(),
}))
vi.mock('@/lib/clients/study-threads', () => ({
  listStudyThreads: vi.fn(),
}))

const getTargetMock = vi.mocked(getDueReviewTarget)
const getQueueMock = vi.mocked(getTodayReviews)
const listTodayChecksMock = vi.mocked(listTodayChecks)
const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listStudyThreadsMock = vi.mocked(listStudyThreads)
const submitMock = vi.mocked(submitAnswer)
const notifyUnitReleaseChangedMock = vi.mocked(notifyUnitReleaseChanged)

function target(overrides: Partial<DueReviewTarget> = {}): DueReviewTarget {
  return {
    cardId: 'card-1',
    targetKind: 'unit',
    learningUnitId: 'u1',
    objectiveVersionId: null,
    unitTitle: '水的沸点',
    dueAt: '2026-01-02T00:00:00Z',
    question: {
      id: 'q-1',
      learningUnitId: 'u1',
      type: 'judgment',
      interactionMode: 'text',
      stem: '命题：水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。',
      options: [],
      difficulty: null,
    },
    selectionReason: 'unseen',
    noQuestionReason: null,
    preparation: {
      variant: { available: true, unavailableReason: null, message: null },
      recall: { available: true, unavailableReason: null, message: null },
    },
    materialState: 'current',
    availability: 'answerable',
    recovery: null,
    ...overrides,
  }
}

function answerResult() {
  return {
    attemptId: 'attempt-1',
    result: 'correct' as const,
    missingPoints: [],
    errorReason: '',
    weaknessItemId: null,
    evaluation: {},
    explanation: '回答正确',
    sourceRefs: [],
    observation: undefined,
  }
}

function NavigateProbe() {
  const navigate = useNavigate()
  return (
    <button type="button" data-testid="go-card-2" onClick={() => navigate('/review/due/card-2')}>
      换一张卡
    </button>
  )
}

function RecallLocation() {
  return <p>{window.decodeURIComponent(useLocation().search)}</p>
}

function threadSummary(overrides: Partial<StudyThreadSummary> = {}): StudyThreadSummary {
  return {
    id: 'thread-1',
    title: '学习线程',
    problemStatement: '问题',
    checkpointSummary: null,
    nextAction: null,
    revision: 1,
    sourceRef: { documentId: 'doc-1', learningUnitId: 'u1' },
    noteId: null,
    conversationId: null,
    reviewSessionId: null,
    objectiveVersionId: null,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    schedule: null,
    ...overrides,
  }
}

type InitialEntry = string | { pathname: string; state?: Record<string, unknown> }

function renderPage(initialEntry: InitialEntry = '/review/due/card-1') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <NavigateProbe />
      <Routes>
        <Route path="/review/due/:cardId" element={<DueReviewPage />} />
        <Route path="/recall/:documentId/:unitId" element={<RecallLocation />} />
        <Route path="/" element={<p>今日学习台</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  resetPaletteRecentCache()
  vi.clearAllMocks()
  getTargetMock.mockImplementation((cardId: string) => Promise.resolve(
    target({ cardId, unitTitle: cardId === 'card-2' ? '第二张卡' : '水的沸点' }),
  ))
  getQueueMock.mockResolvedValue({
    items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
  })
  listTodayChecksMock.mockResolvedValue([])
  listReviewSessionsMock.mockResolvedValue([])
  listStudyThreadsMock.mockResolvedValue({ threads: [], nextCursor: null })
  submitMock.mockResolvedValue(answerResult())
})

describe('DueReviewPage', () => {
  describe('回到学习线程回链', () => {
    beforeEach(() => {
      window.localStorage.clear()
    })

    it('默认显示路由 state.threadId 指向的学习线程回链', async () => {
      renderPage({ pathname: '/review/due/card-1', state: { threadId: 'thread-route' } })
      await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

      const link = screen.getByTestId('due-review-back-to-thread')
      expect(link).toHaveTextContent('回到学习线程')
      expect(link).toHaveAttribute('href', '/threads/thread-route')
      expect(listStudyThreadsMock).not.toHaveBeenCalled()
    })

    it('默认按 learningUnitId 匹配活跃学习线程并显示回链', async () => {
      listStudyThreadsMock.mockResolvedValue({
        threads: [
          threadSummary({ id: 'thread-other', sourceRef: { documentId: 'doc-2', learningUnitId: 'u2' } }),
          threadSummary({ id: 'thread-match', sourceRef: { documentId: 'doc-1', learningUnitId: 'u1' } }),
        ],
        nextCursor: null,
      })
      renderPage()
      await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

      const link = await screen.findByTestId('due-review-back-to-thread')
      expect(link).toHaveAttribute('href', '/threads/thread-match')
      expect(listStudyThreadsMock).toHaveBeenCalledWith(expect.objectContaining({ limit: 50 }))
    })

    it('无匹配学习线程时不渲染回链', async () => {
      listStudyThreadsMock.mockResolvedValue({
        threads: [threadSummary({ id: 'thread-other', sourceRef: { documentId: 'doc-2', learningUnitId: 'u2' } })],
        nextCursor: null,
      })
      renderPage()
      await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
      await waitFor(() => expect(listStudyThreadsMock).toHaveBeenCalled())

      expect(screen.queryByTestId('due-review-back-to-thread')).not.toBeInTheDocument()
      expect(screen.queryByRole('link', { name: '回到学习线程' })).not.toBeInTheDocument()
    })

    it('匹配请求失败时不渲染回链', async () => {
      listStudyThreadsMock.mockRejectedValue(new Error('线程读取失败'))
      renderPage()
      await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
      await waitFor(() => expect(listStudyThreadsMock).toHaveBeenCalled())

      expect(screen.queryByTestId('due-review-back-to-thread')).not.toBeInTheDocument()
    })
  })


  it('announces only the card round finished and points to the 2 remaining mixed review items', async () => {
    const checkS: TodayCheckItem = {
      scheduleId: 'sch-s',
      sessionId: 'session-s',
      dueAt: '2026-12-18T00:00:00Z',
      dueStatus: 'due',
      state: 'scheduled',
      revision: 1,
      scopeKind: 'concept',
      scope: { conceptId: 'concept-s', label: '排期 S' },
      title: '排期 S',
      sessionState: 'active',
      sourceStatus: 'ready',
      threadId: null,
      mastery: null,
      capabilityConclusion: null,
    }
    const sessionS: ReviewSession = {
      id: 'session-s', scopeKind: 'concept', scope: { conceptId: 'concept-s', label: '排期 S' },
      state: 'active', revision: 1, activityId: null, title: '排期 S',
      createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
      startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
    }
    const sessionT: ReviewSession = {
      ...sessionS, id: 'session-t', scope: { conceptId: 'concept-t', label: '会话 T' }, title: '会话 T',
    }
    listTodayChecksMock.mockResolvedValue([checkS])
    listReviewSessionsMock.mockResolvedValue([sessionS, sessionT])
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('本轮到期卡已完成')).toBeInTheDocument()
    expect(await screen.findByTestId('due-review-remaining-arrangements')).toHaveTextContent(/2 项/)
    expect(screen.getByRole('link', { name: '返回剩余安排' })).toHaveAttribute('href', '/')
    expect(screen.queryByText(/今天.*完成|全部.*完成/)).not.toBeInTheDocument()
  })

  it('shows only the return entry when the remaining count is unknown, then retries reads without resubmitting', async () => {
    publishReviewCount(0, 2)
    const { result } = renderHook(useReviewCount)
    const sessionS: ReviewSession = {
      id: 'session-s', scopeKind: 'concept', scope: { conceptId: 'concept-s', label: '会话 S' },
      state: 'active', revision: 1, activityId: null, title: '会话 S',
      createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
      startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
    }
    listTodayChecksMock.mockResolvedValue([])
    listReviewSessionsMock
      .mockRejectedValueOnce(new Error('会话读取失败'))
      .mockResolvedValueOnce([sessionS])
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('本轮到期卡已完成')).toBeInTheDocument()
    expect(await screen.findByTestId('due-review-partial-error')).toHaveTextContent(/剩余安排暂时无法读取|部分复习安排暂时无法读取/)
    expect(screen.queryByTestId('due-review-remaining')).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining-arrangements')).not.toBeInTheDocument()
    expect(screen.queryByText(/剩余 0 张卡|还有 2 项/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '回到今天' })).toHaveAttribute('href', '/')
    expect(result.current).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByTestId('due-review-remaining-arrangements')).toHaveTextContent(/1 项/)
    expect(result.current).toBe(1)
    expect(submitMock).toHaveBeenCalledTimes(1)
  })

  it('moves through loading, answering and feedback as exclusive phases', async () => {
    renderPage()
    expect(screen.getByRole('heading', { name: '到期复习' })).toBeInTheDocument()
    expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'loading')

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
    expect(screen.getByText('未见过的题')).toBeInTheDocument()
    expect(screen.getByText(target().question?.stem ?? '')).toBeInTheDocument()
    expect(screen.getByTestId('due-review-answer-area')).toBeInTheDocument()
    expect(screen.getByTestId('due-review-answer')).toHaveAttribute('id', 'due-review-answer')

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'submitting')

    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(1))
    expect(submitMock).toHaveBeenCalledWith(
      'q-1', '正确', undefined, undefined, expect.any(String),
      { cardId: 'card-1', dueAt: '2026-01-02T00:00:00Z' },
    )
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'feedback'))
    expect(screen.getByTestId('due-review-verdict')).toHaveTextContent('正确')
    expect(await screen.findByTestId('due-review-remaining')).toHaveTextContent('本轮剩余 0 张卡')
    expect(screen.getByText('本轮到期卡已完成')).toBeInTheDocument()
    expect(getQueueMock).toHaveBeenCalledTimes(1)
  })

  it('keeps saved feedback when the post-submit queue read fails', async () => {
    getQueueMock.mockRejectedValueOnce(new Error('队列不可达'))
    renderPage()
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'feedback'))
    expect(screen.getByTestId('due-review-verdict')).toHaveTextContent('正确')
    expect(await screen.findByTestId('due-review-queue-error')).toHaveTextContent('作答已保存')
    expect(screen.queryByText('提交失败')).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByText('本轮到期卡已完成')).toBeInTheDocument()
    expect(getQueueMock).toHaveBeenCalledTimes(2)
    expect(submitMock).toHaveBeenCalledTimes(1)
  })

  it('retains other review items across a failed queue refresh without resubmitting the answer', async () => {
    publishReviewCount(2, 1)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(3)
    getQueueMock.mockRejectedValueOnce(new Error('队列不可达')).mockResolvedValueOnce({
      items: [{ ...target({ cardId: 'card-2', unitTitle: '第二张卡' }), coverage: null }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock.mockResolvedValue([{
      scheduleId: 'sch-other', sessionId: 'session-other', dueAt: '2026-12-18T00:00:00Z',
      dueStatus: 'due', state: 'scheduled', revision: 1, scopeKind: 'concept',
      scope: { conceptId: 'concept-other', label: '另一项安排' }, title: '另一项安排',
      sessionState: 'active', sourceStatus: 'ready', threadId: null, mastery: null,
      capabilityConclusion: null,
    }])
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    const retry = await screen.findByRole('button', { name: '重试读取' })
    expect(result.current).toBeNull()
    fireEvent.click(retry)
    expect(await screen.findByTestId('due-review-remaining')).toHaveTextContent('本轮剩余 1 张卡')
    expect(result.current).toBe(2)
    expect(submitMock).toHaveBeenCalledTimes(1)
  })

  it('uses the refreshed queue, resets the answer, then distinguishes the daily limit from all work being done', async () => {
    getQueueMock.mockResolvedValueOnce({
      items: [{ ...target({ cardId: 'card-2', unitTitle: '第二张卡' }), coverage: null }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    }).mockResolvedValueOnce({
      items: [], remainingToday: 0, deferredReason: 'daily_limit', recoverableItems: [], needsReviewItems: [],
    })
    const { result } = renderHook(useReviewCount)
    renderPage()
    const first = await screen.findByLabelText('你的答案')
    fireEvent.change(first, { target: { value: '正确' } })
    fireEvent.keyDown(first, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(submitMock).not.toHaveBeenCalled()
    fireEvent.keyDown(first, { key: 'Enter', ctrlKey: true })
    const next = await screen.findByRole('link', { name: '下一张' })
    expect(next).toHaveAttribute('href', '/review/due/card-2')
    // 从深链进入时还没有完整的首页汇总，不能把到期卡数当作全局总数。
    expect(result.current).toBeNull()
    expect(screen.getByTestId('due-review-verdict')).toHaveTextContent('正确')
    fireEvent.click(next)
    const second = await screen.findByLabelText('你的答案')
    expect(second).toHaveValue('')
    expect(screen.getByRole('heading', { name: '第二张卡' })).toBeInTheDocument()
    fireEvent.change(second, { target: { value: '错误' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('已达到今日复习上限')).toBeInTheDocument()
    expect(screen.queryByText('本轮到期卡已完成')).not.toBeInTheDocument()
    expect(screen.getByTestId('due-review-remaining')).toHaveTextContent('部分项目已延后')
    expect(screen.queryByRole('link', { name: '下一张' })).not.toBeInTheDocument()
    expect(submitMock.mock.calls[1][5]).toMatchObject({ cardId: 'card-2' })
    fireEvent.click(screen.getByRole('link', { name: '回到今天' }))
    expect(await screen.findByText('今日学习台')).toBeInTheDocument()
  })

  it('does not link back to the just answered card when it is still due', async () => {
    getQueueMock.mockResolvedValue({
      items: [{ ...target(), coverage: null }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByText('这张卡仍在复习队列中')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '下一张' })).not.toBeInTheDocument()
    expect(screen.queryByText('本轮到期卡已完成')).not.toBeInTheDocument()
  })

  it('uses one idempotency key for rapid repeated clicks', async () => {
    let releaseSubmit: (value: ReturnType<typeof answerResult>) => void = () => {}
    submitMock.mockImplementationOnce(
      () => new Promise((resolve) => { releaseSubmit = resolve }),
    )
    renderPage()
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    const button = screen.getByRole('button', { name: '提交答案' })
    fireEvent.click(button)
    fireEvent.click(button)
    expect(submitMock).toHaveBeenCalledTimes(1)
    releaseSubmit(answerResult())

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'feedback'))
    expect(submitMock.mock.calls[0][4]).toBeTruthy()
  })

  it('keeps the key across a network retry and renews it after an edit', async () => {
    submitMock
      .mockRejectedValueOnce(new Error('网络中断'))
      .mockResolvedValueOnce(answerResult())
    renderPage()
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

    const input = screen.getByLabelText('你的答案')
    fireEvent.change(input, { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(1))
    await screen.findByRole('alert')

    fireEvent.change(input, { target: { value: '错误' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(2))
    expect(submitMock.mock.calls[1][4]).not.toBe(submitMock.mock.calls[0][4])
  })

  it('answers a material-free objective target and offers no unit-only preparation', async () => {
    getTargetMock.mockResolvedValue(target({
      cardId: 'card-1',
      targetKind: 'objective',
      learningUnitId: null,
      objectiveVersionId: 'ov-1',
      unitTitle: '回忆三个必要条件',
      question: {
        id: 'q-free',
        learningUnitId: null,
        type: 'retrieval',
        interactionMode: 'text',
        stem: '写出函数定义的三个必要条件。',
        options: [],
        difficulty: null,
      },
      selectionReason: 'unseen',
      preparation: {
        variant: {
          available: false,
          unavailableReason: 'NO_MATERIAL_SOURCE',
          message: '换境题要基于单元原文换一个新情境；这个目标没有资料，所以不提供换境题。',
        },
        recall: {
          available: false,
          unavailableReason: 'NO_MATERIAL_SOURCE',
          message: '闭卷自查要用单元原文做自比对的参考；这个目标没有资料，所以不提供闭卷自查。',
        },
      },
    }))
    submitMock.mockResolvedValue(answerResult())
    getQueueMock.mockResolvedValue({
      items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    renderPage()

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
    // 无资料目标没有单元，换境题与闭卷自查都需要单元原文，所以都不出现；
    // 但理由要先说出来（#719），而不是让读者点一下才收到 409。
    expect(screen.queryByRole('button', { name: '生成换境题' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '闭卷自查' })).not.toBeInTheDocument()
    const preparation = screen.getByTestId('due-review-preparation')
    expect(preparation).toHaveAttribute('data-preparation', 'unavailable')
    expect(preparation).toHaveTextContent('换境题要基于单元原文')
    expect(preparation).toHaveTextContent('闭卷自查要用单元原文')
    expect(screen.getByText('回忆三个必要条件')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '定义域、对应法则、值域' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(1))
    expect(submitMock).toHaveBeenCalledWith(
      'q-free', '定义域、对应法则、值域', undefined, undefined, expect.any(String),
      { cardId: 'card-1', dueAt: '2026-01-02T00:00:00Z' },
    )
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'feedback'))
    // 没有单元就不发单元徽标刷新事件。
    expect(notifyUnitReleaseChangedMock).not.toHaveBeenCalled()
  })

  it('does not write or consume a card when the target has no question', async () => {
    getTargetMock.mockResolvedValue(target({
      question: null, selectionReason: null, noQuestionReason: 'no_question',
    }))
    renderPage()

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'no_question'))
    expect(screen.queryByRole('button', { name: '提交答案' })).not.toBeInTheDocument()
    expect(submitMock).not.toHaveBeenCalled()
    expect(getQueueMock).not.toHaveBeenCalled()
  })

  it('opens a source-bound recall when model generation is unavailable', async () => {
    vi.mocked(generateDueReviewVariant).mockRejectedValueOnce(new Error('还没有可用的模型'))
    vi.mocked(createDueRecall).mockResolvedValueOnce({
      questionId: 'recall-q', documentId: 'doc', learningUnitId: 'u1', contentRevisionId: 'rev',
      instrumentSnapshotId: 'snapshot', generationPath: 'source_bound_recall_v1',
      stem: '闭卷复述', interactionMode: 'text',
    })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: '生成换境题' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('还没有可用的模型')
    expect(screen.getByText(target().question?.stem ?? '')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '闭卷自查' }))
    expect(await screen.findByText('?questionId=recall-q&cardId=card-1&dueAt=2026-01-02T00:00:00Z')).toBeInTheDocument()
    expect(createDueRecall).toHaveBeenCalledWith({ cardId: 'card-1', expectedReviewDueAt: target().dueAt })
    expect(submitMock).not.toHaveBeenCalled()
  })

  it('delivers one variant through the same answer form', async () => {
    const baseQuestion = target().question
    if (!baseQuestion) throw new Error('missing fixture question')
    vi.mocked(generateDueReviewVariant).mockResolvedValueOnce(target({
      selectionReason: 'transfer', question: { ...baseQuestion, id: 'variant-1', stem: '新的情境题' },
    }))
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: '生成换境题' }))
    expect(await screen.findByText('新的情境题')).toBeInTheDocument()
    expect(screen.getByText('换境题')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(submitMock).toHaveBeenCalledWith(
      'variant-1', '正确', undefined, undefined, expect.any(String),
      { cardId: 'card-1', dueAt: target().dueAt },
    )
  })

  it('keeps an exit route on every phase and shows a failed submission error', async () => {
    submitMock.mockRejectedValueOnce(new Error('这张到期卡已变化'))
    renderPage()

    const exit = await screen.findByTestId('due-review-exit')
    expect(exit).toHaveAttribute('href', '/')
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('这张到期卡已变化')
    expect(screen.getByTestId('due-review-exit')).toBeInTheDocument()
  })

  it('does not let an old card submit overwrite the newly opened card', async () => {
    let releaseSubmit: (value: ReturnType<typeof answerResult>) => void = () => {}
    submitMock.mockImplementationOnce(
      () => new Promise((resolve) => { releaseSubmit = resolve }),
    )
    renderPage()
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    fireEvent.click(screen.getByTestId('go-card-2'))
    await waitFor(() => expect(screen.getByText('第二张卡')).toBeInTheDocument())

    releaseSubmit(answerResult())
    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(1))
    expect(getQueueMock).not.toHaveBeenCalled()
    expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering')
    expect(screen.queryByTestId('due-review-verdict')).not.toBeInTheDocument()
  })

  it('shows a reprocessed card as view_only with a safe link to the retained old reading', async () => {
    getTargetMock.mockResolvedValueOnce(target({
      availability: 'view_only',
      question: null,
      selectionReason: null,
      noQuestionReason: null,
      materialState: 'current',
      recovery: {
        reason: 'MATERIAL_CONTENT_CHANGED',
        message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
        documentId: 'doc-1',
        learningUnitId: 'u1',
        contentRevisionId: 'revision_old',
        canRead: true,
      },
      preparation: {
        variant: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
        },
        recall: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
        },
      },
    }))
    renderPage()

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'view_only'))
    expect(screen.getByTestId('due-review-view-only')).toHaveTextContent('仅可回看')
    expect(screen.getByTestId('due-review-view-only-reason')).toHaveTextContent('仅可回看旧版章节')
    expect(screen.getByTestId('due-review-old-reading')).toHaveAttribute('href', '/read/doc-1/u1')
    expect(screen.queryByTestId('due-review-answer-area')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '提交答案' })).not.toBeInTheDocument()
    expect(getQueueMock).not.toHaveBeenCalled()
  })

  it('keeps an unreadable retained card explicit and renders no dead reading link', async () => {
    getTargetMock.mockResolvedValueOnce(target({
      availability: 'view_only',
      question: null,
      selectionReason: null,
      noQuestionReason: null,
      materialState: 'current',
      recovery: {
        reason: 'SOURCE_NOT_READABLE',
        message: '资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。',
        documentId: 'doc-1',
        learningUnitId: 'u1',
        contentRevisionId: 'revision_old',
        canRead: false,
      },
      preparation: {
        variant: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。',
        },
        recall: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析，旧版正文已不可读；这张到期卡保留记录，但无法作答或回看。',
        },
      },
    }))
    renderPage()

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'view_only'))
    expect(screen.getByTestId('due-review-view-only')).toHaveTextContent('无法作答或回看')
    expect(screen.getByTestId('due-review-view-only')).not.toHaveTextContent('仅可回看')
    expect(screen.getByTestId('due-review-view-only-reason')).toHaveTextContent('无法作答或回看')
    expect(screen.queryByTestId('due-review-old-reading')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '回看旧版章节' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-answer-area')).not.toBeInTheDocument()
  })

  it('says a same-content reprocessed card is still answerable while showing the original task', async () => {
    getTargetMock.mockResolvedValueOnce(target({
      materialState: 'retained_same_content',
      availability: 'answerable',
      preparation: {
        variant: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析且内容一致；原到期任务仍可作答。',
        },
        recall: {
          available: false, unavailableReason: 'SOURCE_SUPERSEDED',
          message: '资料已重新解析且内容一致；原到期任务仍可作答。',
        },
      },
    }))
    renderPage()

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
    expect(screen.getByTestId('due-review-material-state')).toHaveTextContent('仍可作答')
    expect(screen.getByText(target().question?.stem ?? '')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交答案' })).toBeEnabled()
  })

  it('进度条暴露本轮复习进度 ARIA，作答与反馈相位反映不同进度', async () => {
    render(
      <MemoryRouter
        initialEntries={[{
          pathname: '/review/due/card-1',
          state: { reviewProgress: { current: 2, total: 4 } },
        }]}
      >
        <Routes>
          <Route path="/review/due/:cardId" element={<DueReviewPage />} />
          <Route path="/" element={<p>今日学习台</p>} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'answering'))
    const progressbar = screen.getByRole('progressbar', { name: '本轮复习进度' })
    expect(progressbar).toHaveAttribute('aria-valuemin', '0')
    expect(progressbar).toHaveAttribute('aria-valuemax', '4')
    expect(progressbar).toHaveAttribute('aria-valuenow', '1')
    expect(screen.getByText('2 / 4')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))
    await waitFor(() => expect(screen.getByTestId('due-review-phase')).toHaveAttribute('data-phase', 'feedback'))
    expect(screen.getByRole('progressbar', { name: '本轮复习进度' })).toHaveAttribute('aria-valuenow', '2')
  })

  it('does not show an exact remaining count when the session window is full, then retries reads without resubmitting', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    getQueueMock.mockResolvedValue({
      items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    const checkS: TodayCheckItem = {
      scheduleId: 'sch-s',
      sessionId: 'session-s',
      dueAt: '2026-12-18T00:00:00Z',
      dueStatus: 'due',
      state: 'scheduled',
      revision: 1,
      scopeKind: 'concept',
      scope: { conceptId: 'concept-s', label: '排期 S' },
      title: '排期 S',
      sessionState: 'active',
      sourceStatus: 'ready',
      threadId: null,
      mastery: null,
      capabilityConclusion: null,
    }
    const sessions = (count: number, includeS: boolean): ReviewSession[] => [
      ...(includeS ? [{
        id: 'session-s', scopeKind: 'concept' as const, scope: { conceptId: 'concept-s', label: '排期 S' },
        state: 'active' as const, revision: 1, activityId: null, title: '排期 S',
        createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
        startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
      }] : []),
      ...Array.from({ length: count - (includeS ? 1 : 0) }, (_, index) => ({
        id: `session-${includeS ? index + 2 : index + 1}`,
        scopeKind: 'concept' as const,
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared' as const, revision: 1, activityId: null, title: `会话 ${index + 1}`,
        createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
        startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
      })),
    ]
    listTodayChecksMock.mockResolvedValue([checkS])
    listReviewSessionsMock
      .mockResolvedValueOnce(sessions(20, false))
      .mockResolvedValueOnce(sessions(19, true))
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByText('本轮到期卡已完成')).toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining')).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining-arrangements')).not.toBeInTheDocument()
    expect(screen.queryByText(/剩余 0 张卡|还有 \d+ 项/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '回到今天' })).toHaveAttribute('href', '/')
    expect(screen.getByRole('button', { name: '重试读取' })).toBeInTheDocument()
    await waitFor(() => expect(result.current).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByTestId('due-review-remaining-arrangements')).toHaveTextContent(/19 项/)
    await waitFor(() => expect(result.current).toBe(19))
    expect(submitMock).toHaveBeenCalledTimes(1)
  })

  it('keeps the saved answer when a reread returns non-array checks, hides the exact total, and retries without resubmitting', async () => {
    publishReviewCount(2, 1)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(3)
    const sessionT: ReviewSession = {
      id: 'session-t', scopeKind: 'concept', scope: { conceptId: 'concept-t', label: '会话 T' },
      state: 'active', revision: 1, activityId: null, title: '会话 T',
      createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
      startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
    }
    listTodayChecksMock
      .mockResolvedValueOnce(null as unknown as TodayCheckItem[])
      .mockResolvedValueOnce([])
    listReviewSessionsMock.mockResolvedValue([sessionT])
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByTestId('due-review-verdict')).toHaveTextContent('正确')
    expect(await screen.findByTestId('due-review-partial-error')).toHaveTextContent(/部分复习安排暂时无法读取，剩余安排数量未知/)
    expect(screen.queryByTestId('due-review-remaining')).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining-arrangements')).not.toBeInTheDocument()
    expect(screen.queryByText(/剩余 0 张卡|还有 \d+ 项/)).not.toBeInTheDocument()
    await waitFor(() => expect(result.current).toBeNull())
    expect(submitMock).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByTestId('due-review-remaining-arrangements')).toHaveTextContent(/1 项/)
    await waitFor(() => expect(result.current).toBe(1))
    expect(submitMock).toHaveBeenCalledTimes(1)
  })

  it('keeps the saved answer and next due card when a reread returns non-array sessions, then retries without resubmitting', async () => {
    publishReviewCount(2, 1)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(3)
    const sessionS: ReviewSession = {
      id: 'session-s', scopeKind: 'concept', scope: { conceptId: 'concept-s', label: '会话 S' },
      state: 'active', revision: 1, activityId: null, title: '会话 S',
      createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z',
      startedAt: null, endedAt: null, mastery: null, capabilityConclusion: null,
    }
    getQueueMock.mockResolvedValue({
      items: [{
        ...target({ cardId: 'card-2', unitTitle: '第二张卡' }), coverage: null,
      }],
      remainingToday: 1, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    listTodayChecksMock.mockResolvedValue([])
    listReviewSessionsMock
      .mockResolvedValueOnce(null as unknown as ReviewSession[])
      .mockResolvedValueOnce([sessionS])
    renderPage()
    fireEvent.change(await screen.findByLabelText('你的答案'), { target: { value: '正确' } })
    fireEvent.click(screen.getByRole('button', { name: '提交答案' }))

    expect(await screen.findByTestId('due-review-verdict')).toHaveTextContent('正确')
    expect(await screen.findByText('接下来 · 第二张卡')).toBeInTheDocument()
    expect(await screen.findByTestId('due-review-partial-error')).toHaveTextContent(/部分复习安排暂时无法读取，剩余安排数量未知/)
    expect(screen.queryByTestId('due-review-remaining')).not.toBeInTheDocument()
    expect(screen.queryByTestId('due-review-remaining-arrangements')).not.toBeInTheDocument()
    expect(screen.queryByText(/剩余 0 张卡|还有 \d+ 项/)).not.toBeInTheDocument()
    await waitFor(() => expect(result.current).toBeNull())
    expect(submitMock).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByTestId('due-review-remaining')).toHaveTextContent('本轮剩余 1 张卡')
    await waitFor(() => expect(result.current).toBe(2))
    expect(submitMock).toHaveBeenCalledTimes(1)
  })
})
