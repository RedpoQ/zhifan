import { beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

import { requestCoachReview } from './agent'
import {
  acceptCoachRecommendation,
  startCoachExplain,
  StudyThreadApiError,
} from './study-threads'

beforeEach(() => {
  sendMock.mockReset()
})

describe('Issue #351 client contracts', () => {
  it('requestCoachReview sends saved-attempt ref and parses response', async () => {
    sendMock.mockResolvedValueOnce({
      status: 202,
      contentType: 'application/json',
      text: JSON.stringify({
        runId: 'run_coach_1',
        conversationId: 'conv_1',
        reviewBasis: 'pending_judgement',
      }),
    })

    const result = await requestCoachReview({
      threadId: 'thread_1',
      threadRevision: 4,
      submissionRef: {
        kind: 'openui_observation',
        observationId: 'obs_1',
        artifactId: 'art_1',
      },
    })

    expect(result).toEqual({
      runId: 'run_coach_1',
      conversationId: 'conv_1',
      reviewBasis: 'pending_judgement',
    })
    expect(sendMock).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/agent/coach-reviews',
      json: {
        threadId: 'thread_1',
        threadRevision: 4,
        submissionRef: {
          kind: 'openui_observation',
          observationId: 'obs_1',
          artifactId: 'art_1',
        },
      },
    })
  })

  it('acceptCoachRecommendation posts expectedThreadRevision and preserves detail.reason errors', async () => {
    sendMock.mockResolvedValueOnce({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify({
        status: 'applied',
        threadId: 'thread_1',
        threadRevision: 5,
        target: { kind: 'challenge', challengeId: 'ch_2', promptId: 'prompt_2' },
      }),
    })

    const accepted = await acceptCoachRecommendation('thread_1', 'rec_1', {
      expectedThreadRevision: 4,
    })

    expect(accepted).toEqual({
      status: 'applied',
      threadId: 'thread_1',
      threadRevision: 5,
      target: { kind: 'challenge', challengeId: 'ch_2', promptId: 'prompt_2' },
    })
    expect(sendMock).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/study-threads/thread_1/coach-recommendations/rec_1/accept',
      json: { expectedThreadRevision: 4 },
    })

    sendMock.mockResolvedValueOnce({
      status: 409,
      contentType: 'application/json',
      text: JSON.stringify({
        detail: {
          code: 'REVISION_CONFLICT',
          reason: 'active_challenge_conflict',
          message: '当前已有未完成的正式练习。',
        },
      }),
    })

    let caught: unknown = null
    try {
      await acceptCoachRecommendation('thread_1', 'rec_1', { expectedThreadRevision: 4 })
    } catch (error) {
      caught = error
    }

    expect(caught).toBeInstanceOf(StudyThreadApiError)
    const apiError = caught as StudyThreadApiError
    expect(apiError.code).toBe('REVISION_CONFLICT')
    expect(apiError.status).toBe(409)
    expect(apiError.reason).toBe('active_challenge_conflict')
  })

  it('startCoachExplain posts with no body and preserves detail.reason errors', async () => {
    sendMock.mockResolvedValueOnce({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify({
        status: 'applied',
        threadId: 'thread_1',
        recommendationId: 'rec_1',
        conversationId: 'conv_1',
        runId: 'run_explain_1',
      }),
    })

    const started = await startCoachExplain('thread_1', 'rec_1')

    expect(started).toEqual({
      status: 'applied',
      threadId: 'thread_1',
      recommendationId: 'rec_1',
      conversationId: 'conv_1',
      runId: 'run_explain_1',
    })
    expect(sendMock).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/study-threads/thread_1/coach-recommendations/rec_1/explain-run',
    })

    sendMock.mockResolvedValueOnce({
      status: 503,
      contentType: 'application/json',
      text: JSON.stringify({
        detail: {
          code: 'MODEL_NOT_CONFIGURED',
          reason: 'no_active_provider',
          message: 'Agent runtime is not available.',
        },
      }),
    })

    let caught: unknown = null
    try {
      await startCoachExplain('thread_1', 'rec_1')
    } catch (error) {
      caught = error
    }

    expect(caught).toBeInstanceOf(StudyThreadApiError)
    const apiError = caught as StudyThreadApiError
    expect(apiError.code).toBe('MODEL_NOT_CONFIGURED')
    expect(apiError.status).toBe(503)
    expect(apiError.reason).toBe('no_active_provider')
  })
})
