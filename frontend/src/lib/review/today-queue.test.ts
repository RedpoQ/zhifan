import { describe, expect, it } from 'vitest'

import type { TodayReviews } from '@/lib/clients/release'
import type { ReviewSession, TodayCheckItem } from '@/lib/clients/review'
import { buildTodayReviewQueue } from './today-queue'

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
      complete: true,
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
      complete: true,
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
      complete: true,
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
      complete: true,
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
      complete: true,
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
      complete: true,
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
      dueReviews: reviews([card(1)]),
      checks: [],
      sessions: [1, 2, 3, 4, 5, 6, 7].map((index) => session(index)),
      previewLimit: 5,
      complete: false,
    })

    expect(queue.dueCards).toHaveLength(1)
    expect(queue.unscheduledSessions).toHaveLength(5)
    expect(queue.previewCount).toBe(6)
    expect(queue.totalCount).toBeNull()
    expect(queue.previewTruncated).toBe(false)
  })

  it('counts recoverable cards separately from open todos', () => {
    const queue = buildTodayReviewQueue({
      complete: true,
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
})
