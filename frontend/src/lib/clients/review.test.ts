import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ReviewApiError,
  getReviewSession,
  recordReviewResponse,
} from './review'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown): { status: number; contentType: string; text: string } {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

beforeEach(() => {
  transport.send.mockReset()
})

afterEach(() => {
  vi.clearAllMocks()
})

describe('review client', () => {
  it('keeps prompts, hints and responses on separate requests', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        status: 'applied',
        response: {
          id: 'response-1',
          sessionId: 'review-session-1',
          promptId: 'prompt-1',
          body: '我的回答',
          selfAssessment: 'partial',
          sourceType: 'user_report',
          hintUsed: true,
          occurredAt: '2026-11-05T10:03:00+00:00',
          observationId: null,
          createdAt: '2026-11-05T10:03:00+00:00',
          verification: null,
          capabilityConclusion: null,
        },
      }),
    )

    const result = await recordReviewResponse('review-session-1', {
      body: '我的回答',
      promptId: 'prompt-1',
      selfAssessment: 'partial',
      hintUsed: true,
    })

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/review-sessions/review-session-1/responses',
      json: { body: '我的回答', promptId: 'prompt-1', selfAssessment: 'partial', hintUsed: true },
    })
    expect(result.response.verification).toBeNull()
  })

  it('maps a frozen error code onto ReviewApiError', async () => {
    transport.send.mockResolvedValueOnce(
      respond(409, {
        detail: { code: 'REVISION_CONFLICT', message: '复习会话状态已变化，请重新读取。' },
      }),
    )

    await expect(getReviewSession('review-session-1')).rejects.toMatchObject({
      code: 'REVISION_CONFLICT',
      status: 409,
      message: '复习会话状态已变化，请重新读取。',
    })
  })

  it('surfaces an unknown code without pretending it is a known one', async () => {
    transport.send.mockResolvedValue(
      respond(422, { detail: { code: 'SOMETHING_NEW', message: '新的失败原因' } }),
    )

    const error = await getReviewSession('review-session-1').catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(ReviewApiError)
    expect(error).toMatchObject({ code: null, status: 422, message: '新的失败原因' })
  })
})

it('sends explicit hintUsed false when the caller does not provide a hint flag', async () => {
  transport.send.mockResolvedValueOnce(
    respond(200, {
      status: 'applied',
      response: {
        id: 'response-1', sessionId: 'review-session-1', promptId: 'prompt-1',
        body: '我的回答', selfAssessment: null, selfAssessmentSource: null,
        sourceType: 'user_report', hintUsed: false, occurredAt: '2026-11-05T10:03:00+00:00',
        observationId: null, createdAt: '2026-11-05T10:03:00+00:00', feedbacks: [],
        verification: null, capabilityConclusion: null,
      },
    }),
  )
  await recordReviewResponse('review-session-1', { body: '我的回答', promptId: 'prompt-1' })
  expect(transport.send).toHaveBeenCalledWith({
    method: 'POST',
    path: '/api/review-sessions/review-session-1/responses',
    json: { body: '我的回答', promptId: 'prompt-1', hintUsed: false },
  })
})
