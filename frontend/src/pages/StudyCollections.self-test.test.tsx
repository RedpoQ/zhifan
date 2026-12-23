import { fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useSearchParams } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments, getLearningUnits } from '@/lib/api'
import { publishReviewCount, resetPaletteRecentCache, useReviewCount } from '@/lib/chrome/palette-recent-cache'
import { getTodayReviews, type TodayReviews } from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks, type ReviewSession, type TodayCheckItem } from '@/lib/clients/review'
import {
  getPracticePack,
  listStudyThreads,
  type PracticePack,
  type PracticePackReadResponse,
  type StudyThreadSummary,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import {
  createSelfTest,
  getSelfTest,
  startSelfTest,
  type SelfTestSession,
} from '@/lib/clients/self-tests'

import { PracticePage } from './StudyCollections'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getDocuments: vi.fn(), getLearningUnits: vi.fn() }
})

vi.mock('@/lib/clients/release', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/release')>()
  return { ...actual, getTodayReviews: vi.fn() }
})

vi.mock('@/lib/clients/review', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/review')>()
  return { ...actual, listTodayChecks: vi.fn(), listReviewSessions: vi.fn() }
})

vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return { ...actual, listStudyThreads: vi.fn(), getPracticePack: vi.fn() }
})

const emptyToday: TodayReviews = {
  items: [],
  remainingToday: 0,
  deferredReason: null,
  recoverableItems: [], needsReviewItems: [],
}

vi.mock('@/lib/clients/self-tests', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/self-tests')>()
  return {
    ...actual,
    createSelfTest: vi.fn(),
    getSelfTest: vi.fn(),
    startSelfTest: vi.fn(),
  }
})

function SearchProbe() {
  const [params] = useSearchParams()
  return <output data-testid="self-test-search">{params.get('selfTest') ?? ''}</output>
}

const activeSession: SelfTestSession = {
  id: 'st-9',
  scopeKind: 'document',
  scopeId: 'doc-1',
  title: '资料自测',
  status: 'active',
  durationSeconds: 300,
  startedAt: '2026-04-20T10:00:00Z',
  deadlineAt: '2026-04-20T10:05:00Z',
  serverNow: '2026-04-20T10:00:00Z',
  remainingSeconds: 300,
  expired: false,
  revision: 1,
  items: [{
    id: 'item-1',
    sequence: 1,
    questionId: 'q-1',
    type: 'short_answer',
    interactionMode: 'recall',
    stem: '自测题目内容',
    options: [],
    difficulty: 'medium',
    draftAnswer: '',
    draftAnswerPayload: {},
    markedDoubt: false,
    skipped: false,
  }],
  counts: { total: 1, answered: 0, skipped: 0, unanswered: 1, markedDoubt: 0 },
}

describe('PracticePage timed self-test entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetPaletteRecentCache()
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{
        id: 'doc-1',
        title: '示例资料',
        fileName: 'example.md',
        status: 'ready',
      }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    vi.mocked(createSelfTest).mockResolvedValue({ id: 'st-9', status: 'prepared' } as SelfTestSession)
    vi.mocked(startSelfTest).mockResolvedValue({ id: 'st-9', status: 'active' } as SelfTestSession)
    vi.mocked(getSelfTest).mockResolvedValue(activeSession)
    vi.mocked(getTodayReviews).mockResolvedValue(emptyToday)
    vi.mocked(listTodayChecks).mockResolvedValue([])
    vi.mocked(listReviewSessions).mockResolvedValue([])
    vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 } as unknown as Awaited<ReturnType<typeof getLearningUnits>>)
    vi.mocked(getPracticePack).mockResolvedValue({
      threadId: '',
      unitId: null,
      status: 'missing',
      pack: null,
      submissions: {},
    })
  })


  it('shows mixed due cards, due check S and open session T with the preview total separated', async () => {
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: ['1', '2', '3'].map((index) => ({
        cardId: `card-${index}`, targetKind: 'unit' as const, learningUnitId: `lu-${index}`,
        objectiveVersionId: null, unitTitle: `到期卡 ${index}`,
        dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current' as const,
      })),
      remainingToday: 3,
    })
    vi.mocked(listTodayChecks).mockResolvedValue([{
      scheduleId: 'sched-s', sessionId: 'sess-s', state: 'scheduled', revision: 1,
      dueAt: '2026-12-18T00:00:00Z', dueStatus: 'due', sourceStatus: 'ready',
      threadId: null, title: '排期 S', scopeKind: 'concept',
      scope: { conceptId: 'concept-s', label: '排期 S' }, sessionState: 'active',
      mastery: null, capabilityConclusion: null,
    }])
    vi.mocked(listReviewSessions).mockResolvedValue([
      { id: 'sess-s', title: '排期 S', scopeKind: 'concept', scope: { conceptId: 'concept-s', label: '排期 S' }, state: 'active', revision: 1, createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z' } as ReviewSession,
      { id: 'sess-t', title: '会话 T', scopeKind: 'concept', scope: { conceptId: 'concept-t', label: '会话 T' }, state: 'prepared', revision: 1, createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z' } as ReviewSession,
    ])
    const { result } = renderHook(useReviewCount)
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getAllByRole('link')).toHaveLength(3)
    expect(within(due).getByRole('link', { name: /连续复习 3 张/ })).toBeInTheDocument()
    expect(within(due).getAllByRole('button')).toHaveLength(2)
    await waitFor(() => expect(result.current).toBe(5))
  })

  it('shows loaded sources but clears the sidebar total when one source read fails', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listTodayChecks).mockRejectedValue(new Error('排期读取失败'))
    vi.mocked(listReviewSessions).mockResolvedValue([])
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('link', { name: /到期卡 1/ })).toBeInTheDocument()
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('clears the published sidebar total when all three due sources fail and retry rereads the queue', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    vi.mocked(getTodayReviews).mockRejectedValue(new Error('到期卡读取失败'))
    vi.mocked(listTodayChecks).mockRejectedValue(new Error('排期读取失败'))
    vi.mocked(listReviewSessions).mockRejectedValue(new Error('会话读取失败'))
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    expect(await screen.findByText(/暂时无法读取今日到期复习/)).toBeInTheDocument()
    await waitFor(() => expect(result.current).toBeNull())

    vi.mocked(getTodayReviews).mockResolvedValue(emptyToday)
    vi.mocked(listTodayChecks).mockResolvedValue([])
    vi.mocked(listReviewSessions).mockResolvedValue([])
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByText('今天没有到期复习，可以做一次巩固测验或按资料练习。')).toBeInTheDocument()
    await waitFor(() => expect(result.current).toBe(0))
    expect(getTodayReviews).toHaveBeenCalledTimes(2)
  })

  it('keeps the total unknown when one source fails and another loaded source is preview-truncated', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listTodayChecks).mockRejectedValue(new Error('排期读取失败'))
    vi.mocked(listReviewSessions).mockResolvedValue(
      Array.from({ length: 7 }, (_, index) => ({
        id: `sess-${index + 1}`,
        title: `会话 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession)),
    )
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('link', { name: /到期卡 1/ })).toBeInTheDocument()
    expect(within(due).getAllByRole('button')).toHaveLength(5)
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    expect(within(due).queryByTestId('practice-preview-note')).not.toBeInTheDocument()
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('labels session preview truncation separately from the loaded todo count', async () => {
    vi.mocked(listReviewSessions).mockResolvedValue(
      Array.from({ length: 7 }, (_, index) => ({
        id: `sess-${index + 1}`,
        title: `会话 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession)),
    )
    const { result } = renderHook(useReviewCount)
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(await within(due).findByTestId('practice-preview-note')).toHaveTextContent(/预览 5 项.*共 7 项/)
    expect(within(due).getAllByRole('button')).toHaveLength(5)
    await waitFor(() => expect(result.current).toBe(7))
  })

  it('creates and starts a document self-test from the ready document row, then opens the panel', async () => {
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
        <SearchProbe />
      </MemoryRouter>,
    )

    const entry = await screen.findByRole('button', { name: '为 示例资料 开始定时自测' })
    fireEvent.click(entry)

    await waitFor(() => expect(createSelfTest).toHaveBeenCalledWith({
      scopeKind: 'document',
      scopeId: 'doc-1',
      durationSeconds: 300,
      idempotencyKey: expect.stringMatching(/^self-test-create-/),
    }))
    await waitFor(() => expect(startSelfTest).toHaveBeenCalledWith('st-9'))
    await waitFor(() => expect(screen.getByTestId('self-test-search')).toHaveTextContent('st-9'))
    expect(await screen.findByText(/自测题目内容/)).toBeInTheDocument()
  })

  it('shows the material guide and hides search when no documents exist', async () => {
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [],
      total: 0,
    })

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('practice-empty-guide')).toBeInTheDocument()
    expect(screen.getByText('从学习资料开始练习')).toBeInTheDocument()
    expect(screen.queryByText('回到「今天」直接提问开始')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('按资料搜索作答记录')).not.toBeInTheDocument()
  })

  it('puts due reviews and recent-thread quizzes on the first screen', async () => {
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [
        { cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null, unitTitle: '二分查找边界', dueAt: '2026-12-17T00:00:00Z', coverage: null, materialState: 'current' },
        { cardId: 'card-2', targetKind: 'unit', learningUnitId: 'lu-2', objectiveVersionId: null, unitTitle: '快速排序分区', dueAt: '2026-12-17T00:00:00Z', coverage: null, materialState: 'current' },
      ],
    })
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [{ id: 'thread-1', title: '注意力缩放', problemStatement: '为什么除以根号 d', nextAction: '做一次巩固测验' } as StudyThreadSummary],
      nextCursor: null,
    })

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    const dueLinks = within(due).getAllByRole('link')
    expect(dueLinks[0]).toHaveAttribute('href', '/review/due/card-1')
    expect(dueLinks[0]).toHaveTextContent('连续复习 2 张')
    expect(dueLinks[1]).toHaveTextContent('快速排序分区')

    const quiz = await screen.findByTestId('practice-quiz-threads')
    const quizLink = within(quiz).getByRole('link', { name: /注意力缩放/ })
    expect(quizLink).toHaveAttribute('href', '/threads/thread-1?tab=challenge')
    expect(quizLink).toHaveTextContent('做测验')
  })

  it('says plainly when nothing is due instead of hiding the section', async () => {
    const { result } = renderHook(useReviewCount)
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('今天没有到期复习，可以做一次巩固测验或按资料练习。')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '巩固测验' })).toBeInTheDocument()
    await waitFor(() => expect(result.current).toBe(0))
  })

  it('unifies due checks and open review sessions with the sidebar Today badge count', async () => {
    const check: TodayCheckItem = {
      scheduleId: 'sched-1',
      sessionId: 'sess-1',
      state: 'scheduled',
      revision: 1,
      dueAt: '2026-12-17T00:00:00Z',
      dueStatus: 'due',
      sourceStatus: 'ready',
      threadId: 'thread-due-1',
      title: '红黑树旋转条件',
      scopeKind: 'concept',
      scope: { conceptId: 'concept-1', label: '红黑树旋转条件' },
      sessionState: 'prepared',
      mastery: null,
      capabilityConclusion: null,
    }
    const duplicateSession: ReviewSession = {
      id: 'sess-1',
      title: '红黑树旋转条件',
      scopeKind: 'concept',
      scope: { conceptId: 'concept-1', label: '红黑树旋转条件' },
      state: 'prepared',
      revision: 1,
      createdAt: '2026-12-17T00:00:00Z',
      updatedAt: '2026-12-17T00:00:00Z',
    } as ReviewSession
    vi.mocked(listTodayChecks).mockResolvedValue([check])
    vi.mocked(listReviewSessions).mockResolvedValue([duplicateSession])
    const { result } = renderHook(useReviewCount)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('link', { name: /红黑树旋转条件/ })).toHaveAttribute('href', '/threads/thread-due-1')
    expect(screen.queryByText('今天没有到期复习，可以做一次巩固测验或按资料练习。')).not.toBeInTheDocument()
    await waitFor(() => expect(result.current).toBe(1))
  })

  it('keeps the 20-session window preview but hides the exact total (24 open sessions with due check S)', async () => {
    publishReviewCount(10, 9)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(19)
    vi.mocked(listReviewSessions).mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => ({
        id: `sess-${index + 1}`,
        title: `会话 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession)),
    )
    vi.mocked(listTodayChecks).mockResolvedValue([{
      scheduleId: 'sched-s', sessionId: 'sess-24', state: 'scheduled', revision: 1,
      dueAt: '2026-12-18T00:00:00Z', dueStatus: 'due', sourceStatus: 'ready',
      threadId: null, title: '跨窗口排期 S', scopeKind: 'concept',
      scope: { conceptId: 'concept-s', label: '跨窗口排期 S' }, sessionState: 'active',
      mastery: null, capabilityConclusion: null,
    }])
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByText('跨窗口排期 S')).toBeInTheDocument()
    expect(within(due).getAllByRole('button')).toHaveLength(6)
    expect(within(due).queryByTestId('practice-preview-note')).not.toBeInTheDocument()
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('shows the exact session preview count below the 20-row window (19 sessions)', async () => {
    const { result } = renderHook(useReviewCount)
    vi.mocked(listReviewSessions).mockResolvedValue(
      Array.from({ length: 19 }, (_, index) => ({
        id: `sess-${index + 1}`,
        title: `会话 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession)),
    )
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getAllByRole('button')).toHaveLength(5)
    expect(await within(due).findByTestId('practice-preview-note'))
      .toHaveTextContent(/预览 5 项.*共 19 项/)
    await waitFor(() => expect(result.current).toBe(19))
  })

  it('keeps 10 loaded checks visible but hides the total at the check window limit', async () => {
    publishReviewCount(5, 5)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(10)
    vi.mocked(listTodayChecks).mockResolvedValue(
      Array.from({ length: 10 }, (_, index) => ({
        scheduleId: `sched-${index + 1}`,
        sessionId: `sess-${index + 1}`,
        state: 'scheduled',
        revision: 1,
        dueAt: '2026-12-18T00:00:00Z',
        dueStatus: 'due',
        sourceStatus: 'ready',
        threadId: `thread-${index + 1}`,
        title: `排期 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `排期 ${index + 1}` },
        sessionState: 'prepared',
        mastery: null,
        capabilityConclusion: null,
      } as TodayCheckItem)),
    )
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getAllByRole('link')).toHaveLength(10)
    expect(within(due).queryByTestId('practice-preview-note')).not.toBeInTheDocument()
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('keeps loaded preview and clears the total when a read fails while sessions fill the window', async () => {
    publishReviewCount(5, 5)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(10)
    vi.mocked(listTodayChecks).mockRejectedValue(new Error('排期读取失败'))
    vi.mocked(listReviewSessions).mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => ({
        id: `sess-${index + 1}`,
        title: `会话 ${index + 1}`,
        scopeKind: 'concept',
        scope: { conceptId: `concept-${index + 1}`, label: `会话 ${index + 1}` },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession)),
    )
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    expect(within(due).getAllByRole('button')).toHaveLength(5)
    expect(within(due).queryByTestId('practice-preview-note')).not.toBeInTheDocument()
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('treats a non-array checks payload as a failed source without failing the whole due block', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listTodayChecks).mockResolvedValue(null as unknown as TodayCheckItem[])
    vi.mocked(listReviewSessions).mockResolvedValue([
      { id: 'sess-t', title: '会话 T', scopeKind: 'concept', scope: { conceptId: 'concept-t', label: '会话 T' }, state: 'prepared', revision: 1, createdAt: '2026-12-18T00:00:00Z', updatedAt: '2026-12-18T00:00:00Z' } as ReviewSession,
    ])
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('link', { name: /到期卡 1/ })).toBeInTheDocument()
    expect(within(due).getByText('会话 T')).toBeInTheDocument()
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    expect(within(due).queryByTestId('practice-preview-note')).not.toBeInTheDocument()
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })

  it('treats a non-array sessions payload as a failed source without failing the whole due block', async () => {
    publishReviewCount(3, 2)
    const { result } = renderHook(useReviewCount)
    expect(result.current).toBe(5)
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listTodayChecks).mockResolvedValue([{
      scheduleId: 'sched-s', sessionId: 'sess-s', state: 'scheduled', revision: 1,
      dueAt: '2026-12-18T00:00:00Z', dueStatus: 'due', sourceStatus: 'ready',
      threadId: 'thread-s', title: '排期 S', scopeKind: 'concept',
      scope: { conceptId: 'concept-s', label: '排期 S' }, sessionState: 'active',
      mastery: null, capabilityConclusion: null,
    }])
    vi.mocked(listReviewSessions).mockResolvedValue(null as unknown as ReviewSession[])
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getByRole('link', { name: /到期卡 1/ })).toBeInTheDocument()
    expect(within(due).getByRole('link', { name: /排期 S/ })).toBeInTheDocument()
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    expect(due.textContent).not.toMatch(/共 \d+ 项/)
    await waitFor(() => expect(result.current).toBeNull())
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function makeSummaryThread(id: string, overrides: Partial<StudyThreadSummary> = {}): StudyThreadSummary {
  return {
    id,
    title: `线程 ${id}`,
    problemStatement: `线程 ${id} 的问题`,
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

function makeSubmitted(itemId: string): SubmitPracticePackItemResult {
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
  }
}

function makePack(items: string[]): PracticePack {
  return {
    packId: 'pack-practice-950',
    hint: null,
    items: items.map((itemId, index) => ({
      itemId,
      questionId: `q-${itemId}`,
      kind: 'single_choice' as const,
      prompt: `第 ${index + 1} 题题干`,
      options: [{ key: 'A', label: '选项甲' }, { key: 'B', label: '选项乙' }],
    })),
  }
}

function readyPackResponse(
  threadId: string,
  items: string[],
  answers: string[],
): PracticePackReadResponse {
  return {
    threadId,
    unitId: null,
    status: 'ready',
    pack: makePack(items),
    submissions: Object.fromEntries(answers.map((itemId) => [itemId, makeSubmitted(itemId)])),
  }
}

describe('练习页优先级、进度文案与练习方式（#950）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetPaletteRecentCache()
    vi.mocked(getDocuments).mockResolvedValue({ documents: [], total: 0 })
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 } as unknown as Awaited<ReturnType<typeof getLearningUnits>>)
    vi.mocked(getTodayReviews).mockResolvedValue(emptyToday)
    vi.mocked(listTodayChecks).mockResolvedValue([])
    vi.mocked(listReviewSessions).mockResolvedValue([])
    vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
    vi.mocked(getPracticePack).mockResolvedValue({
      threadId: '',
      unitId: null,
      status: 'missing',
      pack: null,
      submissions: {},
    })
  })

  it('prioritizes a due action over continuation and keeps loaded rows while another due source fails', async () => {
    const checks = deferred<TodayCheckItem[]>()
    const sessions = deferred<ReviewSession[]>()
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listTodayChecks).mockReturnValue(checks.promise)
    vi.mocked(listReviewSessions).mockReturnValue(sessions.promise)
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-1', title: '示例资料', fileName: 'example.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    checks.reject(new Error('排期读取失败'))
    sessions.resolve([])

    const due = await screen.findByTestId('practice-due-reviews')
    const dueLink = within(due).getByRole('link', { name: /到期卡 1/ })
    expect(dueLink).toHaveAttribute('href', '/review/due/card-1')
    expect(dueLink).toHaveAttribute('data-primary', 'true')
    expect(within(due).getByRole('status')).toHaveTextContent(/部分复习安排暂时无法读取/)
    expect(within(due).queryByText('今天没有到期复习，可以做一次巩固测验或按资料练习。')).not.toBeInTheDocument()

    const quiz = await screen.findByTestId('practice-quiz-threads')
    expect(within(quiz).getByRole('link', { name: /线程 t-1/ })).not.toHaveAttribute('data-primary')
    expect(getPracticePack).not.toHaveBeenCalled()

    const material = await screen.findByRole('link', { name: '开始练习' })
    expect(material).not.toHaveAttribute('data-primary')
    expect(material.className).not.toContain('bg-[var(--primary)]')
  })

  it('highlights continuation when nothing is due and shows 继续第 2 题 for a 2/4 thread, reading only that thread pack', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [
        makeSummaryThread('t-1'),
        makeSummaryThread('t-2', { sourceRef: { documentId: 'doc-1', learningUnitId: 'lu-1' } }),
        makeSummaryThread('t-3'),
      ],
      nextCursor: null,
    })
    vi.mocked(getPracticePack).mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3', 'item-4'], ['item-1', 'item-3']),
    )

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const quiz = await screen.findByTestId('practice-quiz-threads')
    const top = await within(quiz).findByRole('link', { name: /线程 t-1/ })
    expect(top).toHaveAttribute('href', '/threads/t-1?tab=challenge&item=item-2')
    expect(top).toHaveTextContent('继续第 2 题')
    expect(top).toHaveTextContent('已作答 2 / 4 题')
    expect(top).toHaveAttribute('data-primary', 'true')

    const others = within(quiz).getAllByRole('link')
    expect(others).toHaveLength(3)
    expect(others[1]).toHaveAttribute('href', '/threads/t-2?tab=challenge')
    expect(others[1]).toHaveTextContent('做测验')
    expect(others[1]).not.toHaveTextContent(/未完成测验|继续第 \d+ 题|查看小结/)
    expect(others[2]).not.toHaveTextContent(/未完成测验|继续第 \d+ 题|查看小结/)

    expect(getPracticePack).toHaveBeenCalledTimes(1)
    expect(getPracticePack).toHaveBeenCalledWith('t-1', expect.any(AbortSignal))
  })

  it('offers 查看小结 when the top thread has answered every item', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    vi.mocked(getPracticePack).mockResolvedValue(
      readyPackResponse('t-1', ['item-1', 'item-2', 'item-3', 'item-4'], ['item-1', 'item-2', 'item-3', 'item-4']),
    )

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const quiz = await screen.findByTestId('practice-quiz-threads')
    const top = await within(quiz).findByRole('link', { name: /线程 t-1/ })
    await waitFor(() => expect(top).toHaveTextContent('查看小结'))
    expect(top).toHaveAttribute('href', '/threads/t-1?tab=challenge&summary=1')
    expect(top).toHaveTextContent('已作答 4 / 4 题')
    expect(top.textContent).not.toMatch(/未完成测验|继续第 \d+ 题/)
  })

  it('keeps a neutral action when progress is unknown or unreadable and never says 未完成测验', async () => {
    const pending = deferred<PracticePackReadResponse>()
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-1'), makeSummaryThread('t-2')],
      nextCursor: null,
    })
    vi.mocked(getPracticePack).mockReturnValue(pending.promise)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const quiz = await screen.findByTestId('practice-quiz-threads')
    const top = within(quiz).getByRole('link', { name: /线程 t-1/ })
    expect(top).toHaveAttribute('href', '/threads/t-1?tab=challenge')
    expect(top).toHaveTextContent('做测验')
    expect(top).not.toHaveTextContent(/未完成测验|继续第 \d+ 题|查看小结/)
    await waitFor(() => expect(getPracticePack).toHaveBeenCalledTimes(1))

    pending.reject(new Error('读取题包失败'))
    await waitFor(() => expect(within(quiz).getByRole('link', { name: /线程 t-1/ })).toHaveTextContent('做测验'))
    expect(quiz.textContent).not.toContain('未完成测验')
  })

  it('reaches both free and material thread quizzes while preserving material, recall, weakness, history and self-test routes', async () => {
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [
        makeSummaryThread('free-1', { title: '自由课题：理解递归' }),
        makeSummaryThread('material-1', {
          title: '资料课题：二叉树遍历',
          sourceRef: { documentId: 'doc-1', learningUnitId: 'lu-1' },
        }),
      ],
      nextCursor: null,
    })
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-1', title: '数据结构讲义', fileName: 'notes.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    vi.mocked(getLearningUnits).mockResolvedValue({
      documentId: 'doc-1', total: 1,
      units: [{ id: 'unit-1', title: '第一章 树', status: 'ready' }],
    } as unknown as Awaited<ReturnType<typeof getLearningUnits>>)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const quiz = await screen.findByTestId('practice-quiz-threads')
    await waitFor(() => expect(getPracticePack).toHaveBeenCalledTimes(1))
    expect(within(quiz).getByRole('link', { name: /自由课题：理解递归/ }))
      .toHaveAttribute('href', '/threads/free-1?tab=challenge')
    expect(within(quiz).getByRole('link', { name: /资料课题：二叉树遍历/ }))
      .toHaveAttribute('href', '/threads/material-1?tab=challenge')

    expect(screen.getByText(/按资料练习：按章节作答已存题目，边练边对照资料。/)).toBeInTheDocument()
    expect(screen.getByText(/闭卷回忆：合上资料先写出答案，再对照原文要点。/)).toBeInTheDocument()
    expect(screen.getByText(/定时自测：限时完成一组题目，检查此刻独立答出的情况。/)).toBeInTheDocument()
    expect(screen.getByText(/薄弱点：集中查看错题与薄弱点，补上还不稳的地方。/)).toBeInTheDocument()

    expect(screen.getByRole('link', { name: '开始练习' })).toHaveAttribute('href', '/study/doc-1')
    expect(screen.getByRole('link', { name: '薄弱点' })).toHaveAttribute('href', '/weakness')
    const docLinks = screen.getAllByRole('link', { name: /数据结构讲义/ })
    expect(docLinks.map((link) => link.getAttribute('href'))).toEqual(
      expect.arrayContaining(['/study/doc-1', '/history/doc-1']),
    )

    fireEvent.click(screen.getByRole('button', { name: '闭卷回忆' }))
    expect(await screen.findByRole('link', { name: '第一章 树' }))
      .toHaveAttribute('href', '/recall/doc-1/unit-1')

    expect(screen.getByRole('button', { name: '为 数据结构讲义 开始定时自测' })).toBeInTheDocument()
  })

  it('keeps search, history and long Chinese titles usable with an empty search result', async () => {
    const longTitle = '这是一份特别特别长的中文资料标题用于验证练习页在窄栏和长标题下不会出现横向溢出或裁切问题'
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-long', title: longTitle, fileName: 'long.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-long', { title: '长中文自由课题标题：' + longTitle })],
      nextCursor: null,
    })

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    expect((await screen.findAllByText(longTitle)).length).toBeGreaterThan(0)
    expect(screen.getByText('长中文自由课题标题：' + longTitle)).toBeInTheDocument()
    const docLinks = screen.getAllByRole('link', { name: new RegExp(longTitle) })
    expect(docLinks.some((link) => link.getAttribute('href') === '/history/doc-long')).toBe(true)

    const search = screen.getByPlaceholderText('按资料搜索作答记录')
    fireEvent.change(search, { target: { value: '没有这份资料' } })
    expect(screen.getByText('没有匹配的结果')).toBeInTheDocument()
    fireEvent.change(search, { target: { value: '' } })
    expect(screen.queryByText('没有匹配的结果')).not.toBeInTheDocument()
  })

  it('covers empty account, only free thread, only material and mixed queue without cross-requesting packs', async () => {
    const view = render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('practice-empty-guide')).toBeInTheDocument()
    expect(screen.getByText('今天没有到期复习，可以做一次巩固测验或按资料练习。')).toBeInTheDocument()
    expect(getPracticePack).not.toHaveBeenCalled()
    view.unmount()

    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('free-only')],
      nextCursor: null,
    })
    const freeView = render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )
    const freeQuiz = await screen.findByTestId('practice-quiz-threads')
    expect(within(freeQuiz).getByRole('link', { name: /线程 free-only/ }))
      .toHaveAttribute('href', '/threads/free-only?tab=challenge')
    await waitFor(() => expect(getPracticePack).toHaveBeenCalledTimes(1))
    freeView.unmount()

    vi.clearAllMocks()
    vi.mocked(getTodayReviews).mockResolvedValue(emptyToday)
    vi.mocked(listTodayChecks).mockResolvedValue([])
    vi.mocked(listReviewSessions).mockResolvedValue([])
    vi.mocked(getLearningUnits).mockResolvedValue({ documentId: 'doc-1', units: [], total: 0 } as unknown as Awaited<ReturnType<typeof getLearningUnits>>)
    vi.mocked(getPracticePack).mockResolvedValue({
      threadId: '', unitId: null, status: 'missing', pack: null, submissions: {},
    })
    vi.mocked(listStudyThreads).mockResolvedValue({ threads: [], nextCursor: null })
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-only', title: '只有资料', fileName: 'only.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    const materialView = render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )
    expect(await screen.findByRole('link', { name: '开始练习' })).toHaveAttribute('href', '/study/doc-only')
    expect(screen.getByRole('link', { name: '开始练习' })).toHaveAttribute('data-primary', 'true')
    expect(getPracticePack).not.toHaveBeenCalled()
    materialView.unmount()

    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-mixed', title: '混合资料', fileName: 'mixed.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('mixed-1'), makeSummaryThread('mixed-2')],
      nextCursor: null,
    })
    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('practice-quiz-threads')).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: '开始练习' })).toBeInTheDocument()
    await waitFor(() => expect(getPracticePack).toHaveBeenCalledTimes(1))
  })

  it('keeps keyboard tab order aligned with the visual reading order', async () => {
    const user = userEvent.setup()
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
      items: [{
        cardId: 'card-1', targetKind: 'unit', learningUnitId: 'lu-1', objectiveVersionId: null,
        unitTitle: '到期卡 1', dueAt: '2026-12-18T00:00:00Z', coverage: null, materialState: 'current',
      }],
      remainingToday: 1,
    })
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-1')],
      nextCursor: null,
    })
    vi.mocked(getDocuments).mockResolvedValue({
      documents: [{ id: 'doc-1', title: '示例资料', fileName: 'example.md', status: 'ready' }],
    } as Awaited<ReturnType<typeof getDocuments>>)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    await screen.findByTestId('practice-quiz-threads')
    await screen.findByRole('link', { name: '开始练习' })
    const expectedOrder = Array.from(
      document.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled])'),
    )
    expect(expectedOrder[0]).toBe(screen.getByRole('link', { name: /到期卡 1/ }))
    for (const expected of expectedOrder) {
      await user.tab()
      expect(document.activeElement).toBe(expected)
    }
    expect(expectedOrder.indexOf(screen.getByRole('link', { name: /到期卡 1/ }))).toBeLessThan(
      expectedOrder.indexOf(screen.getByRole('link', { name: /线程 t-1/ })),
    )
    expect(expectedOrder.indexOf(screen.getByRole('link', { name: /线程 t-1/ }))).toBeLessThan(
      expectedOrder.indexOf(screen.getByRole('link', { name: '开始练习' })),
    )
  })

  it('produces the same deduplicated queue and badge count for duplicate schedules, scopes, and overlapping unit cards', async () => {
    vi.mocked(getTodayReviews).mockResolvedValue({
      ...emptyToday,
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
    })
    vi.mocked(listTodayChecks).mockResolvedValue([
      {
        scheduleId: 'sch-future',
        sessionId: 'rs-check',
        dueAt: '2026-12-20T00:00:00Z',
        dueStatus: 'future',
        state: 'scheduled',
        revision: 1,
        scopeKind: 'note',
        scope: { noteId: 'note-c', title: '排期概念' },
        title: '排期概念',
        sessionState: 'active',
        sourceStatus: 'ready',
        threadId: null,
        mastery: null,
        capabilityConclusion: null,
      },
      {
        scheduleId: 'sch-due',
        sessionId: 'rs-check',
        dueAt: '2026-12-18T00:00:00Z',
        dueStatus: 'due',
        state: 'scheduled',
        revision: 1,
        scopeKind: 'note',
        scope: { noteId: 'note-c', title: '排期概念' },
        title: '排期概念',
        sessionState: 'active',
        sourceStatus: 'ready',
        threadId: null,
        mastery: null,
        capabilityConclusion: null,
      },
      {
        scheduleId: 'sch-u1',
        sessionId: 'rs-u1',
        dueAt: '2026-12-18T00:00:00Z',
        dueStatus: 'due',
        state: 'scheduled',
        revision: 1,
        scopeKind: 'resource_section',
        scope: { documentId: 'doc-1', unitId: 'u-1', title: '单元一重复排期' },
        title: '单元一重复排期',
        sessionState: 'active',
        sourceStatus: 'ready',
        threadId: null,
        mastery: null,
        capabilityConclusion: null,
      },
      {
        scheduleId: 'sch-later-only',
        sessionId: 'rs-later-only',
        dueAt: '2026-12-21T00:00:00Z',
        dueStatus: 'future',
        state: 'scheduled',
        revision: 1,
        scopeKind: 'note',
        scope: { noteId: 'note-l', title: '未来排期会话' },
        title: '未来排期会话',
        sessionState: 'prepared',
        sourceStatus: 'ready',
        threadId: null,
        mastery: null,
        capabilityConclusion: null,
      },
    ])
    vi.mocked(listReviewSessions).mockResolvedValue([
      {
        id: 'rs-later-only',
        title: '未来排期会话',
        scopeKind: 'note',
        scope: { noteId: 'note-l', title: '未来排期会话' },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession,
      {
        id: 'rs-u1-open',
        title: '单元一重复会话',
        scopeKind: 'resource_section',
        scope: { documentId: 'doc-1', unitId: 'u-1', title: '单元一重复会话' },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession,
      {
        id: 'rs-dup-prep',
        title: '重复笔记旧',
        scopeKind: 'note',
        scope: { noteId: 'note-dup', title: '重复笔记' },
        state: 'prepared',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-19T00:00:00Z',
      } as ReviewSession,
      {
        id: 'rs-dup-active',
        title: '重复笔记进行中',
        scopeKind: 'note',
        scope: { noteId: 'note-dup', title: '重复笔记' },
        state: 'active',
        revision: 1,
        createdAt: '2026-12-18T00:00:00Z',
        updatedAt: '2026-12-18T00:00:00Z',
      } as ReviewSession,
    ])
    const { result } = renderHook(useReviewCount)

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const due = await screen.findByTestId('practice-due-reviews')
    expect(within(due).getAllByRole('link')).toHaveLength(1)
    expect(within(due).getByRole('link', { name: /单元一到期卡/ })).toBeInTheDocument()
    const actions = within(due).getAllByRole('button')
    expect(actions).toHaveLength(2)
    expect(actions[0]).toHaveTextContent('排期概念')
    expect(actions[1]).toHaveTextContent('重复笔记进行中')
    expect(due).not.toHaveTextContent('未来排期会话')
    expect(due).not.toHaveTextContent('单元一重复排期')
    expect(due).not.toHaveTextContent('单元一重复会话')
    expect(due).not.toHaveTextContent('重复笔记旧')
    await waitFor(() => expect(result.current).toBe(3))
  })

  it('clarifies quiz threads that also appear in due reviews and forwards AbortSignal (#1221)', async () => {
    vi.mocked(getTodayReviews).mockResolvedValue(emptyToday)
    vi.mocked(listTodayChecks).mockResolvedValue([{
      scheduleId: 'sch-t1',
      sessionId: 'rs-t1',
      dueAt: '2026-12-18T00:00:00Z',
      dueStatus: 'due',
      state: 'scheduled',
      revision: 1,
      scopeKind: 'note',
      scope: { noteId: 'note-t1', title: '反向传播直观理解' },
      title: '反向传播直观理解',
      sessionState: 'active',
      sourceStatus: 'ready',
      threadId: 't-1',
      mastery: null,
      capabilityConclusion: null,
    }])
    vi.mocked(listStudyThreads).mockResolvedValue({
      threads: [makeSummaryThread('t-1', { title: '反向传播直观理解' })],
      nextCursor: null,
    })

    render(
      <MemoryRouter initialEntries={['/practice']}>
        <PracticePage />
      </MemoryRouter>,
    )

    const quiz = await screen.findByTestId('practice-quiz-threads')
    expect(within(quiz).getByText(/与上方到期复习独立计次/)).toBeInTheDocument()
    expect(vi.mocked(getTodayReviews)).toHaveBeenCalledWith(
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })
})
