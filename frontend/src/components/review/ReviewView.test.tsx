import { StrictMode } from 'react'
import { render, screen } from '@testing-library/react'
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

afterEach(() => {
  vi.clearAllMocks()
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
      '其它来源自评（model_inference）',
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
