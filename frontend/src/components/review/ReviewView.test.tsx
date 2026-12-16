import { StrictMode } from 'react'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ReviewSession } from '@/lib/clients/review'

import { REVIEW_COMPLETION_NOTICE } from '@/lib/clients/review'
import {
  REVIEW_FEEDBACK_SOURCE_LABELS,
  reviewSelfAssessmentLabel,
  SUGGESTION_REASON_LABELS,
} from '@/lib/review/review-labels'

import { ReviewTabRenderer, ReviewView } from './ReviewView'

/**
 * fixture 数据（题目/提示/回答原文）与会话错误原文：一类是 payload，一类是错误提示。
 * 界面标签（自报 / 模型反馈 / 建议原因 / 完成声明）一律引用 `lib/review` 的唯一来源。
 */
const RECORDS = {
  prompt: '需要有序数组。',
  hint: '先想适用条件。',
  feedback: '还要说明随机访问。',
}
const DRAFT = '先写一半的回答'
const SESSION_ERROR = '复习会话不存在。'
/** 保留的文案：完成声明（活动结束 ≠ 已掌握）里的那句话由 lib 提供。 */
const COMPLETION_CLAIM = REVIEW_COMPLETION_NOTICE
/** 已下线/不得出现的措辞（反向断言）。 */
const MASTERY_CLAIM = /已掌握/
const MASTERY_RATE = /掌握率 [0-9]/
/** 缺省句（空态关键句）：due 未知时如实说“未设定”，不排成最差。 */
const NO_DUE = '未设定明确时间'
import { ReviewSessionAdapter } from './review-session-adapter'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function session(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: 'review-session-1',
    scopeKind: 'note',
    scope: { noteId: 'note-1', noteRevision: 2 },
    state: 'active',
    revision: 3,
    activityId: 'activity-1',
    title: '复习笔记',
    createdAt: '2026-11-05T10:00:00+00:00',
    updatedAt: '2026-11-05T10:05:00+00:00',
    startedAt: '2026-11-05T10:01:00+00:00',
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    records: {
      prompts: [
        {
          id: 'prompt-1',
          sessionId: 'review-session-1',
          sequence: 1,
          interaction: 'recall',
          body: '复述要点。',
          origin: 'user',
          originRef: null,
          createdAt: '2026-11-05T10:02:00+00:00',
        },
      ],
      hints: [
        {
          id: 'hint-1',
          sessionId: 'review-session-1',
          promptId: 'prompt-1',
          level: 1,
          body: '先想适用条件。',
          revealedAt: '2026-11-05T10:02:30+00:00',
          createdAt: '2026-11-05T10:02:30+00:00',
        },
      ],
      responses: [
        {
          id: 'response-1',
          sessionId: 'review-session-1',
          promptId: 'prompt-1',
          body: '需要有序数组。',
          selfAssessment: 'partial',
          selfAssessmentSource: 'model_inference',
          sourceType: 'user_report',
          hintUsed: true,
          occurredAt: '2026-11-05T10:03:00+00:00',
          observationId: null,
          createdAt: '2026-11-05T10:03:00+00:00',
          feedbacks: [
            {
              id: 'feedback-1',
              responseId: 'response-1',
              sourceType: 'model_inference',
              verdict: 'partial',
              body: '还要说明随机访问。',
              modelRef: 'test-model',
              producedAt: '2026-11-05T10:03:30+00:00',
              createdAt: '2026-11-05T10:03:30+00:00',
              mastery: null,
              capabilityConclusion: null,
            },
          ],
          verification: null,
          capabilityConclusion: null,
        },
      ],
      teachingSegments: [
        {
          id: 'segment-1',
          sessionId: 'review-session-1',
          reason: '需要补学',
          state: 'closed',
          artifactKind: null,
          artifactId: null,
          draftRef: 'draft:review-session-1',
          startedAt: '2026-11-05T10:04:00+00:00',
          endedAt: '2026-11-05T10:06:00+00:00',
        },
      ],
    },
    ...overrides,
  }
}

function respond(status: number, body: unknown) {
  return { status, contentType: 'application/json', text: JSON.stringify(body) }
}

/** 只带题目、没有任何回答的会话：作答闭环从这种真实状态开始。 */
function unanswered(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return session({
    records: {
      prompts: [PROMPT],
      hints: [],
      responses: [],
      teachingSegments: [],
    },
    ...overrides,
  })
}

const PROMPT = {
  id: 'prompt-1',
  sessionId: 'review-session-1',
  sequence: 1,
  interaction: 'recall' as const,
  body: '复述要点。',
  origin: 'user' as const,
  originRef: null,
  createdAt: '2026-11-05T10:02:00+00:00',
}

const ANSWER = {
  id: 'response-2',
  sessionId: 'review-session-1',
  promptId: 'prompt-1',
  body: '有序数组支持随机访问。',
  selfAssessment: null,
  selfAssessmentSource: null,
  sourceType: 'user_report' as const,
  hintUsed: false,
  occurredAt: '2026-11-05T10:07:00+00:00',
  observationId: null,
  createdAt: '2026-11-05T10:07:00+00:00',
  feedbacks: [],
  verification: null,
  capabilityConclusion: null,
}

function suggestionBody() {
  return {
    sessionId: 'review-session-1',
    dueAt: null,
    reasons: ['no_explicit_due_date'],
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
  }
}

/** 按方法 + 路径取真实发出的请求，避免依赖调用序号。 */
function requests(method: 'POST' | 'GET', pathPart: string) {
  return transport.send.mock.calls
    .map(([request]) => request as { method: string; path: string; json?: unknown })
    .filter((request) => request.method === method && request.path.includes(pathPart))
}

afterEach(() => {
  // 每个用例自己排队 transport 响应；未用完的 once 队列留在 reset 里，不能漏到下一个用例。
  vi.resetAllMocks()
})

describe('ReviewSessionAdapter', () => {
  it('loads a review ref and exposes the revision as the context revision', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    await adapter.load({ kind: 'review', id: 'review-session-1' })

    expect(adapter.getSnapshot()).toMatchObject({ status: 'ready' })
    expect(adapter.readContext()).toEqual({
      paneId: 'pane-1',
      tabId: 'tab-1',
      resource: { kind: 'review', id: 'review-session-1' },
      expectedRevision: 3,
    })
    adapter.release()
  })

  it('does not write a late response into a released adapter', async () => {
    let resolve: (value: unknown) => void = () => {}
    transport.send.mockReturnValueOnce(
      new Promise((settle) => {
        resolve = settle
      }),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    const loading = adapter.load({ kind: 'review', id: 'review-session-1' })
    adapter.release()
    resolve(respond(200, session()))
    await loading

    expect(adapter.getSnapshot().status).toBe('loading')
  })

  it('tracks the local draft so a tab close can ask about unsaved text', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    expect(adapter.isDirty()).toBe(false)
    adapter.setDraft(DRAFT)
    expect(adapter.isDirty()).toBe(true)

    const restored = new ReviewSessionAdapter({ paneId: 'pane-2', tabId: 'tab-2' })
    restored.restoreState(adapter.serializeState())
    expect(restored.getViewState().draft).toBe(DRAFT)
    expect(restored.serializeState()).toMatchObject({ schemaVersion: 1 })
    adapter.release()
  })

  it('refuses a non-review content ref instead of loading the wrong resource', async () => {
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })

    await adapter.load({ kind: 'note', id: 'note-1' })

    expect(transport.send).not.toHaveBeenCalled()
    expect(adapter.getSnapshot()).toMatchObject({ status: 'error' })
    adapter.release()
  })
})

describe('ReviewView', () => {
  it('labels a stored verdict in the learner’s language', async () => {
    transport.send.mockResolvedValueOnce(respond(200, session({ state: 'completed' })))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-feedback')).toHaveTextContent('结论：部分正确')
    expect(screen.getByTestId('review-feedback')).not.toHaveTextContent('partial')
    adapter.release()
  })

  it('renders hints and responses apart and never claims mastery on completion', async () => {
    const completed = session({
      state: 'completed',
      endedAt: '2026-11-05T10:10:00+00:00',
      revision: 4,
    })
    transport.send.mockResolvedValueOnce(respond(200, completed))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-completion-notice').textContent).toContain(COMPLETION_CLAIM)
    expect(screen.getByTestId('review-hints').textContent).toContain(RECORDS.hint)
    expect(screen.getByTestId('review-responses').textContent).toContain(RECORDS.prompt)
    expect(screen.getByTestId('review-self-assessment').textContent).toContain(
      // 来源也只说中文：`model_inference` 这种机器值不再渲染给学习者（D-34）。
      '其它来源自评（模型推断）',
    )
    expect(screen.getByTestId('review-self-assessment').textContent).not.toContain(
      'model_inference',
    )
    expect(screen.getByTestId('review-self-assessment').textContent).toContain(
      reviewSelfAssessmentLabel('partial', 'model_inference'),
    )
    expect(screen.getByTestId('review-feedback').textContent).toContain(
      REVIEW_FEEDBACK_SOURCE_LABELS.model_inference,
    )
    expect(screen.getByTestId('review-feedback').textContent).toContain(RECORDS.feedback)
    expect(screen.getByTestId('review-teaching-segments').textContent).toContain(
      'draft:review-session-1',
    )
    expect(screen.queryByText(MASTERY_CLAIM)).toBeNull()
    adapter.release()
  })

  it('explains a next check whose due date is unknown', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(200, {
          sessionId: 'review-session-1',
          dueAt: null,
          reasons: ['no_explicit_due_date', 'hint_was_used'],
          evidence: {
            promptCount: 1,
            unansweredPromptCount: 0,
            hintCount: 1,
            responseCount: 1,
            teachingSegmentCount: 0,
            selfAssessments: ['partial'],
          },
          orderingBasis: 'explicit_due_at_or_user_choice',
          mastery: null,
          capabilityConclusion: null,
        }),
      )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-suggestion-due').textContent).toContain(NO_DUE)
    expect(screen.getByTestId('review-next-suggestion').textContent).toContain(
      SUGGESTION_REASON_LABELS.hint_was_used,
    )
    expect(screen.getByTestId('review-suggestion-evidence').textContent).toContain('1')
    expect(screen.queryByText(MASTERY_RATE)).toBeNull()
    adapter.release()
  })

  it('shows a scoped error instead of an empty review', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: SESSION_ERROR } }),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-absent' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-view-error').textContent).toContain(SESSION_ERROR)
    adapter.release()
  })

  it('loads the review session when ReviewTabRenderer mounts under React StrictMode', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(200, {
          sessionId: 'review-session-1',
          dueAt: null,
          reasons: ['no_explicit_due_date'],
          evidence: {
            promptCount: 1,
            unansweredPromptCount: 0,
            hintCount: 0,
            responseCount: 0,
            teachingSegmentCount: 0,
            selfAssessments: [],
          },
          orderingBasis: 'explicit_due_at_or_user_choice',
          mastery: null,
          capabilityConclusion: null,
        }),
      )
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(
        respond(200, {
          sessionId: 'review-session-1',
          dueAt: null,
          reasons: ['no_explicit_due_date'],
          evidence: {
            promptCount: 1,
            unansweredPromptCount: 0,
            hintCount: 0,
            responseCount: 0,
            teachingSegmentCount: 0,
            selfAssessments: [],
          },
          orderingBasis: 'explicit_due_at_or_user_choice',
          mastery: null,
          capabilityConclusion: null,
        }),
      )

    render(
      <StrictMode>
        <ReviewTabRenderer
          content={{ kind: 'review', id: 'review-session-1' }}
          paneId="pane-1"
          tabId="tab-1"
          active
          adapter={null}
        />
      </StrictMode>,
    )

    expect(await screen.findByTestId('review-view')).toBeInTheDocument()
  })
})

/**
 * 共享工作区里的作答闭环（#120）：打开即激活、作答写进真实会话、结束可读、
 * 重试不重复写入。每一步都断言后端收到了什么，而不只是界面变了。
 */
describe('ReviewView 作答闭环', () => {
  async function mountUnanswered(overrides: Partial<ReviewSession> = {}) {
    transport.send
      .mockResolvedValueOnce(respond(200, unanswered(overrides)))
      .mockResolvedValueOnce(respond(200, suggestionBody()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })
    render(<ReviewView adapter={adapter} />)
    return adapter
  }

  it('prepared 会话打开即激活，并用会话的真实 revision 做前置条件', async () => {
    transport.send
      .mockResolvedValueOnce(
        respond(200, unanswered({ state: 'prepared', revision: 1, startedAt: null })),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))
      .mockResolvedValueOnce(respond(200, unanswered({ state: 'active', revision: 2 })))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    await waitFor(() => expect(requests('POST', '/activate')).toHaveLength(1))
    expect(requests('POST', '/activate')[0].path).toBe(
      '/api/review-sessions/review-session-1/activate',
    )
    expect(requests('POST', '/activate')[0].json).toEqual({ expectedRevision: 1 })
    await waitFor(() =>
      expect(screen.getByTestId('review-state').textContent).toContain('复习中'),
    )
    expect(screen.getByTestId('review-answer-input')).toBeInTheDocument()
    // 旧复习页只剩路由重定向：导向它的链接就是假入口。
    expect(screen.queryByRole('link', { name: '前往复习页作答' })).toBeNull()
    adapter.release()
  })

  it('开始失败后停在 prepared，并允许显式重试而不是自动循环', async () => {
    transport.send
      .mockResolvedValueOnce(
        respond(200, unanswered({ state: 'prepared', revision: 1, startedAt: null })),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))
      .mockResolvedValueOnce(
        respond(409, {
          detail: { code: 'REVISION_CONFLICT', message: '复习会话状态已变化，请重新读取。' },
        }),
      )
      .mockResolvedValueOnce(respond(200, unanswered({ state: 'prepared', revision: 1 })))
      .mockResolvedValueOnce(respond(200, suggestionBody()))
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-1' })

    render(<ReviewView adapter={adapter} />)

    expect(await screen.findByTestId('review-write-error')).toHaveTextContent('版本已过期')
    // 失败后不自动重发：只尝试过一次，页面上没有作答区。
    expect(requests('POST', '/activate')).toHaveLength(1)
    expect(screen.queryByTestId('review-answer-input')).toBeNull()

    const user = userEvent.setup()
    transport.send.mockResolvedValueOnce(respond(200, unanswered({ state: 'active', revision: 2 })))
    await user.click(screen.getByRole('button', { name: '重新开始这回复习' }))

    await waitFor(() => expect(requests('POST', '/activate')).toHaveLength(2))
    expect(await screen.findByTestId('review-answer-input')).toBeInTheDocument()
    adapter.release()
  })

  it('lets two submissions wait for the same saved review answer', async () => {
    const adapter = await mountUnanswered()
    let accept!: (reply: ReturnType<typeof respond>) => void
    const write = new Promise<ReturnType<typeof respond>>((resolve) => { accept = resolve })
    transport.send
      .mockReturnValueOnce(write)
      .mockResolvedValueOnce(respond(200, session()))
      .mockResolvedValueOnce(respond(200, suggestionBody()))
    let duplicateFinished = false
    const first = adapter.submitAnswer(ANSWER.body)
    const duplicate = adapter.submitAnswer(ANSWER.body).then(() => { duplicateFinished = true })

    await Promise.resolve()
    const finishedBeforeWrite = duplicateFinished
    accept(respond(200, { status: 'applied', response: ANSWER }))
    await Promise.all([first, duplicate])

    expect(finishedBeforeWrite).toBe(false)
    expect(requests('POST', '/responses')).toHaveLength(1)
    adapter.release()
  })

  it('保存作答写入真实会话，并回读出这条正式回答', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockResolvedValueOnce(respond(200, { status: 'applied', response: ANSWER }))
      .mockResolvedValueOnce(
        respond(
          200,
          session({
            revision: 4,
            records: {
              prompts: [PROMPT],
              hints: [],
              responses: [ANSWER],
              teachingSegments: [],
            },
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    await waitFor(() => expect(requests('POST', '/responses')).toHaveLength(1))
    expect(requests('POST', '/responses')[0].json).toMatchObject({
      promptId: 'prompt-1',
      body: ANSWER.body,
      sourceType: 'user_report',
      hintUsed: false,
    })
    expect(
      (requests('POST', '/responses')[0].json as { dedupeKey: string }).dedupeKey,
    ).toMatch(/^review-page-response:/)

    // 界面上的回答来自回读到的会话记录，不是本地的乐观副本。
    expect(await screen.findByText(ANSWER.body)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('review-answer-input')).toHaveValue(''),
    )
    expect(screen.queryByTestId('review-write-error')).toBeNull()
    adapter.release()
  })

  it('写入成功但读不回会话时，明确说已保存而不是假装失败', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockResolvedValueOnce(respond(200, { status: 'applied', response: ANSWER }))
      .mockRejectedValueOnce(new Error('读取超时'))
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    const error = await screen.findByTestId('review-write-error')
    expect(error).toHaveTextContent('已经保存')
    expect(requests('POST', '/responses')).toHaveLength(1)
    adapter.release()
  })

  it('同一份作答重试沿用同一幂等键，不会写成两条回答', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockRejectedValueOnce(new Error('网络中断'))
      .mockResolvedValueOnce(respond(200, { status: 'already_applied', response: ANSWER }))
      .mockResolvedValueOnce(
        respond(
          200,
          session({
            revision: 4,
            records: {
              prompts: [PROMPT],
              hints: [],
              responses: [ANSWER],
              teachingSegments: [],
            },
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))
    expect(await screen.findByTestId('review-write-error')).toHaveTextContent('网络中断')

    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    await waitFor(() => expect(requests('POST', '/responses')).toHaveLength(2))
    const [first, second] = requests('POST', '/responses').map(
      (request) => (request.json as { dedupeKey: string }).dedupeKey,
    )
    expect(second).toBe(first)
    expect(await screen.findByText(ANSWER.body)).toBeInTheDocument()
    adapter.release()
  })

  it('会话已在别处结束时报可读错误，并回读到真实的已结束状态', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockResolvedValueOnce(
        respond(409, {
          detail: {
            code: 'INVALID_SESSION_TRANSITION',
            message: '只有进行中的复习会话可以记录回答。',
          },
        }),
      )
      .mockResolvedValueOnce(
        respond(
          200,
          unanswered({
            state: 'completed',
            revision: 5,
            endedAt: '2026-11-05T10:09:00+00:00',
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    const error = await screen.findByTestId('review-write-error')
    expect(error).toHaveTextContent('已经结束')
    await waitFor(() =>
      expect(screen.getByTestId('review-state').textContent).toContain('本次复习已完成'),
    )
    expect(screen.getByTestId('review-completion-notice')).toBeInTheDocument()
    expect(screen.queryByTestId('review-answer-input')).toBeNull()
    adapter.release()
  })

  it('版本过期时提示页面版本已过期，而不是说写成了一条不存在的回答', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockResolvedValueOnce(
        respond(409, {
          detail: {
            code: 'REVISION_CONFLICT',
            message: '复习会话状态已变化，请重新读取。',
          },
        }),
      )
      .mockResolvedValueOnce(respond(200, unanswered({ revision: 4 })))
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    expect(await screen.findByTestId('review-write-error')).toHaveTextContent('版本已过期')
    // 回读拿到的是服务端当时的真实状态，因此界面不会留下一条假的回答。
    expect(screen.getByTestId('review-responses')).toHaveTextContent('还没有保存的回答。')
    adapter.release()
  })

  it('自评随作答单列保存，回看时与模型反馈分开', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()
    const answered = {
      ...ANSWER,
      selfAssessment: 'partial' as const,
      selfAssessmentSource: 'user_report' as const,
    }
    const modelFeedback = {
      id: 'feedback-model-1',
      responseId: ANSWER.id,
      sourceType: 'model_inference' as const,
      verdict: null,
      body: 'AI 要点：还要说明随机访问与插入代价。',
      modelRef: 'stub-model',
      producedAt: '2026-11-05T10:08:00+00:00',
      createdAt: '2026-11-05T10:08:00+00:00',
      mastery: null,
      capabilityConclusion: null,
    }
    transport.send
      .mockResolvedValueOnce(respond(200, { status: 'applied', response: answered }))
      .mockResolvedValueOnce(
        respond(
          200,
          session({
            revision: 4,
            records: {
              prompts: [PROMPT],
              hints: [],
              responses: [{ ...answered, feedbacks: [modelFeedback] }],
              teachingSegments: [],
            },
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.type(screen.getByTestId('review-answer-input'), ANSWER.body)
    await user.click(screen.getByRole('radio', { name: '部分记得' }))
    await user.click(screen.getByRole('button', { name: '保存这条作答' }))

    await waitFor(() => expect(requests('POST', '/responses')).toHaveLength(1))
    expect(requests('POST', '/responses')[0].json).toMatchObject({
      body: ANSWER.body,
      selfAssessment: 'partial',
      sourceType: 'user_report',
    })
    expect(await screen.findByTestId('review-self-assessment')).toHaveTextContent(
      '我的自评（用户自报）：部分记得',
    )
    expect(screen.getByTestId('review-feedback')).toHaveTextContent('AI 要点')
    expect(screen.getByTestId('review-feedback')).toHaveTextContent('模型反馈')
    adapter.release()
  })

  it('撤回本轮保留原记录，并说明不写正式证据也不排期', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()
    transport.send
      .mockResolvedValueOnce(
        respond(
          200,
          session({
            state: 'abandoned',
            revision: 4,
            endedAt: '2026-11-05T10:10:00+00:00',
            records: {
              prompts: [PROMPT],
              hints: [],
              responses: [ANSWER],
              teachingSegments: [],
            },
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.click(screen.getByRole('button', { name: '撤回本次复习（保留原记录）' }))

    await waitFor(() => expect(requests('POST', '/close')).toHaveLength(1))
    expect(requests('POST', '/close')[0].json).toEqual({
      expectedRevision: 3,
      state: 'abandoned',
    })
    expect(await screen.findByTestId('review-abandoned-notice')).toHaveTextContent(
      '不写入正式证据',
    )
    expect(screen.getByTestId('review-responses')).toHaveTextContent(ANSWER.body)
    expect(
      screen.queryByRole('button', { name: '撤回本次复习（保留原记录）' }),
    ).toBeNull()
    adapter.release()
  })

  it('结束这一轮走真实收尾，并把结束后的会话读回来', async () => {
    const adapter = await mountUnanswered()
    const user = userEvent.setup()

    transport.send
      .mockResolvedValueOnce(
        respond(
          200,
          unanswered({
            state: 'completed',
            revision: 4,
            endedAt: '2026-11-05T10:10:00+00:00',
          }),
        ),
      )
      .mockResolvedValueOnce(respond(200, suggestionBody()))

    await user.click(screen.getByRole('button', { name: '结束这一轮复习' }))

    await waitFor(() => expect(requests('POST', '/close')).toHaveLength(1))
    expect(requests('POST', '/close')[0].json).toEqual({
      expectedRevision: 3,
      state: 'completed',
    })
    await waitFor(() =>
      expect(screen.getByTestId('review-completion-notice')).toHaveTextContent(
        COMPLETION_CLAIM,
      ),
    )
    expect(screen.queryByRole('button', { name: '结束这一轮复习' })).toBeNull()
    adapter.release()
  })

  it('范围没有可回看的阅读位置时说明原因，不放一个空链接', async () => {
    // 笔记范围没有阅读位置：这是服务端真实能给的范围，不是编造的缺字段。
    const adapter = await mountUnanswered()

    expect(screen.getByTestId('source-bar').textContent).toContain(
      '没有可回看的阅读位置',
    )
    // 没有可回看的位置时不给出任何链接，只留原因。
    expect(within(screen.getByTestId('source-bar')).queryByRole('link')).toBeNull()
    adapter.release()
  })
})
