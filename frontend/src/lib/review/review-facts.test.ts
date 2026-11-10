import { describe, expect, it } from 'vitest'

import { ReviewApiError, type ReviewPrompt, type ReviewSchedule, type ReviewSession } from '@/lib/clients/review'

import {
  addDaysLocalDate,
  dueDateLabel,
  feedbackDedupeKey,
  hintBodyFor,
  hintDedupeKey,
  hintLevelLabel,
  latestScheduleFor,
  promptDedupeKey,
  responseDedupeKey,
  reviewWriteFailure,
  scheduleDedupeKey,
  scopeLabel,
  sessionCreateIdempotencyKey,
  sourceRef,
  stableKey,
  unitReviewPromptBody,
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

describe('creating a unit review', () => {
  it('keys creation by document, unit and local day so a double click is the same session', () => {
    const key = sessionCreateIdempotencyKey({
      documentId: 'doc_1',
      unitId: 'unit_1',
      localDate: '2026-11-10',
    })
    expect(key).toBe(
      sessionCreateIdempotencyKey({
        documentId: 'doc_1',
        unitId: 'unit_1',
        localDate: '2026-11-10',
      }),
    )
    expect(key).toMatch(/^review-page-session:/)
    expect(key).not.toBe(
      sessionCreateIdempotencyKey({
        documentId: 'doc_1',
        unitId: 'unit_2',
        localDate: '2026-11-10',
      }),
    )
    expect(key).not.toBe(
      sessionCreateIdempotencyKey({
        documentId: 'doc_1',
        unitId: 'unit_1',
        localDate: '2026-11-11',
      }),
    )
  })

  it('asks the learner to recall the unit without leaking its key points', () => {
    const body = unitReviewPromptBody('第一章 内存模型')
    expect(body).toContain('第一章 内存模型')
    expect(body).toContain('回忆')
    // 题面只引用范围标题：不夹带原文或答案。
    expect(body).not.toContain('要点一')

    const promptKey = promptDedupeKey('s1', body)
    expect(promptKey).toBe(promptDedupeKey('s1', body))
    expect(promptKey).toMatch(/^review-page-prompt:/)
    expect(promptKey).not.toBe(promptDedupeKey('s2', body))
  })
})

describe('write failure copy', () => {
  it('explains a refused transition instead of echoing a bare 409', () => {
    const refused = new ReviewApiError('不能从 prepared 变为 completed。', 'INVALID_SESSION_TRANSITION', 409)
    expect(reviewWriteFailure(refused)).toContain('开始这回复习')

    const stale = new ReviewApiError('复习会话状态已变化，请重新读取。', 'REVISION_CONFLICT', 409)
    expect(reviewWriteFailure(stale)).toContain('版本已过期')

    const offline = new Error('网络不可用')
    expect(reviewWriteFailure(offline)).toBe('网络不可用')
    expect(reviewWriteFailure(null)).toContain('请求失败')
  })
})
