import { describe, expect, it } from 'vitest'

import type { TodayReviews } from '@/lib/clients/release'
import type { ReviewSession, TodayCheckItem } from '@/lib/clients/review'
import { buildTodayReviewQueue } from './today-queue'

const READY_DUE = { succeeded: true, fetchLimit: 5 }
const READY_CHECK = { succeeded: true, fetchLimit: 10 }
const READY_SESSION = { succeeded: true, fetchLimit: 20 }

function card(index: number): TodayReviews['items'][number] {
  return {
    cardId: `card-${index}`,
    targetKind: 'unit',
    learningUnitId: `unit-${index}`,
    objectiveVersionId: null,
    unitTitle: `到期卡 ${index}`,
    dueAt: '2026-12-18T00:00:00Z',
    coverage: null,
    materialState: 'current',
  }
}

function reviews(
  items: TodayReviews['items'],
  overrides: Partial<TodayReviews> = {},
): TodayReviews {
  return {
    items,
    remainingToday: items.length,
    deferredReason: null,
    recoverableItems: [],
    ...overrides,
  }
}

function session(index: number, overrides: Partial<ReviewSession> = {}): ReviewSession {
  return {
    id: `session-${index}`,
    scopeKind: 'concept',
    scope: { conceptId: `concept-${index}`, label: `会话 ${index}` },
    state: 'active',
    revision: 1,
    activityId: null,
    title: `会话 ${index}`,
    createdAt: '2026-12-18T00:00:00Z',
    updatedAt: '2026-12-18T00:00:00Z',
    startedAt: null,
    endedAt: null,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

function check(index: number, overrides: Partial<TodayCheckItem> = {}): TodayCheckItem {
  return {
    scheduleId: `schedule-${index}`,
    sessionId: `session-${index}`,
    dueAt: '2026-12-18T00:00:00Z',
    dueStatus: 'due',
    state: 'scheduled',
    revision: 1,
    scopeKind: 'concept',
    scope: { conceptId: `concept-${index}`, label: `排期 ${index}` },
    title: `排期 ${index}`,
    sessionState: 'active',
    sourceStatus: 'ready',
    threadId: null,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

describe('buildTodayReviewQueue', () => {
  it('aggregates 3 cards, due check S and open session S once, plus unfinished session T', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([card(1), card(2), card(3)]),
      checks: [check(1)],
      sessions: [session(1), session(2)],
    })

    expect(queue.dueCards).toHaveLength(3)
    expect(queue.dueChecks).toHaveLength(1)
    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual(['session-2'])
    expect(queue.totalCount).toBe(5)
    expect(queue.otherCount).toBe(2)
    expect(queue.cardRoundCount).toBe(3)
  })

  it('deduplicates by session id, not by title or label', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([]),
      checks: [check(1, { title: '同名复习', scope: { conceptId: 'c-1', label: '同名复习' } })],
      sessions: [
        session(1, { title: '同名复习', scope: { conceptId: 'c-1', label: '同名复习' } }),
        session(2, { title: '同名复习', scope: { conceptId: 'c-2', label: '同名复习' } }),
      ],
    })

    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual(['session-2'])
    expect(queue.totalCount).toBe(2)
    expect(queue.otherCount).toBe(2)
  })

  it('keeps future, undated and missing-source checks out of due todo rows', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([]),
      checks: [
        check(1),
        check(2, { dueStatus: 'future', dueAt: '2026-12-19T00:00:00Z' }),
        check(3, { dueStatus: 'unknown', dueAt: null }),
        check(4, { sourceStatus: 'missing', sessionId: null }),
      ],
      sessions: [],
    })

    expect(queue.dueChecks.map((item) => item.scheduleId)).toEqual(['schedule-1'])
    expect(queue.otherChecks.map((item) => item.scheduleId)).toEqual([
      'schedule-2',
      'schedule-3',
      'schedule-4',
    ])
    expect(queue.totalCount).toBe(1)
  })

  it('excludes completed and abandoned sessions', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([]),
      checks: [],
      sessions: [
        session(1, { state: 'completed' }),
        session(2, { state: 'abandoned' }),
        session(3, { state: 'prepared' }),
        session(4, { state: 'active' }),
      ],
    })

    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual([
      'session-3',
      'session-4',
    ])
    expect(queue.totalCount).toBe(2)
  })

  it('keeps preview rows separate from the full loaded todo count when sessions are truncated', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([card(1)]),
      checks: [],
      sessions: [1, 2, 3, 4, 5, 6, 7].map((index) => session(index)),
      previewLimit: 5,
    })

    expect(queue.unscheduledSessions).toHaveLength(5)
    expect(queue.previewCount).toBe(6)
    expect(queue.totalCount).toBe(8)
    expect(queue.otherCount).toBe(7)
    expect(queue.previewTruncated).toBe(true)
  })

  it('carries server remainingToday and daily-limit deferral instead of inventing a total', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([card(1), card(2)], {
        remainingToday: 2,
        deferredReason: 'daily_limit',
      }),
      checks: [check(1)],
      sessions: [session(1), session(2)],
    })

    expect(queue.remainingToday).toBe(2)
    expect(queue.deferredReason).toBe('daily_limit')
    expect(queue.cardRoundCount).toBe(2)
    expect(queue.totalCount).toBe(4)
    expect(queue.recoverableCards).toEqual([])
  })

  it('does not expose a complete total or preview truncation when a source is incomplete', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: { succeeded: false, fetchLimit: 10 },
      sessionSource: READY_SESSION,
      dueReviews: reviews([card(1)]),
      checks: [],
      sessions: [1, 2, 3, 4, 5, 6, 7].map((index) => session(index)),
      previewLimit: 5,
    })

    expect(queue.dueCards).toHaveLength(1)
    expect(queue.unscheduledSessions).toHaveLength(5)
    expect(queue.previewCount).toBe(6)
    expect(queue.totalCount).toBeNull()
    expect(queue.previewTruncated).toBe(false)
  })

  it('proves the session total only below the 20-row window (19 loaded)', () => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: [],
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: 19 }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })

    expect(queue.sessionsComplete).toBe(true)
    expect(queue.complete).toBe(true)
    expect(queue.unscheduledSessions).toHaveLength(5)
    expect(queue.previewCount).toBe(5)
    expect(queue.totalCount).toBe(19)
    expect(queue.otherCount).toBe(19)
    expect(queue.previewTruncated).toBe(true)
  })

  it.each([20, 21, 24])('keeps the session total unknown at or beyond the 20-row window (%i loaded)', (count) => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: [],
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: count }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })

    expect(queue.sessionsComplete).toBe(false)
    expect(queue.complete).toBe(false)
    expect(queue.unscheduledSessions).toHaveLength(5)
    expect(queue.previewCount).toBe(5)
    expect(queue.totalCount).toBeNull()
    expect(queue.otherCount).toBeNull()
    expect(queue.previewTruncated).toBe(false)
  })

  it.each([
    [9, 9, true],
    [10, null, false],
    [11, null, false],
  ])('proves the check total only below the 10-row window (%i loaded)', (count, expectedTotal, complete) => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: Array.from({ length: count }, (_, index) => check(index + 1)),
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: [],
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })

    expect(queue.checksComplete).toBe(complete)
    expect(queue.complete).toBe(complete)
    expect(queue.dueChecks).toHaveLength(count)
    expect(queue.previewCount).toBe(count)
    expect(queue.totalCount).toBe(expectedTotal)
    expect(queue.otherCount).toBe(expectedTotal)
    expect(queue.previewTruncated).toBe(false)
  })

  it('deduplicates a due schedule sessionId across the check and session windows', () => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: Array.from({ length: 9 }, (_, index) => check(index + 1)),
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: 19 }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })

    expect(queue.complete).toBe(true)
    expect(queue.dueChecks.map((item) => item.sessionId)).toEqual([
      'session-1', 'session-2', 'session-3', 'session-4', 'session-5',
      'session-6', 'session-7', 'session-8', 'session-9',
    ])
    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual([
      'session-10', 'session-11', 'session-12', 'session-13', 'session-14',
    ])
    expect(queue.previewCount).toBe(14)
    expect(queue.otherCount).toBe(19)
    expect(queue.totalCount).toBe(19)
    expect(queue.previewTruncated).toBe(true)
  })

  it('keeps loaded rows deduplicated but the total unknown when either window is full', () => {
    const checksFull = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: Array.from({ length: 10 }, (_, index) => check(index + 1)),
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: 19 }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })
    expect(checksFull.complete).toBe(false)
    expect(checksFull.totalCount).toBeNull()
    expect(checksFull.otherCount).toBeNull()
    expect(checksFull.dueChecks).toHaveLength(10)
    expect(checksFull.unscheduledSessions.map((item) => item.id)).toEqual([
      'session-11', 'session-12', 'session-13', 'session-14', 'session-15',
    ])
    expect(checksFull.previewCount).toBe(15)
    expect(checksFull.previewTruncated).toBe(false)

    const sessionsFull = buildTodayReviewQueue({
      dueReviews: reviews([]),
      dueSource: { succeeded: true, fetchLimit: 5 },
      checks: Array.from({ length: 9 }, (_, index) => check(index + 1)),
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: 20 }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })
    expect(sessionsFull.complete).toBe(false)
    expect(sessionsFull.totalCount).toBeNull()
    expect(sessionsFull.dueChecks).toHaveLength(9)
    expect(sessionsFull.unscheduledSessions.map((item) => item.id)).toEqual([
      'session-10', 'session-11', 'session-12', 'session-13', 'session-14',
    ])
  })

  it('keeps loaded rows visible but the total unknown when a source failed and another window is full', () => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([], { remainingToday: 1 }),
      dueSource: { succeeded: false, fetchLimit: 5 },
      checks: Array.from({ length: 9 }, (_, index) => check(index + 1)),
      checkSource: { succeeded: true, fetchLimit: 10 },
      sessions: Array.from({ length: 20 }, (_, index) => session(index + 1)),
      sessionSource: { succeeded: true, fetchLimit: 20 },
      previewLimit: 5,
    })

    expect(queue.complete).toBe(false)
    expect(queue.dueCardsComplete).toBe(false)
    expect(queue.checksComplete).toBe(true)
    expect(queue.sessionsComplete).toBe(false)
    expect(queue.totalCount).toBeNull()
    expect(queue.otherCount).toBeNull()
    expect(queue.dueChecks).toHaveLength(9)
    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual([
      'session-10', 'session-11', 'session-12', 'session-13', 'session-14',
    ])
    expect(queue.previewCount).toBe(14)
    expect(queue.previewTruncated).toBe(false)
  })

  it('counts recoverable cards separately from open todos', () => {
    const queue = buildTodayReviewQueue({
      dueSource: READY_DUE,
      checkSource: READY_CHECK,
      sessionSource: READY_SESSION,
      dueReviews: reviews([], {
        recoverableItems: [{
          cardId: 'old-card',
          targetKind: 'unit',
          learningUnitId: 'old-unit',
          objectiveVersionId: null,
          unitTitle: '旧版章节',
          dueAt: '2026-12-18T00:00:00Z',
          documentId: 'doc-1',
          contentRevisionId: 'rev-old',
          canRead: true,
          reason: 'MATERIAL_CONTENT_CHANGED',
          message: '仅可回看',
        }],
      }),
      checks: [],
      sessions: [],
    })

    expect(queue.recoverableCards).toHaveLength(1)
    expect(queue.totalCount).toBe(0)
    expect(queue.previewCount).toBe(0)
  })

  it('treats a non-array checks payload as a failed source while keeping loaded cards and sessions', () => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([card(1)]),
      dueSource: READY_DUE,
      checks: null as unknown as TodayCheckItem[],
      checkSource: READY_CHECK,
      sessions: [session(2), session(3)],
      sessionSource: READY_SESSION,
      previewLimit: 5,
    })

    expect(queue.checkSourceFailed).toBe(true)
    expect(queue.checksComplete).toBe(false)
    expect(queue.complete).toBe(false)
    expect(queue.dueCards).toHaveLength(1)
    expect(queue.dueChecks).toEqual([])
    expect(queue.otherChecks).toEqual([])
    expect(queue.unscheduledSessions.map((item) => item.id)).toEqual(['session-2', 'session-3'])
    expect(queue.totalCount).toBeNull()
    expect(queue.otherCount).toBeNull()
    expect(queue.previewTruncated).toBe(false)
  })

  it('treats a non-array sessions payload as a failed source while keeping due cards and checks', () => {
    const queue = buildTodayReviewQueue({
      dueReviews: reviews([card(1)]),
      dueSource: READY_DUE,
      checks: [check(1)],
      checkSource: READY_CHECK,
      sessions: undefined as unknown as ReviewSession[],
      sessionSource: READY_SESSION,
      previewLimit: 5,
    })

    expect(queue.sessionSourceFailed).toBe(true)
    expect(queue.sessionsComplete).toBe(false)
    expect(queue.complete).toBe(false)
    expect(queue.dueCards).toHaveLength(1)
    expect(queue.dueChecks.map((item) => item.scheduleId)).toEqual(['schedule-1'])
    expect(queue.unscheduledSessions).toEqual([])
    expect(queue.totalCount).toBeNull()
    expect(queue.otherCount).toBeNull()
    expect(queue.previewTruncated).toBe(false)
  })
})
