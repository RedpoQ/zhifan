/**
 * 复习页空态的**标题**必须按真实状态分支（R5 审查阻断 2）。
 *
 * 事实：`/review` 的读取都是有限窗口（会话 20 条、排期 50 条），而排期按 `due_at`
 * 升序返回（留下的是最早到期的那批）。所以「今天没有到期复习」这句话只有在一个
 * 情况下成立：排期读到了、确实没有到期的、**而且两个窗口都没有满员**。
 * 其余三种真实状态各自有自己的标题：
 *
 * - 有到期排期 → 说条数与入口，不得说「没有」；
 * - 任一窗口满员 → 说窗口口径（本次读到的 N 条里没有，更晚 / 更早的未读取）；
 * - 排期读取失败 → 说「读取失败：<原因>」，不得出现「没有」。
 *
 * 同一批规则的另一处应用（队列行的「尚未安排下次复习」也建在 50 条窗口上）在
 * 文件末尾的最后一条。
 *
 * 与 `ReviewPage.test.tsx` 的分工：那边固定既有空态 / 失败态 / 闭环，这里只固定
 * 这四个状态的分支本身。
 */

import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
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
const getConfigStatusMock = vi.mocked(getConfigStatus)

function makeSession(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 's_done',
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1', title: '第一章 内存模型' },
    state: 'completed',
    revision: 3,
    activityId: null,
    title: null,
    createdAt: '2026-11-06T00:00:00Z',
    updatedAt: '2026-11-06T00:00:00Z',
    startedAt: '2026-11-06T00:00:00Z',
    endedAt: '2026-11-06T01:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function makeSchedule(overrides: Partial<ReviewSchedule> = {}): ReviewSchedule {
  return {
    id: 'sch1',
    sessionId: 's_done',
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1', title: '第一章 内存模型' },
    dueAt: '2026-11-07',
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision: 1,
    createdAt: '2026-11-06T00:00:00Z',
    updatedAt: '2026-11-06T00:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function renderReview() {
  return render(
    <MemoryRouter>
      <ReviewPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  listReviewSessionsMock.mockResolvedValue([])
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
  getReviewSessionMock.mockResolvedValue(makeSession())
})

describe('ReviewPage 空态标题按真实状态分支', () => {
  it('有到期排期时给出到期条数与真实入口，不说「今天没有到期复习」', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    listReviewSchedulesMock.mockResolvedValue([makeSchedule({ dueAt: '2026-11-07' })])

    renderReview()

    const empty = await screen.findByTestId('review-empty')
    expect(empty).toHaveAttribute('data-empty-state', 'due')

    const title = within(empty).getByTestId('review-empty-title')
    expect(title).toHaveTextContent('有 1 条排期已到复习日期')
    expect(title).not.toHaveTextContent('今天没有到期复习')

    // 到期条数与列表来自同一个 `dueFacts` / `dueScheduleRows`：同屏不矛盾。
    const due = within(empty).getByTestId('review-empty-due')
    expect(due).toHaveTextContent(
      '本次读到的 1 条 scheduled 排期里有 1 条日期已到（≤ 2026-11-07）',
    )
    // 到期行是列表项：书名与到期日都是同一行的数据，按角色取证。
    expect(within(due).getByRole('listitem')).toHaveTextContent('第一章 内存模型')
    expect(within(due).getByRole('listitem')).toHaveTextContent('2026-11-07（今天）')
    // 真实入口：这条排期所属的会话可以在工作区打开（不是空承诺）。
    expect(
      within(due).getByRole('button', { name: '在工作区打开这次复习' }),
    ).toBeInTheDocument()
  })

  it('窗口满员时只说窗口口径，不说「今天没有到期复习」', async () => {
    // 50 条排期全都未到期 ⇒ 排期窗口满员：读到的只是最早到期的那 50 条。
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    listReviewSchedulesMock.mockResolvedValue(
      Array.from({ length: 50 }, (_, index) =>
        makeSchedule({ id: `sch_${index}`, dueAt: '2026-12-01' }),
      ),
    )

    renderReview()

    const empty = await screen.findByTestId('review-empty')
    expect(empty).toHaveAttribute('data-empty-state', 'window')

    const title = within(empty).getByTestId('review-empty-title')
    expect(title).toHaveTextContent('本次读取的窗口里没有到期复习')
    expect(title).not.toHaveTextContent('今天没有到期复习')

    // 方向必须正确：后端按到期日升序返回，没读到的是「更晚 / 无日期」的排期。
    const windowNote = within(empty).getByTestId('review-empty-window')
    expect(windowNote).toHaveTextContent('更晚 / 无日期的未读取')
    expect(windowNote).not.toHaveTextContent('更早的排期')
  })

  it('会话窗口满员时同样只说窗口，不把 20 条当成全部', async () => {
    listReviewSessionsMock.mockResolvedValue(
      Array.from({ length: 20 }, (_, index) =>
        makeSession({ id: `s_${index}`, state: 'completed' }),
      ),
    )
    listReviewSchedulesMock.mockResolvedValue([])

    renderReview()

    const empty = await screen.findByTestId('review-empty')
    expect(empty).toHaveAttribute('data-empty-state', 'window')
    expect(within(empty).getByTestId('review-empty-title')).not.toHaveTextContent(
      '今天没有到期复习',
    )
    expect(empty).toHaveTextContent('本次读到的最近 20 个复习会话里没有待处理的会话；更早的会话未读取')
    expect(within(empty).getByTestId('review-empty-window')).toHaveTextContent('已满，更早的未读取')
  })

  it('排期读取失败时写「读取失败」，标题里不出现「没有」', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([])
    listReviewSchedulesMock.mockRejectedValueOnce(new Error('排期接口不可用'))
    listReviewSchedulesMock.mockResolvedValue([])

    renderReview()

    const empty = await screen.findByTestId('review-empty')
    expect(empty).toHaveAttribute('data-empty-state', 'schedules-error')

    const title = within(empty).getByTestId('review-empty-title')
    expect(title).toHaveTextContent('到期排期读取失败')
    expect(title).not.toHaveTextContent('没有')
    expect(within(empty).getByTestId('review-empty-unreadable')).toHaveTextContent(
      '读取失败：排期接口不可用',
    )

    // 重试后才允许出现「今天没有到期复习」这个真实结论。
    await user.click(
      within(screen.getByTestId('review-schedules-error')).getByRole('button', { name: '重试' }),
    )
    await waitFor(() =>
      expect(screen.getByTestId('review-empty')).toHaveAttribute('data-empty-state', 'clear'),
    )
    expect(screen.getByTestId('review-empty-title')).toHaveTextContent('今天没有到期复习')
  })
})

describe('ReviewPage 队列行的排期断言同样带窗口', () => {
  it('排期窗口满员时不说「尚未安排下次复习」', async () => {
    // 排期窗口按到期日升序保留最早到期的 50 条：刚安排的远期日期正是会掉出窗口的那类，
    // 所以队列行不能用窗口断言「没有」。
    listReviewSessionsMock.mockResolvedValue([makeSession({ id: 's_active', state: 'active' })])
    listReviewSchedulesMock.mockResolvedValue(
      Array.from({ length: 50 }, (_, index) =>
        makeSchedule({
          id: `sch_other_${index}`,
          sessionId: `s_other_${index}`,
          dueAt: '2026-11-09',
        }),
      ),
    )
    getReviewSessionMock.mockResolvedValue(makeSession({ id: 's_active', state: 'active' }))

    renderReview()

    const list = await screen.findByTestId('review-session-list')
    const row = await within(list).findByRole('button', { name: /第一章 内存模型/ })
    expect(row).toHaveTextContent('本次读到的 50 条排期里没有它（窗口满员，更晚的排期未读取）')
    expect(row).not.toHaveTextContent('尚未安排下次复习')
  })

  it('窗口未满时才说「尚未安排下次复习」', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession({ id: 's_active', state: 'active' })])
    listReviewSchedulesMock.mockResolvedValue([])
    getReviewSessionMock.mockResolvedValue(makeSession({ id: 's_active', state: 'active' }))

    renderReview()

    const list = await screen.findByTestId('review-session-list')
    const row = await within(list).findByRole('button', { name: /第一章 内存模型/ })
    expect(row).toHaveTextContent('尚未安排下次复习')
  })
})
