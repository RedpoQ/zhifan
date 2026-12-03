import { beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

import { requestCoachReview } from './agent'
import {
  acceptCoachRecommendation,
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
})
