import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  type ReviewPrompt,
  type ReviewRecords,
  type ReviewSchedule,
  type ReviewSession,
} from '@/lib/clients/review'
import { getConfigStatus, type ConfigStatus } from '@/lib/desktop-config-api'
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

// 时钟可注入：日期文案不随真实日期漂移。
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

const CONFIGURED: ConfigStatus = {
  configured: true,
  provider: 'deepseek',
  has_api_key: true,
  base_url: null,
  model: null,
  llm_enabled: true,
  state: 'configured',
  last_test_message: null,
}

const UNCONFIGURED: ConfigStatus = {
  ...CONFIGURED,
  configured: false,
  has_api_key: false,
  llm_enabled: false,
  state: 'unconfigured',
}

const PROMPT: ReviewPrompt = {
  id: 'p1',
  sessionId: 's1',
  sequence: 1,
  interaction: 'recall',
  body: '补全哨兵模式：\ncontainer=___',
  origin: 'model',
  originRef: null,
  createdAt: '2026-11-06T00:00:00Z',
}

function makeSession(
  overrides: Partial<ReviewSession> = {},
  records: Partial<ReviewRecords> = {},
): ReviewSession {
  return {
    id: 's1',
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1', title: '第一章 内存模型' },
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
    records: {
      prompts: [PROMPT],
      hints: [],
      responses: [],
      teachingSegments: [],
      ...records,
    },
    ...overrides,
  }
}

function makeSchedule(overrides: Partial<ReviewSchedule> = {}): ReviewSchedule {
  return {
    id: 'sch1',
    sessionId: 's1',
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1', title: '第一章 内存模型' },
    dueAt: '2026-11-10',
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision: 1,
    createdAt: '2026-11-07T00:00:00Z',
    updatedAt: '2026-11-07T00:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function renderReview() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>)
}

beforeEach(() => {
  vi.clearAllMocks()
  listReviewSessionsMock.mockResolvedValue([])
  listReviewSchedulesMock.mockResolvedValue([])
  getConfigStatusMock.mockResolvedValue(CONFIGURED)
  getReviewSessionMock.mockResolvedValue(makeSession())
})

describe('ReviewPage 空态与失败态', () => {
  it('offers real entries instead of a sample question when nothing is due', async () => {
    renderReview()

    const empty = await screen.findByTestId('review-empty')
    expect(within(empty).getByText('今天没有到期复习')).toBeInTheDocument()
    expect(within(empty).getByRole('link', { name: '去资料页创建复习' })).toHaveAttribute(
      'href',
      '/upload',
    )
    expect(within(empty).getByRole('link', { name: '去学习' })).toHaveAttribute('href', '/learning')
    // 旧队列只是一个入口链接，不再渲染它的记录。
    expect(screen.getAllByRole('link', { name: '打开旧复习队列' })[0]).toHaveAttribute(
      'href',
      '/weakness',
    )
    // 没有题目就不显示题目，也不出现掌握结论。
    expect(screen.queryByTestId('review-question')).not.toBeInTheDocument()
    expect(screen.queryByText(/已掌握/)).not.toBeInTheDocument()
    expect(screen.getByTestId('review-summary')).toHaveTextContent('可作答会话 0 个')
  })

  it('does not treat finished or abandoned sessions as today’s work', async () => {
    listReviewSessionsMock.mockResolvedValue([
      makeSession({ id: 's_done', state: 'completed' }),
      makeSession({ id: 's_gone', state: 'abandoned' }),
    ])

    renderReview()

    expect(await screen.findByTestId('review-empty')).toBeInTheDocument()
    expect(screen.queryByTestId('review-workspace')).not.toBeInTheDocument()
  })

  it('reports a failed session read as an error, not as an empty queue, and retries', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockRejectedValueOnce(new Error('会话接口不可用'))
    listReviewSessionsMock.mockResolvedValue([])

    renderReview()

    const alert = await screen.findByTestId('review-sessions-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(within(alert).getByText('读取复习会话失败：会话接口不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('review-empty')).not.toBeInTheDocument()
    expect(screen.getByTestId('review-summary')).toHaveTextContent('数量未知')

    await user.click(within(alert).getByRole('button', { name: '重试' }))
    expect(await screen.findByTestId('review-empty')).toBeInTheDocument()
    expect(listReviewSessionsMock).toHaveBeenCalledTimes(2)
  })

  it('keeps the workspace usable when only the schedule read fails', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    listReviewSchedulesMock.mockRejectedValue(new Error('排期接口不可用'))

    renderReview()

    const alert = await screen.findByTestId('review-schedules-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(within(alert).getByText('读取复习排期失败：排期接口不可用')).toBeInTheDocument()
    expect(await screen.findByTestId('review-question')).toHaveTextContent('补全哨兵模式')
    expect(screen.getByTestId('review-evidence-next')).toHaveTextContent(
      '算法推荐下次复习：尚未安排',
    )
  })

  it('surfaces a failed session detail read instead of showing an empty session', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    getReviewSessionMock.mockRejectedValue(new Error('会话详情不可用'))

    renderReview()

    const alert = await screen.findByTestId('review-detail-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(within(alert).getByText('读取所选会话失败：会话详情不可用')).toBeInTheDocument()
    expect(screen.queryByTestId('review-question')).not.toBeInTheDocument()
  })

  it('shows recorded upcoming checks in the empty state from real schedules', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession({ id: 's_done', state: 'completed' })])
    listReviewSchedulesMock.mockResolvedValue([makeSchedule({ sessionId: 's_done' })])

    renderReview()

    const upcoming = await screen.findByTestId('review-upcoming')
    expect(within(upcoming).getByText('第一章 内存模型')).toBeInTheDocument()
    expect(within(upcoming).getByText('2026-11-10（3 天后）')).toBeInTheDocument()
  })
})

describe('ReviewPage 模型配置与会话选择', () => {
  it('disables model actions with an explicit reason and keeps local work available', async () => {
    getConfigStatusMock.mockResolvedValue(UNCONFIGURED)
    listReviewSessionsMock.mockResolvedValue([makeSession()])

    renderReview()

    const notice = await screen.findByTestId('review-unconfigured')
    expect(notice).toHaveAttribute('role', 'alert')
    expect(within(notice).getByText('尚未配置模型：模型相关动作已禁用')).toBeInTheDocument()
    // 需要模型生成的动作显式禁用并说明原因。
    expect(await screen.findByRole('button', { name: '换一种考法' })).toBeDisabled()
    // 本页的提示与作答不依赖模型，照常可用。
    expect(await screen.findByRole('button', { name: '获取 Agent 提示' })).toBeEnabled()
    expect(await screen.findByTestId('review-question')).toBeInTheDocument()
  })

  it('reports an unreadable model config without hiding the workspace', async () => {
    getConfigStatusMock.mockRejectedValue(new Error('配置接口不可用'))
    listReviewSessionsMock.mockResolvedValue([makeSession()])

    renderReview()

    const alert = await screen.findByTestId('review-config-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('无法读取模型配置：配置接口不可用')
    expect(await screen.findByTestId('review-question')).toBeInTheDocument()
  })

  it('lets the learner switch between the recorded sessions', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([
      makeSession({ id: 's1' }),
      makeSession({ id: 's2', scope: { documentId: 'doc_2', unitId: 'unit_2', title: '第二章 作用域' } }),
    ])
    getReviewSessionMock.mockImplementation((sessionId) =>
      Promise.resolve(
        sessionId === 's1'
          ? makeSession({ id: 's1' })
          : makeSession(
              {
                id: 's2',
                scope: { documentId: 'doc_2', unitId: 'unit_2', title: '第二章 作用域' },
              },
              { prompts: [{ ...PROMPT, id: 'p2', sessionId: 's2', body: '第二章的题目' }] },
            ),
      ),
    )

    renderReview()

    const list = await screen.findByTestId('review-session-list')
    expect(within(list).getByRole('button', { name: /第一章 内存模型/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(await screen.findByTestId('review-question')).toHaveTextContent('补全哨兵模式')

    await user.click(within(list).getByRole('button', { name: /第二章 作用域/ }))
    await waitFor(() =>
      expect(screen.getByTestId('review-question')).toHaveTextContent('第二章的题目'),
    )
    expect(getReviewSessionMock).toHaveBeenCalledWith('s2')
  })
})
