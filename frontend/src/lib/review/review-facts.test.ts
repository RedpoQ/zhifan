import { describe, expect, it } from 'vitest'

import type { ReviewPrompt, ReviewSchedule, ReviewSession } from '@/lib/clients/review'

import {
  addDaysLocalDate,
  dueDateLabel,
  feedbackDedupeKey,
  hintBodyFor,
  hintDedupeKey,
  hintLevelLabel,
  latestScheduleFor,
  responseDedupeKey,
  scheduleDedupeKey,
  scopeLabel,
  sourceRef,
  stableKey,
} from './review-facts'

const SESSION_BASE: ReviewSession = {
  id: 's1',
  scopeKind: 'resource_section',
  scope: { documentId: 'doc_1', unitId: 'unit_9', title: '第一章 内存模型' },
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
}

function makeSession(overrides: Partial<ReviewSession> = {}): ReviewSession {
  return { ...SESSION_BASE, ...overrides }
}

const PROMPT: ReviewPrompt = {
  id: 'p1',
  sessionId: 's1',
  sequence: 1,
  interaction: 'recall',
  body: '探究默认参数在 def 阶段只求值一次的机制',
  origin: 'model',
  originRef: null,
  createdAt: '2026-11-06T00:00:00Z',
}

function makeSchedule(overrides: Partial<ReviewSchedule> = {}): ReviewSchedule {
  return {
    id: 'sch1',
    sessionId: 's1',
    scopeKind: 'resource_section',
    scope: SESSION_BASE.scope,
    dueAt: '2026-11-10',
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision: 1,
    createdAt: '2026-11-07T00:00:00Z',
    updatedAt: '2026-11-07T00:00:00Z',
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

describe('scope and source copy', () => {
  it('uses the recorded label/title and never turns an id into a title', () => {
    expect(scopeLabel(makeSession())).toBe('第一章 内存模型')
    expect(scopeLabel(makeSession({ title: '本次复习' }))).toBe('本次复习')
    expect(
      scopeLabel(
        makeSession({ scopeKind: 'concept', scope: { conceptId: 'c_42' } }),
      ),
    ).toBe('概念 c_42')
    expect(
      scopeLabel(makeSession({ scopeKind: 'concept', scope: { conceptId: 'c_42', label: '默认参数' } })),
    ).toBe('默认参数')
  })

  it('only offers a reading link for a resource section', () => {
    expect(sourceRef(makeSession())).toEqual({
      text: '第一章 内存模型',
      href: '/read/doc_1/unit_9',
    })
    expect(sourceRef(makeSession({ scopeKind: 'note', scope: { noteId: 'n1', title: '笔记' } }))).toEqual({
      text: '笔记',
      href: null,
    })
  })
})

describe('hint bodies', () => {
  it('escalates the allowed help without leaking the answer', () => {
    const session = makeSession()
    const first = hintBodyFor(1, session, PROMPT)
    const second = hintBodyFor(2, session, PROMPT)
    const third = hintBodyFor(3, session, PROMPT)

    expect(first).toContain('先自己回忆')
    expect(first).not.toContain('def 阶段只求值一次')
    expect(second).toContain('定位提示')
    expect(second).toContain('第一章 内存模型')
    expect(third).toContain('用过提示')
    // 三层都不包含答案本身。
    for (const body of [first, second, third]) {
      expect(body).not.toContain('__defaults__')
      expect(body).not.toContain('答案')
    }
    expect(hintLevelLabel(1)).toBe('概念启发')
    expect(hintLevelLabel(null)).toBe('未标层级')
  })

  it('says there is no reading position when the scope has none', () => {
    const third = hintBodyFor(
      3,
      makeSession({ scopeKind: 'note', scope: { noteId: 'n1', title: '笔记' } }),
      PROMPT,
    )
    expect(third).toContain('没有可回看的阅读位置')
  })
})

describe('due dates', () => {
  it('labels the calendar-day distance and keeps unknown dates unknown', () => {
    expect(dueDateLabel('2026-11-07', '2026-11-07')).toEqual({ date: '2026-11-07', relative: '今天' })
    expect(dueDateLabel('2026-11-08T09:00:00Z', '2026-11-07')).toEqual({
      date: '2026-11-08',
      relative: '明天',
    })
    expect(dueDateLabel('2026-11-10', '2026-11-07')).toEqual({ date: '2026-11-10', relative: '3 天后' })
    expect(dueDateLabel('2026-11-01', '2026-11-07')).toEqual({
      date: '2026-11-01',
      relative: '已逾期 6 天',
    })
    expect(dueDateLabel(null, '2026-11-07')).toBeNull()
    expect(dueDateLabel('not-a-date', '2026-11-07')).toBeNull()
    expect(dueDateLabel('2026-02-31', '2026-11-07')).toBeNull()
  })

  it('adds calendar days across month boundaries', () => {
    expect(addDaysLocalDate('2026-11-07', 1)).toBe('2026-11-08')
    expect(addDaysLocalDate('2026-11-28', 3)).toBe('2026-12-01')
    expect(addDaysLocalDate('2026-12-31', 7)).toBe('2027-01-07')
  })

  it('picks the recorded schedule for the session, or none', () => {
    const schedules = [makeSchedule({ id: 'other', sessionId: 's2' }), makeSchedule()]
    expect(latestScheduleFor(schedules, 's1')?.id).toBe('sch1')
    expect(latestScheduleFor(schedules, 's3')).toBeNull()
  })
})

describe('idempotency keys', () => {
  it('is stable for identical input and separates field boundaries', () => {
    expect(stableKey(['a', 'bc'])).toBe(stableKey(['a', 'bc']))
    expect(stableKey(['a', 'bc'])).not.toBe(stableKey(['ab', 'c']))
    expect(stableKey(['a'])).not.toBe(stableKey(['a ']))
  })

  it('derives the same key for the same answer and a different one for edited content', () => {
    const base = { sessionId: 's1', promptId: 'p1', body: '填空1：None', selfAssessment: 'partial' }
    const key = responseDedupeKey(base)
    expect(key).toBe(responseDedupeKey({ ...base }))
    expect(key).toMatch(/^review-page-response:/)
    expect(key).not.toBe(responseDedupeKey({ ...base, body: '填空1：[]' }))
    expect(key).not.toBe(responseDedupeKey({ ...base, selfAssessment: null }))
  })

  it('keys hints, feedback and schedules by their own facts', () => {
    const levelOne = hintDedupeKey('s1', 'p1', 1)
    expect(levelOne).toBe(hintDedupeKey('s1', 'p1', 1))
    expect(levelOne).not.toBe(hintDedupeKey('s1', 'p1', 2))
    expect(levelOne).toMatch(/^review-page-hint:/)

    const feedback = feedbackDedupeKey({
      responseId: 'r1',
      sourceType: 'user_report',
      verdict: 'partial',
      body: '第二空错',
    })
    expect(feedback).toBe(
      feedbackDedupeKey({
        responseId: 'r1',
        sourceType: 'user_report',
        verdict: 'partial',
        body: '第二空错',
      }),
    )
    expect(feedback).not.toBe(
      feedbackDedupeKey({
        responseId: 'r1',
        sourceType: 'user_report',
        verdict: 'wrong',
        body: '第二空错',
      }),
    )

    expect(scheduleDedupeKey('s1', '2026-11-10')).toBe(scheduleDedupeKey('s1', '2026-11-10'))
    expect(scheduleDedupeKey('s1', '2026-11-10')).not.toBe(scheduleDedupeKey('s1', '2026-11-13'))
  })
})
