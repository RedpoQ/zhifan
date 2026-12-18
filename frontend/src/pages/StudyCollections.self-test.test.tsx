import { fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useSearchParams } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { getDocuments } from '@/lib/api'
import { publishReviewCount, resetPaletteRecentCache, useReviewCount } from '@/lib/chrome/palette-recent-cache'
import { getTodayReviews, type TodayReviews } from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks, type ReviewSession, type TodayCheckItem } from '@/lib/clients/review'
import { listStudyThreads, type StudyThreadSummary } from '@/lib/clients/study-threads'
import {
  createSelfTest,
  getSelfTest,
  startSelfTest,
  type SelfTestSession,
} from '@/lib/clients/self-tests'

import { PracticePage } from './StudyCollections'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, getDocuments: vi.fn() }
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
  return { ...actual, listStudyThreads: vi.fn() }
})

const emptyToday: TodayReviews = {
  items: [],
  remainingToday: 0,
  deferredReason: null,
  recoverableItems: [],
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
