/**
 * 排期写入后的同屏一致性（R2 真机验收发现的自相矛盾）。
 *
 * 事实：排期写入发生在工作区（`ReviewWorkspace` 的「明天 / 3 天后 / 7 天后」），
 * 而队列行的日期来自复习页自己的 `listReviewSchedules` 一次读取。两处各自维护
 * 一份 schedule 时，写入成功后 Evidence 显示新日期、队列行仍写「尚未安排下次复习」——
 * 同一屏两个互相矛盾的事实。
 *
 * 这里的三条断言只对**可观察的界面事实**提要求：
 * 1. 写入成功后，队列行与 Evidence 同时显示新日期（单一真相源）；
 * 2. 写入失败 / 409 时谁都不显示新日期（不假装成功）；
 * 3. 切走再回来，仍以后端读到的排期为准（不靠内存事件独占真相）。
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  ReviewApiError,
  scheduleReviewNextCheck,
  type ReviewInteraction,
  type ReviewPrompt,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { getConfigStatus } from '@/lib/desktop-config-api'
import { ReviewPage } from './ReviewPage'

vi.mock('@/lib/clients/review', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/clients/review')>()),
  listReviewSessions: vi.fn(),
  listReviewSchedules: vi.fn(),
  getReviewSession: vi.fn(),
  recordReviewHint: vi.fn(),
  recordReviewResponse: vi.fn(),
  recordReviewFeedback: vi.fn(),
  scheduleReviewNextCheck: vi.fn(),
}))

vi.mock('@/lib/desktop-config-api', () => ({ getConfigStatus: vi.fn() }))

vi.mock('@/lib/local-date', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/local-date')>()
  return {
    ...actual,
    readClock: () => ({
      nowInstant: '2026-11-07T04:00:00.000Z',
      deviceTimeZone: 'Asia/Taipei',
      todayLocalDate: '2026-11-07',
    }),
  }
})

const listReviewSessionsMock = vi.mocked(listReviewSessions)
const listReviewSchedulesMock = vi.mocked(listReviewSchedules)
const getReviewSessionMock = vi.mocked(getReviewSession)
const scheduleReviewNextCheckMock = vi.mocked(scheduleReviewNextCheck)
const getConfigStatusMock = vi.mocked(getConfigStatus)

const SCOPE_TITLE = '第一章 内存模型'

function makePrompt(sessionId: string): ReviewPrompt {
  return {
    id: `${sessionId}-p1`,
    sessionId,
    sequence: 1,
    interaction: 'explain' as ReviewInteraction,
    body: '解释默认参数的生命周期',
    origin: 'model',
    originRef: null,
    createdAt: '2026-11-06T00:00:00Z',
  }
}

function makeSession(sessionId: string): ReviewSession {
  return {
    id: sessionId,
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1', title: SCOPE_TITLE },
    state: 'active',
    revision: 2,
    activityId: null,
    title: null,
    createdAt: '2026-11-06T00:00:00Z',
    updatedAt: '2026-11-06T00:00:00Z',
    startedAt: '2026-11-06T00:00:00Z',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: { prompts: [makePrompt(sessionId)], hints: [], responses: [], teachingSegments: [] },
  }
}

function makeSchedule(
  sessionId: string,
  dueAt: string | null,
  revision = 1,
  overrides: Partial<ReviewSchedule> = {},
): ReviewSchedule {
  const writtenAt = overrides.createdAt ?? '2026-11-07T00:00:00Z'
  return {
    id: `${sessionId}-sch${revision}`,
    sessionId,
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1' },
    dueAt,
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision,
    createdAt: writtenAt,
    updatedAt: writtenAt,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

/** 后端写入成功后返回的 suggestion（与生产形状一致）。 */
function suggestionFor(sessionId: string, dueAt: string | null) {
  return {
    sessionId,
    dueAt,
    reasons: ['explicit_due_at'],
    evidence: {
      promptCount: 1,
      unansweredPromptCount: 1,
      hintCount: 0,
      responseCount: 0,
      teachingSegmentCount: 0,
      selfAssessments: [],
    },
    orderingBasis: 'explicit_due_at_or_user_choice' as const,
    mastery: null,
    capabilityConclusion: null,
  }
}

/** 队列卡片上的那一条按钮（「在工作区打开」是另一个按钮）。 */
function queueRow(): HTMLElement {
  const list = screen.getByTestId('review-session-list')
  return within(list).getByRole('button', { name: new RegExp(SCOPE_TITLE) })
}

function renderReview() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  listReviewSchedulesMock.mockResolvedValue([])
  getConfigStatusMock.mockResolvedValue({
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: null,
    model: null,
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  })
})

describe('排期写入后的同屏一致性', () => {
  it('写入成功后队列行与 Review Evidence 一起显示新日期', async () => {
    const user = userEvent.setup()
    const session = makeSession('sess-sync-ok')
    listReviewSessionsMock.mockResolvedValue([session])
    getReviewSessionMock.mockResolvedValue(session)
    scheduleReviewNextCheckMock.mockImplementation((sessionId, input) =>
      Promise.resolve({
        schedule: makeSchedule(sessionId, input?.dueAt ?? null),
        suggestion: {
          sessionId,
          dueAt: input?.dueAt ?? null,
          reasons: ['explicit_due_at'],
          evidence: {
            promptCount: 1,
            unansweredPromptCount: 1,
            hintCount: 0,
            responseCount: 0,
            teachingSegmentCount: 0,
            selfAssessments: [],
          },
          orderingBasis: 'explicit_due_at_or_user_choice',
          mastery: null,
          capabilityConclusion: null,
        },
      }),
    )

    renderReview()

    await screen.findByTestId('review-session-list')
    // 工作区（排期写入按钮所在处）读取会话后才能点：先等它真的画出来。
    await screen.findByTestId('review-evidence-next')
    expect(queueRow()).toHaveTextContent('尚未安排下次复习')
    expect(screen.getByTestId('review-evidence-next')).toHaveTextContent('还没安排下次复习')

    await user.click(screen.getByRole('button', { name: '明天' }))
    await waitFor(() => expect(scheduleReviewNextCheckMock).toHaveBeenCalledTimes(1))
    expect(scheduleReviewNextCheckMock.mock.calls[0][1]?.dueAt).toBe('2026-11-08')

    const evidence = await screen.findByTestId('review-evidence-next')
    expect(evidence).toHaveTextContent('下次复习：2026-11-08（明天）')

    // 同一屏的队列行必须是同一个事实，而不是「尚未安排」。
    await waitFor(() => expect(queueRow()).toHaveTextContent('下次 2026-11-08（明天）'))
    expect(queueRow()).not.toHaveTextContent('尚未安排下次复习')
  })

  it('写入被 409 拒绝时队列行与 Evidence 都不显示新日期', async () => {
    const user = userEvent.setup()
    const session = makeSession('sess-sync-conflict')
    listReviewSessionsMock.mockResolvedValue([session])
    getReviewSessionMock.mockResolvedValue(session)
    scheduleReviewNextCheckMock.mockRejectedValue(
      new ReviewApiError('会话状态不允许写入排期', 'INVALID_SESSION_TRANSITION', 409),
    )

    renderReview()

    await screen.findByTestId('review-session-list')
    await screen.findByTestId('review-evidence-next')
    await user.click(screen.getByRole('button', { name: '明天' }))

    const alert = await screen.findByTestId('review-schedule-notice')
    expect(alert).toHaveAttribute('role', 'alert')

    // 失败不发布：两侧都保持「还没有排期」这个真实事实。
    expect(queueRow()).toHaveTextContent('尚未安排下次复习')
    expect(screen.getByTestId('review-evidence-next')).toHaveTextContent('还没安排下次复习')
    expect(queueRow()).not.toHaveTextContent('2026-11-08')
    expect(screen.getByTestId('review-evidence-next')).not.toHaveTextContent('2026-11-08')
  })

  it('同一会话已有一条 revision 同为 1 的旧排期时，新写入仍然生效', async () => {
    // 后端事实：每次 POST 都插一行新记录，`revision` 恒为 1（不是「更新旧行」）。
    // 读取按 `due_at` 升序返回，所以旧行（due 更晚）排在前面；按行 revision 判新旧
    // 会让新写入（due 更早、revision 同为 1）永远不生效，屏幕同时显示两个事实。
    const user = userEvent.setup()
    const session = makeSession('sess-sync-second')
    listReviewSessionsMock.mockResolvedValue([session])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSchedulesMock.mockResolvedValue([
      makeSchedule('sess-sync-second', '2026-11-20', 1, {
        id: 'sess-sync-second-old',
        createdAt: '2026-11-06T00:00:00Z',
        updatedAt: '2026-11-06T00:00:00Z',
      }),
    ])
    scheduleReviewNextCheckMock.mockImplementation((sessionId, input) =>
      Promise.resolve({
        schedule: makeSchedule(sessionId, input?.dueAt ?? null, 1, {
          id: 'sess-sync-second-new',
          createdAt: '2026-11-07T04:00:00Z',
          updatedAt: '2026-11-07T04:00:00Z',
        }),
        suggestion: suggestionFor(sessionId, input?.dueAt ?? null),
      }),
    )

    renderReview()

    await screen.findByTestId('review-session-list')
    // 写入前：队列行与 Evidence 都说 11-20（同一次读取）。
    await waitFor(() => expect(queueRow()).toHaveTextContent('下次 2026-11-20（13 天后）'))
    // 队列行的日期来自排期读取，Evidence 要等会话详情那一次读；两者不是同一个响应，
    // 所以上面那条 `waitFor` 成立时 Evidence 可能还没画出来（全量并发运行时实测过一次）。
    const evidenceBeforeWrite = await screen.findByTestId('review-evidence-next')
    await waitFor(() => expect(evidenceBeforeWrite).toHaveTextContent('下次复习：2026-11-20'))

    await user.click(screen.getByRole('button', { name: '明天' }))
    await waitFor(() => expect(scheduleReviewNextCheckMock).toHaveBeenCalledTimes(1))

    // 写入后：同屏两个展示点都换成新日期，旧日期不再出现。
    const evidence = await screen.findByTestId('review-evidence-next')
    await waitFor(() => expect(evidence).toHaveTextContent('下次复习：2026-11-08（明天）'))
    await waitFor(() => expect(queueRow()).toHaveTextContent('下次 2026-11-08（明天）'))
    expect(queueRow()).not.toHaveTextContent('2026-11-20')
    expect(evidence).not.toHaveTextContent('2026-11-20')
  })

  it('切走再回来仍以后端读到的排期为准（内存事件不独占真相）', async () => {
    const user = userEvent.setup()
    const session = makeSession('sess-sync-revisit')
    listReviewSessionsMock.mockResolvedValue([session])
    getReviewSessionMock.mockResolvedValue(session)
    scheduleReviewNextCheckMock.mockImplementation((sessionId, input) =>
      Promise.resolve({
        schedule: makeSchedule(sessionId, input?.dueAt ?? null),
        suggestion: {
          sessionId,
          dueAt: input?.dueAt ?? null,
          reasons: ['explicit_due_at'],
          evidence: {
            promptCount: 1,
            unansweredPromptCount: 1,
            hintCount: 0,
            responseCount: 0,
            teachingSegmentCount: 0,
            selfAssessments: [],
          },
          orderingBasis: 'explicit_due_at_or_user_choice',
          mastery: null,
          capabilityConclusion: null,
        },
      }),
    )

    const first = renderReview()
    await screen.findByTestId('review-session-list')
    await screen.findByTestId('review-evidence-next')
    await user.click(screen.getByRole('button', { name: '明天' }))
    await waitFor(() => expect(queueRow()).toHaveTextContent('2026-11-08'))
    first.unmount()

    // 回来时后端已经把这条排期读得出来，而且更新了一版（revision 2）。
    listReviewSchedulesMock.mockResolvedValue([makeSchedule('sess-sync-revisit', '2026-11-20', 2)])

    renderReview()

    await screen.findByTestId('review-session-list')
    await waitFor(() => expect(queueRow()).toHaveTextContent('下次 2026-11-20'))
    // 同上：Evidence 跟着会话详情加载，晚于队列行的排期读取。
    const evidenceOnRevisit = await screen.findByTestId('review-evidence-next')
    await waitFor(() => expect(evidenceOnRevisit).toHaveTextContent('下次复习：2026-11-20'))
    expect(queueRow()).not.toHaveTextContent('2026-11-08')
  })
})
