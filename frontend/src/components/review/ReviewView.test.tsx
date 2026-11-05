import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ReviewSession } from '@/lib/clients/review'

import { ReviewView } from './ReviewView'
import { reviewViewRegistryEntry } from './review-registry'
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
          selfAssessmentSource: 'user_report',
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
    adapter.setDraft('先写一半的回答')
    expect(adapter.isDirty()).toBe(true)

    const restored = new ReviewSessionAdapter({ paneId: 'pane-2', tabId: 'tab-2' })
    restored.restoreState(adapter.serializeState())
    expect(restored.getViewState().draft).toBe('先写一半的回答')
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

    expect(screen.getByTestId('review-completion-notice').textContent).toContain('不代表已经掌握')
    expect(screen.getByTestId('review-hints').textContent).toContain('先想适用条件。')
    expect(screen.getByTestId('review-responses').textContent).toContain('需要有序数组。')
    // The self-report and the model judgement stay two separate statements.
    expect(screen.getByTestId('review-self-assessment').textContent).toContain('自报')
    expect(screen.getByTestId('review-feedback').textContent).toContain('模型反馈')
    expect(screen.getByTestId('review-feedback').textContent).toContain('还要说明随机访问。')
    expect(screen.getByTestId('review-teaching-segments').textContent).toContain(
      'draft:review-session-1',
    )
    expect(screen.queryByText(/已掌握/)).toBeNull()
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

    expect(screen.getByTestId('review-suggestion-due').textContent).toContain('未设定明确时间')
    expect(screen.getByTestId('review-next-suggestion').textContent).toContain(
      '本次使用过提示',
    )
    expect(screen.getByTestId('review-suggestion-evidence').textContent).toContain('提示 1')
    expect(screen.queryByText(/掌握率 [0-9]/)).toBeNull()
    adapter.release()
  })

  it('shows a scoped error instead of an empty review', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, { detail: { code: 'RESOURCE_NOT_FOUND', message: '复习会话不存在。' } }),
    )
    const adapter = new ReviewSessionAdapter({ paneId: 'pane-1', tabId: 'tab-1' })
    await adapter.load({ kind: 'review', id: 'review-session-absent' })

    render(<ReviewView adapter={adapter} />)

    expect(screen.getByTestId('review-view-error').textContent).toContain('复习会话不存在。')
    adapter.release()
  })

  it('registers a review adapter factory for the workspace host', () => {
    expect(reviewViewRegistryEntry.rendererKey).toBe('review')
    const adapter = reviewViewRegistryEntry.createAdapter?.({ paneId: 'p', tabId: 't' })
    expect(adapter?.rendererKey).toBe('review')
    adapter?.release()
  })
})
