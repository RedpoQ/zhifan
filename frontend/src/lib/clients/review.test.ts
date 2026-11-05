import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ReviewApiError,
  getReviewSession,
  listLegacyReviewTasks,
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

  it('passes the legacy projection through without inventing state', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        items: [
          {
            source: 'legacy_recall',
            reviewTaskId: 'recall-review-1',
            identity: {
              reviewTaskId: 'recall-review-1',
              shape: 'legacy_recall',
              documentId: 'doc-1',
              learningUnitId: 'lu-1',
              questionId: 'question-2',
            },
            legacyStatus: 'awaiting_validation',
            verification: {
              roundStatus: 'awaiting_this_round_check',
              legacyStatus: 'awaiting_validation',
              result: 'unknown',
              validationCount: 1,
              verificationAttempts: 1,
              validatedAt: '2026-11-05T10:03:00+00:00',
              scope: 'this_round',
              mastery: null,
            },
            mastery: null,
          },
        ],
        counts: { legacy_weakness: 0, legacy_recall: 1 },
        readOnly: true,
        copiedState: false,
        legacyStatuses: ['awaiting_validation', 'in_progress', 'pending', 'validated'],
        mastery: null,
      }),
    )

    const listed = await listLegacyReviewTasks()

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/review/legacy-tasks',
    })
    expect(listed.readOnly).toBe(true)
    expect(listed.copiedState).toBe(false)
    expect(listed.items[0].reviewTaskId).toBe('recall-review-1')
    expect(listed.items[0].mastery).toBeNull()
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
