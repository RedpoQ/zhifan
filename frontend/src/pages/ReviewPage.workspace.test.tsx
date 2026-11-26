import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getReviewSession,
  listReviewSchedules,
  listReviewSessions,
  recordReviewFeedback,
  recordReviewHint,
  recordReviewResponse,
  scheduleReviewNextCheck,
  type ReviewFeedback,
  type ReviewHint,
  type ReviewInteraction,
  type ReviewPrompt,
  type ReviewRecords,
  type ReviewResponse,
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
const recordReviewHintMock = vi.mocked(recordReviewHint)
const recordReviewResponseMock = vi.mocked(recordReviewResponse)
const recordReviewFeedbackMock = vi.mocked(recordReviewFeedback)
const scheduleReviewNextCheckMock = vi.mocked(scheduleReviewNextCheck)
const getConfigStatusMock = vi.mocked(getConfigStatus)

function makePrompt(
  interaction: ReviewInteraction,
  body: string,
  id = 'p1',
  sequence = 1,
): ReviewPrompt {
  return {
    id,
    sessionId: 's1',
    sequence,
    interaction,
    body,
    origin: 'model',
    originRef: null,
    createdAt: '2026-11-06T00:00:00Z',
  }
}

function makeResponse(overrides: Partial<ReviewResponse> = {}): ReviewResponse {
  return {
    id: 'r1',
    sessionId: 's1',
    promptId: 'p1',
    body: '回答',
    selfAssessment: null,
    selfAssessmentSource: null,
    sourceType: 'user_report',
    hintUsed: false,
    occurredAt: '2026-11-07T00:00:00Z',
    observationId: null,
    createdAt: '2026-11-07T00:00:00Z',
    feedbacks: [],
    verification: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function makeHint(overrides: Partial<ReviewHint> = {}): ReviewHint {
  return {
    id: 'h1',
    sessionId: 's1',
    promptId: 'p1',
    level: 1,
    body: '先自己回忆第一章。',
    revealedAt: '2026-11-07T00:00:00Z',
    createdAt: '2026-11-07T00:00:00Z',
    ...overrides,
  }
}

function makeFeedback(overrides: Partial<ReviewFeedback> = {}): ReviewFeedback {
  return {
    id: 'f1',
    responseId: 'r1',
    sourceType: 'model_inference',
    verdict: 'partial',
    body: '第二空写成了 None。',
    modelRef: 'deepseek-v3',
    producedAt: '2026-11-07T00:00:00Z',
    createdAt: '2026-11-07T00:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function makeSession(
  prompts: ReviewPrompt[],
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
    records: { prompts, hints: [], responses: [], teachingSegments: [], ...records },
  }
}

function renderReview() {
  return render(<MemoryRouter><ReviewPage /></MemoryRouter>)
}

let hintSequence = 0
let feedbackSequence = 0

beforeEach(() => {
  vi.clearAllMocks()
  hintSequence = 0
  feedbackSequence = 0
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
  recordReviewResponseMock.mockImplementation((_sessionId, input) =>
    Promise.resolve({
      status: 'applied',
      response: makeResponse({
        body: input?.body ?? '',
        selfAssessment: input?.selfAssessment ?? null,
      }),
    }),
  )
  recordReviewHintMock.mockImplementation((_sessionId, input) => {
    hintSequence += 1
    return Promise.resolve({
      status: 'applied',
      hint: makeHint({
        id: `h${hintSequence}`,
        body: input?.body ?? '',
        level: input?.level ?? null,
      }),
    })
  })
  recordReviewFeedbackMock.mockImplementation((_sessionId, _responseId, input) => {
    feedbackSequence += 1
    return Promise.resolve({
      status: 'applied',
      feedback: makeFeedback({
        id: `f${feedbackSequence}`,
        sourceType: input?.sourceType ?? 'model_inference',
        verdict: input?.verdict ?? null,
        body: input?.body ?? '',
      }),
    })
  })
  scheduleReviewNextCheckMock.mockImplementation((_sessionId, input) =>
    Promise.resolve({
      schedule: {
        id: 'sch1',
        sessionId: 's1',
        scopeKind: 'resource_section',
        scope: { documentId: 'doc_1', unitId: 'unit_1' },
        dueAt: input?.dueAt ?? null,
        state: 'scheduled',
        reason: 'explicit_due_at',
        evidence: {},
        revision: 1,
        createdAt: '2026-11-07T00:00:00Z',
        updatedAt: '2026-11-07T00:00:00Z',
        mastery: null,
        capabilityConclusion: null,
      },
      suggestion: {
        sessionId: 's1',
        dueAt: input?.dueAt ?? null,
        reasons: ['explicit_due_at'],
        evidence: {
          promptCount: 1,
          unansweredPromptCount: 0,
          hintCount: 0,
          responseCount: 1,
          teachingSegmentCount: 0,
          selfAssessments: [],
        },
        orderingBasis: 'explicit_due_at_or_user_choice',
        mastery: null,
        capabilityConclusion: null,
      },
    }),
  )
})

describe('复习工作区：按题型作答', () => {
  it('renders blanks and checkboxes for a fill/multi prompt and writes a labelled answer', async () => {
    const user = userEvent.setup()
    const prompt = makePrompt(
      'recall',
      '补全哨兵模式：\ncontainer=___ 否则 ___\nA. 用 None 作为哨兵\nB. 用 object() 作为哨兵',
      'p1',
    )
    const session = makeSession([prompt])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    await screen.findByTestId('review-answer-fill')
    expect(screen.getByTestId('review-blank-1')).toBeInTheDocument()
    expect(screen.getByTestId('review-blank-2')).toBeInTheDocument()
    expect(screen.getByTestId('review-check-A')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '检查填空并验证' }))
    const invalid = await screen.findByTestId('review-answer-notice')
    expect(invalid).toHaveAttribute('role', 'alert')
    expect(invalid).toHaveTextContent('先填空或勾选至少一项，再提交。')
    expect(recordReviewResponseMock).not.toHaveBeenCalled()

    fireEvent.change(screen.getByTestId('review-blank-1'), { target: { value: 'None' } })
    fireEvent.change(screen.getByTestId('review-blank-2'), { target: { value: 'list()' } })
    await user.click(screen.getByTestId('review-check-A'))
    await user.click(screen.getByRole('button', { name: '检查填空并验证' }))

    await waitFor(() => expect(recordReviewResponseMock).toHaveBeenCalledTimes(1))
    const payload = recordReviewResponseMock.mock.calls[0][1]
    expect(payload.body).toBe('填空1：None；填空2：list()；勾选：A')
    expect(payload.promptId).toBe('p1')
    expect(payload.sourceType).toBe('user_report')
    expect(payload.dedupeKey).toMatch(/^review-page-response:/)
    expect(await screen.findByTestId('review-answer-notice')).toHaveTextContent(
      '作答已记录（本人填写）。',
    )
  })

  it('renders a radio group for a single-choice prompt', async () => {
    const user = userEvent.setup()
    const session = makeSession([
      makePrompt('apply', 'A. 定义时求值一次\nB. 每次调用重新求值'),
    ])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    expect(await screen.findByTestId('review-answer-single')).toBeInTheDocument()
    await user.click(screen.getByTestId('review-option-B'))
    await user.click(screen.getByRole('button', { name: '提交单选答案' }))

    await waitFor(() => expect(recordReviewResponseMock).toHaveBeenCalledTimes(1))
    expect(recordReviewResponseMock.mock.calls[0][1].body).toBe('选择 B. 每次调用重新求值')
  })

  it('renders a text area for a concept self-explanation and passes the self-assessment', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '为什么默认参数只在定义时求值？')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    await screen.findByTestId('review-answer-explain')
    fireEvent.change(screen.getByLabelText('用你自己的话说明'), {
      target: { value: '因为 def 是一条可执行语句。' },
    })
    await user.selectOptions(screen.getByTestId('review-self-assessment'), 'partial')
    await user.click(screen.getByRole('button', { name: '确认概念理解并记入系统' }))

    await waitFor(() => expect(recordReviewResponseMock).toHaveBeenCalledTimes(1))
    const payload = recordReviewResponseMock.mock.calls[0][1]
    expect(payload.body).toBe('因为 def 是一条可执行语句。')
    expect(payload.selfAssessment).toBe('partial')
    expect(screen.getByTestId('review-evidence-state')).toHaveTextContent(
      '我的自评（用户自报）：部分记得',
    )
    expect(screen.getByTestId('review-evidence-state')).toHaveTextContent('自评是用户自报，不是判定')
    expect(screen.getByTestId('review-evidence-state')).not.toHaveTextContent('不是用户自报')
  })

  it('says code execution is unsupported instead of pretending the page can run code', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('code', '写一个安全实现并说明断言结果')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const notice = await screen.findByTestId('review-code-unsupported')
    expect(notice).toHaveTextContent('后端没有代码执行接口')
    expect(screen.queryByRole('button', { name: '运行代码' })).not.toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('代码与运行结论'), {
      target: { value: 'def safe(x=None): ...' },
    })
    await user.click(screen.getByRole('button', { name: '检查答案并提交' }))

    await waitFor(() => expect(recordReviewResponseMock).toHaveBeenCalledTimes(1))
    expect(recordReviewResponseMock.mock.calls[0][1].body).toBe('def safe(x=None): ...')
  })
})

describe('复习工作区：提示、幂等与失败', () => {
  it('records each requested hint level and shows how many were used', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const hintButton = await screen.findByRole('button', { name: '生成提示（本机）' })
    // 提示由本机按会话事实生成：这个按钮的文案不得把来源说成 Agent / 模型 / AI。
    expect(hintButton).not.toHaveAccessibleName(/Agent|模型|AI/)
    await user.click(hintButton)
    await waitFor(() => expect(recordReviewHintMock).toHaveBeenCalledTimes(1))
    const first = recordReviewHintMock.mock.calls[0][1]
    expect(first.level).toBe(1)
    expect(first.promptId).toBe('p1')
    expect(first.dedupeKey).toMatch(/^review-page-hint:/)
    expect(first.body).toContain('先自己回忆')
    expect(first.body).not.toContain('__defaults__')
    expect(await screen.findByTestId('review-hint-count')).toHaveTextContent('已用提示 1 次')

    await user.click(screen.getByRole('button', { name: '生成提示（本机）' }))
    await waitFor(() => expect(recordReviewHintMock).toHaveBeenCalledTimes(2))
    expect(recordReviewHintMock.mock.calls[1][1].level).toBe(2)
    expect(await screen.findByTestId('review-hint-count')).toHaveTextContent('已用提示 2 次')
    expect(screen.getByTestId('review-evidence-hints')).toHaveTextContent('已用提示 2 次')
  })

  it('does not send a second response while the first submit is still in flight', async () => {
    renderReviewSinglePrompt()
    // 用可控的 deferred：测试结束前一定 resolve，避免把「永不完成」的写入留在事件循环里。
    let settle: ((value: Awaited<ReturnType<typeof recordReviewResponse>>) => void) | null = null
    recordReviewResponseMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          settle = resolve
        }),
    )

    const button = await screen.findByRole('button', { name: '检查填空并验证' })
    fireEvent.change(screen.getByTestId('review-blank-1'), { target: { value: 'None' } })

    // 同一次事件循环里的两次点击：DOM 的 disabled 还来不及生效，只能由 single-flight 守卫挡住。
    act(() => {
      button.click()
      button.click()
    })

    expect(recordReviewResponseMock).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '提交中…' })).toBeDisabled(),
    )

    await act(async () => {
      settle?.({ status: 'applied', response: makeResponse({ body: '填空1：None' }) })
    })
    expect(await screen.findByTestId('review-answer-notice')).toHaveTextContent(
      '作答已记录（本人填写）。',
    )
  })

  it('shows a failed answer write instead of claiming success', async () => {
    const user = userEvent.setup()
    renderReviewSinglePrompt()
    recordReviewResponseMock.mockRejectedValue(new Error('网络中断'))

    fireEvent.change(await screen.findByTestId('review-blank-1'), { target: { value: 'None' } })
    await user.click(screen.getByRole('button', { name: '检查填空并验证' }))

    const alert = await screen.findByTestId('review-answer-notice')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('保存失败：网络中断')
    expect(screen.queryByText(/作答已记录/)).not.toBeInTheDocument()
    // 证据格没有被伪造成「已作答」。
    expect(screen.getByTestId('review-evidence-state')).toHaveTextContent('尚未作答')
  })

  it('shows a failed hint write instead of counting it', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])
    recordReviewHintMock.mockRejectedValue(new Error('提示接口不可用'))

    renderReview()

    await user.click(await screen.findByRole('button', { name: '生成提示（本机）' }))

    const alert = await screen.findByTestId('review-hint-notice')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('保存失败：提示接口不可用')
    expect(screen.queryByTestId('review-hint-count')).not.toBeInTheDocument()
  })

  function renderReviewSinglePrompt() {
    const session = makeSession([makePrompt('recall', '补全：container=___')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])
    return renderReview()
  }
})

describe('复习工作区：反馈与下次复习', () => {
  it('records the learner verdict as user_report and labels its source', async () => {
    const user = userEvent.setup()
    const response = makeResponse({ id: 'r1', promptId: 'p1' })
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')], {
      responses: [response],
    })
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const panel = await screen.findByTestId('review-feedback-panel')
    expect(panel).toHaveTextContent('还没有反馈记录。')

    await user.selectOptions(within(panel).getByTestId('review-feedback-verdict'), 'partial')
    fireEvent.change(within(panel).getByLabelText('核对说明'), {
      target: { value: '第二个空写错了' },
    })
    await user.click(within(panel).getByRole('button', { name: '记录我的核对结论' }))

    await waitFor(() => expect(recordReviewFeedbackMock).toHaveBeenCalledTimes(1))
    const payload = recordReviewFeedbackMock.mock.calls[0][2]
    expect(payload.sourceType).toBe('user_report')
    expect(payload.verdict).toBe('partial')
    expect(payload.dedupeKey).toMatch(/^review-page-feedback:/)

    const item = await screen.findByTestId('review-feedback-item')
    expect(item).toHaveTextContent('用户补充')
    expect(item).not.toHaveTextContent('user_report')
    expect(item).toHaveTextContent('部分正确')
    expect(item).toHaveTextContent('第二个空写错了')
    expect(within(panel).getByTestId('review-feedback-notice')).toHaveTextContent(
      '已记录你的核对结论（本人自报，不算模型判定）。',
    )
  })

  it('keeps model feedback attributed to the model instead of merging it with the learner', async () => {
    const response = makeResponse({
      id: 'r1',
      feedbacks: [makeFeedback({ sourceType: 'model_inference', verdict: 'partial' })],
    })
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')], {
      responses: [response],
    })
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const item = await screen.findByTestId('review-feedback-item')
    expect(item).toHaveTextContent('模型反馈')
    expect(item).not.toHaveTextContent('model_inference')
    expect(item).toHaveTextContent('部分正确')
    expect(item).toHaveTextContent('第二空写成了 None。')
    expect(screen.getByTestId('review-evidence-state')).toHaveTextContent('已记录 1 次作答')
    expect(screen.queryByText(/已掌握|掌握率/)).not.toBeInTheDocument()
  })

  it('writes the chosen interval and reports the scheduled date as the date the learner chose', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const first = await screen.findByTestId('review-evidence-next')
    expect(first).toHaveTextContent('还没安排下次复习')
    // 后端 `_suggestion()` 只回显调用方传入的 `due_at`，不推算日期；界面也不许暗示有算法排期。
    expect(first).not.toHaveTextContent(/算法|推荐/)
    await user.click(screen.getByRole('button', { name: '3 天后' }))

    await waitFor(() => expect(scheduleReviewNextCheckMock).toHaveBeenCalledTimes(1))
    const payload = scheduleReviewNextCheckMock.mock.calls[0][1]
    expect(payload?.dueAt).toBe('2026-11-10')
    expect(payload?.dedupeKey).toMatch(/^review-page-schedule:/)
    const next = await screen.findByTestId('review-evidence-next')
    expect(next).toHaveTextContent('下次复习：2026-11-10（3 天后）')
    expect(next).not.toHaveTextContent(/算法|推荐/)
    expect(screen.getByTestId('review-schedule-basis')).toHaveTextContent('已手动指定检查时间')
  })

  it('shows the recorded schedule date on load and keeps "尚未安排" when the write fails', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])
    listReviewSchedulesMock.mockResolvedValue([
      {
        id: 'sch1',
        sessionId: 's1',
        scopeKind: 'resource_section',
        scope: { documentId: 'doc_1', unitId: 'unit_1' },
        dueAt: '2026-11-08',
        state: 'scheduled',
        reason: 'explicit_due_at',
        evidence: {},
        revision: 1,
        createdAt: '2026-11-07T00:00:00Z',
        updatedAt: '2026-11-07T00:00:00Z',
        mastery: null,
        capabilityConclusion: null,
      },
    ])

    renderReview()

    const loaded = await screen.findByTestId('review-evidence-next')
    expect(loaded).toHaveTextContent('下次复习：2026-11-08（明天）')
    expect(loaded).not.toHaveTextContent(/算法|推荐/)

    scheduleReviewNextCheckMock.mockRejectedValue(new Error('排期写入失败'))
    await user.click(screen.getByRole('button', { name: '7 天后' }))

    const alert = await screen.findByTestId('review-schedule-notice')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('保存失败：排期写入失败')
    expect(screen.getByTestId('review-evidence-next')).toHaveTextContent('2026-11-08（明天）')
  })

  it('does not invent a question for a session without prompts', async () => {
    const session = makeSession([])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    expect(await screen.findByTestId('review-no-prompt')).toHaveTextContent(
      '这个复习会话还没有题目',
    )
    expect(screen.queryByTestId('review-question')).not.toBeInTheDocument()
  })
})

describe('复习参考：来源原文，取不到就明说', () => {
  it('stays closed while recalling, then shows only the source it really has', async () => {
    const user = userEvent.setup()
    const session = makeSession([makePrompt('explain', '解释默认参数的生命周期')])
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    await screen.findByTestId('review-answer-explain')
    // 提交之前没有参考入口：先独立回忆。
    expect(screen.queryByTestId('review-reference')).not.toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('用你自己的话说明'), {
      target: { value: '因为 def 是一条可执行语句。' },
    })
    await user.click(screen.getByRole('button', { name: '确认概念理解并记入系统' }))

    const reference = await screen.findByTestId('review-reference')
    // 默认折叠：只出现入口，不出现内容。
    expect(within(reference).queryByTestId('review-reference-body')).not.toBeInTheDocument()

    await user.click(within(reference).getByRole('button', { name: '看参考' }))
    const body = await within(reference).findByTestId('review-reference-body')
    // 题目表没有原文/摘要字段（m0006 只有 body/origin/origin_ref），所以这里只能说实话。
    expect(body).toHaveTextContent('当前没有可核对的原文：这条复习题没有关联原文片段')
    expect(body).toHaveTextContent('第一章 内存模型')
    expect(within(body).getByRole('link', { name: '回到原文' })).toHaveAttribute(
      'href',
      '/read/doc_1/unit_1',
    )
    expect(body).toHaveTextContent('这不是系统答案')
    expect(screen.queryByText(/标准答案/)).not.toBeInTheDocument()
    // 没有原文时不许用题干、摘要或模型生成内容顶替。
    expect(within(body).queryByTestId('review-reference-quote')).not.toBeInTheDocument()
    expect(body).not.toHaveTextContent('解释默认参数的生命周期')
  })

  it('says the scope has no readable source instead of inventing a passage', async () => {
    const user = userEvent.setup()
    const base = makeSession([makePrompt('explain', '闭包捕获的是变量还是值？')], {
      responses: [makeResponse({ body: '捕获变量。', promptId: 'p1' })],
    })
    const session: ReviewSession = {
      ...base,
      scopeKind: 'concept',
      scope: { conceptId: 'concept_closure', label: '闭包' },
    }
    getReviewSessionMock.mockResolvedValue(session)
    listReviewSessionsMock.mockResolvedValue([session])

    renderReview()

    const reference = await screen.findByTestId('review-reference')
    await user.click(within(reference).getByRole('button', { name: '看参考' }))
    const body = await within(reference).findByTestId('review-reference-body')
    expect(body).toHaveTextContent('当前没有可核对的原文')
    expect(body).toHaveTextContent('这个范围没有可回看的阅读位置')
    expect(within(body).queryByRole('link', { name: '回到原文' })).not.toBeInTheDocument()
    expect(within(body).queryByTestId('review-reference-quote')).not.toBeInTheDocument()
  })
})
