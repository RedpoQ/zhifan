import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  activateReviewSession,
  closeReviewSession,
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  ReviewApiError,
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
  activateReviewSession: vi.fn(),
  closeReviewSession: vi.fn(),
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
const activateReviewSessionMock = vi.mocked(activateReviewSession)
const closeReviewSessionMock = vi.mocked(closeReviewSession)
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
    expect(within(empty).getByTestId('review-empty-title')).toHaveTextContent('今天没有到期复习')
    // 产品合同变更：原先的「去资料页创建复习」是纯路由跳转，不写任何 review_session，
    // 已删除；创建入口在学习单元的「为这个单元开始复习」上。这里只断言真实去处。
    expect(within(empty).queryByRole('link', { name: '去资料页创建复习' })).not.toBeInTheDocument()
    expect(empty).toHaveTextContent(/为这个单元开始复习/)
    expect(within(empty).getByRole('link', { name: '去学习单元创建复习' })).toHaveAttribute(
      'href',
      '/learning',
    )
    // 弱点页只是一个入口链接，不再渲染队列记录。
    expect(screen.getAllByRole('link', { name: '查看弱点' })[0]).toHaveAttribute(
      'href',
      '/weakness',
    )
    // 没有题目就不显示题目，也不出现掌握结论。
    expect(screen.queryByTestId('review-question')).not.toBeInTheDocument()
    expect(screen.queryByText(/已掌握/)).not.toBeInTheDocument()
    expect(screen.getByTestId('review-summary')).toHaveTextContent('待开始 0 个')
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
    expect(alert).toHaveTextContent('读取复习会话失败：会话接口不可用')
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
    expect(alert).toHaveTextContent('读取复习排期失败：排期接口不可用')
    expect(await screen.findByTestId('review-question')).toHaveTextContent('补全哨兵模式')
    expect(screen.getByTestId('review-evidence-next')).toHaveTextContent(
      '还没安排下次复习',
    )
  })

  it('surfaces a failed session detail read instead of showing an empty session', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    getReviewSessionMock.mockRejectedValue(new Error('会话详情不可用'))

    renderReview()

    const alert = await screen.findByTestId('review-detail-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('读取所选会话失败：会话详情不可用')
    expect(screen.queryByTestId('review-question')).not.toBeInTheDocument()
  })

  it('shows recorded upcoming checks in the empty state from real schedules', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession({ id: 's_done', state: 'completed' })])
    listReviewSchedulesMock.mockResolvedValue([makeSchedule({ sessionId: 's_done' })])

    renderReview()

    const upcoming = await screen.findByTestId('review-upcoming')
    // 已记录的排期行是列表项：书名与日期都是同一行的数据。
    expect(within(upcoming).getByRole('listitem')).toHaveTextContent('第一章 内存模型')
    expect(within(upcoming).getByRole('listitem')).toHaveTextContent('2026-11-10（3 天后）')
  })
})

describe('ReviewPage 模型配置与会话选择', () => {
  // M4：`getConfigStatus().configured` 不是第二条事实源。
  // `/api/desktop/config/status` 的 llm 段已由 provider 侧投影
  // （backend/app/services/desktop_llm_projection.py：对当前选中的 provider 做
  // selection + credential_readable），与 `/api/agent/capability` 的
  // credential_configured 同一语义。本用例钉住前端只把这个投影值当作就绪事实：
  // 它说可用时模型动作就开放，不另拼第二份判断。
  it('uses the provider-projected configured flag as the only readiness fact', async () => {
    getConfigStatusMock.mockResolvedValue(CONFIGURED)
    listReviewSessionsMock.mockResolvedValue([makeSession()])

    renderReview()

    // 投影说可用：不出现「尚未配置模型」的提示，本地动作可用。
    await screen.findByTestId('review-question')
    expect(screen.queryByTestId('review-unconfigured')).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: '生成提示（本机）' })).toBeEnabled()
    // 只读一次投影值；页面不持有自己的“已配置”推断。
    expect(getConfigStatusMock).toHaveBeenCalledTimes(1)
  })

  it('disables model actions with an explicit reason and keeps local work available', async () => {
    getConfigStatusMock.mockResolvedValue(UNCONFIGURED)
    listReviewSessionsMock.mockResolvedValue([makeSession()])

    renderReview()

    const notice = await screen.findByTestId('review-unconfigured')
    expect(notice).toHaveAttribute('role', 'alert')
    expect(notice).toHaveTextContent('尚未配置模型：模型相关动作已禁用')
    // 需要模型生成的动作显式禁用并说明原因。
    expect(await screen.findByRole('button', { name: '换一种考法' })).toBeDisabled()
    // 本页的提示与作答不依赖模型，照常可用。
    expect(await screen.findByRole('button', { name: '生成提示（本机）' })).toBeEnabled()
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

describe('复习闭环：开始、结束与历史回读', () => {
  const PREPARED = makeSession({ state: 'prepared', revision: 1, startedAt: null })

  it('starts a prepared session through activate and trusts the response body', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([PREPARED])
    getReviewSessionMock.mockResolvedValue(PREPARED)
    activateReviewSessionMock.mockResolvedValue(
      makeSession({ state: 'active', revision: 2, startedAt: '2026-11-07T04:00:00Z' }),
    )

    renderReview()

    const start = await screen.findByRole('button', { name: '开始这回复习' })
    await user.click(start)

    await waitFor(() => expect(activateReviewSessionMock).toHaveBeenCalledWith('s1', 1))
    // 状态来自响应体：结束后出现「结束」控制，说明页面没有本地猜一个状态。
    expect(await screen.findByRole('button', { name: '结束这次复习' })).toBeInTheDocument()
    expect(screen.getByTestId('review-workspace')).toHaveAttribute('data-session-id', 's1')
  })

  it('does not pretend a prepared session can be answered', async () => {
    listReviewSessionsMock.mockResolvedValue([PREPARED])
    getReviewSessionMock.mockResolvedValue(PREPARED)

    renderReview()

    const notice = await screen.findByTestId('review-not-active')
    expect(notice).toHaveTextContent('开始这回复习')
    expect(await screen.findByRole('button', { name: '检查填空并验证' })).toBeDisabled()
  })

  it('shows a refused activation as an explicit error instead of a bare 409', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([PREPARED])
    getReviewSessionMock.mockResolvedValue(PREPARED)
    activateReviewSessionMock.mockRejectedValue(
      new ReviewApiError('复习会话状态已变化，请重新读取。', 'REVISION_CONFLICT', 409),
    )

    renderReview()

    await user.click(await screen.findByRole('button', { name: '开始这回复习' }))
    const alert = await screen.findByTestId('review-transition-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('版本已过期')
    expect(screen.queryByRole('button', { name: '结束这次复习' })).not.toBeInTheDocument()
  })

  it('closes an active session through close and says completion is not mastery', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    getReviewSessionMock.mockResolvedValue(makeSession())
    closeReviewSessionMock.mockResolvedValue(
      makeSession({ state: 'completed', revision: 3, endedAt: '2026-11-07T04:00:00Z' }),
    )

    renderReview()

    await user.click(await screen.findByRole('button', { name: '结束这次复习' }))

    await waitFor(() => expect(closeReviewSessionMock).toHaveBeenCalledWith('s1', 2, 'completed'))
    const notice = await screen.findByTestId('review-close-notice')
    expect(notice).toHaveTextContent('不代表已经掌握')
    // 已结束的会话不再被画成待办。
    expect(screen.queryByTestId('review-workspace')).not.toBeInTheDocument()
    expect(await screen.findByTestId('review-history')).toBeInTheDocument()
  })

  it('reads a finished session back from the recorded rows, read-only', async () => {
    const user = userEvent.setup()
    const finished = makeSession({
      id: 's_done',
      state: 'completed',
      revision: 3,
      endedAt: '2026-11-07T03:00:00Z',
    })
    listReviewSessionsMock.mockResolvedValue([finished])
    getReviewSessionMock.mockResolvedValue(
      makeSession(
        {
          id: 's_done',
          state: 'completed',
          revision: 3,
          endedAt: '2026-11-07T03:00:00Z',
        },
        {
          responses: [
            {
              id: 'r1',
              sessionId: 's_done',
              promptId: 'p1',
              body: 'container=top',
              selfAssessment: 'partial',
              selfAssessmentSource: 'model_inference',
              sourceType: 'model_inference',
              hintUsed: false,
              occurredAt: '2026-11-07T02:00:00Z',
              observationId: null,
              createdAt: '2026-11-07T02:00:00Z',
              feedbacks: [],
              verification: null,
              capabilityConclusion: null,
            },
          ],
        },
      ),
    )

    renderReview()

    const history = await screen.findByTestId('review-history')
    await user.click(within(history).getByRole('button', { name: /第一章 内存模型/ }))

    await waitFor(() => expect(getReviewSessionMock).toHaveBeenCalledWith('s_done'))
    const detail = await screen.findByTestId('review-history-detail')
    expect(detail).toHaveTextContent(/补全哨兵模式/)
    expect(detail).toHaveTextContent(/container=top/)
    expect(detail).toHaveTextContent('其它来源自评（model_inference）：部分记得')
    expect(detail).not.toHaveTextContent('部分记得（自报）')
    // 历史回读是只读的：没有作答按钮。
    expect(
      within(detail).queryByRole('button', { name: '检查填空并验证' }),
    ).not.toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// B2：复习页信息架构。队列与操作入口、操作后的反馈、完成后的状态变化都要看得见，
// 且不得伪造队列或学习成绩。
// ---------------------------------------------------------------------------
describe('ReviewPage queue feedback', () => {
  it('says what changed after finishing: the session leaves the queue for history', async () => {
    const user = userEvent.setup()
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    getReviewSessionMock.mockResolvedValue(makeSession())
    closeReviewSessionMock.mockResolvedValue(
      makeSession({ state: 'completed', revision: 3, endedAt: '2026-11-07T04:00:00Z' }),
    )

    renderReview()

    await user.click(await screen.findByRole('button', { name: '结束这次复习' }))

    const notice = await screen.findByTestId('review-close-notice')
    expect(notice).toHaveTextContent('已移到下方「已结束的复习」')
    expect(notice).toHaveTextContent('队列里已经没有待处理的会话')

    // 状态变化可观察：待处理清零、已结束 1 个、空队列提示与历史段同时出现。
    await waitFor(() =>
      expect(screen.getByTestId('review-summary')).toHaveTextContent('已结束 1 个'),
    )
    expect(screen.getByTestId('review-summary')).toHaveTextContent('待开始 0 个')
    expect(await screen.findByTestId('review-empty')).toBeInTheDocument()
    expect(screen.getByTestId('review-history')).toHaveTextContent('已结束的复习（1）')
  })

  it('names the queue and where its actions live instead of leaving the chips unexplained', async () => {
    listReviewSessionsMock.mockResolvedValue([makeSession()])
    getReviewSessionMock.mockResolvedValue(makeSession())

    renderReview()

    const queue = await screen.findByTestId('review-session-list')
    const section = queue.closest('section')
    expect(section).not.toBeNull()
    // 队列区有自己的标题与「操作在下方」的指引，不靠猜。
    expect(within(section as HTMLElement).getByRole('heading', { name: /复习会话（1）/ })).toBeInTheDocument()
    expect(within(section as HTMLElement).getByTestId('review-queue-guidance')).toHaveTextContent(
      '当前会话操作',
    )
    // 操作区也有标题，键盘/读屏用户能找到它。
    expect(
      await screen.findByRole('heading', { name: '当前会话操作' }),
    ).toBeInTheDocument()
    // 不伪造成绩：页面上没有凭空出现的掌握结论，也不出现工程术语「历史兼容」。
    expect(screen.queryByText(/已掌握/)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '历史薄弱点' })).toBeInTheDocument()
    expect(screen.queryByText(/历史兼容/)).not.toBeInTheDocument()
  })
})
