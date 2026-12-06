import { describe, expect, it } from 'vitest'

import { decodePracticeFeedback } from './feedback'

/**
 * 反馈是不可信输入：测试的重点不是字段全对时能读出什么，而是**缺字段、类型错、
 * 未知枚举**时会不会变成谎话或整页崩溃。
 */

const FULL = {
  judgement: {
    result: 'wrong',
    source: 'app_judged',
    attemptId: 'attempt-1',
    weaknessItemId: 'weakness-1',
    missingPoints: ['缺少边界条件'],
    errorReason: '未覆盖要点',
    replayed: false,
    reason: null,
  },
  blindSpot: {
    kind: 'wrong_answer',
    recorded: true,
    weaknessItemId: 'weakness-1',
    missingPoint: '缺少边界条件',
    errorReason: '未覆盖要点',
  },
  review: {
    sessionId: 'review-session-1',
    scheduleId: 'schedule-1',
    dueAt: null,
    state: 'scheduled',
    reasons: ['no_explicit_due_date'],
    scopeKind: 'concept',
  },
  notes: [],
}

describe('decodePracticeFeedback', () => {
  it('完整反馈原样解码', () => {
    const feedback = decodePracticeFeedback(FULL)

    expect(feedback?.judgement.result).toBe('wrong')
    expect(feedback?.judgement.source).toBe('app_judged')
    expect(feedback?.blindSpot?.kind).toBe('wrong_answer')
    expect(feedback?.blindSpot?.recorded).toBe(true)
    expect(feedback?.review?.sessionId).toBe('review-session-1')
    expect(feedback?.review?.dueAt).toBeNull()
  })

  it('reviewPolicy 只认后端说的 not_counted，其余一律按计入复习处理', () => {
    // 缺字段是旧后端的回执：它从未声明这道题不计入，不能替它声明。
    expect(decodePracticeFeedback(FULL)?.reviewPolicy).toBe('scheduled')
    expect(
      decodePracticeFeedback({ ...FULL, reviewPolicy: 'not_counted' })?.reviewPolicy,
    ).toBe('not_counted')
    expect(
      decodePracticeFeedback({ ...FULL, reviewPolicy: 'whatever' })?.reviewPolicy,
    ).toBe('scheduled')
  })

  it('没有判定就没有反馈：不拿「已记录」冒充判定结果', () => {
    expect(decodePracticeFeedback(null)).toBeNull()
    expect(decodePracticeFeedback('nope')).toBeNull()
    expect(decodePracticeFeedback({})).toBeNull()
    expect(decodePracticeFeedback({ judgement: 'wrong' })).toBeNull()
  })

  it('未知枚举降级为 unknown / 丢弃，不猜', () => {
    const feedback = decodePracticeFeedback({
      judgement: { result: '不可能的值', source: 'whatever' },
      blindSpot: { kind: 'not_a_kind', recorded: true },
      review: { sessionId: 'review-session-1' },
      notes: 'not-a-list',
    })

    expect(feedback?.judgement.result).toBe('unknown')
    expect(feedback?.judgement.source).toBe('not_judged')
    expect(feedback?.blindSpot).toBeNull()
    expect(feedback?.notes).toEqual([])
  })

  it('没有 sessionId 就没有复习入口，不给死链接', () => {
    const feedback = decodePracticeFeedback({
      judgement: { result: 'unknown', source: 'not_judged' },
      review: { scheduleId: 'schedule-1', shapeBroken: true },
    })

    expect(feedback?.review).toBeNull()
  })

  it('recorded 只认显式 true，缺字段不会被读成已记录', () => {
    const feedback = decodePracticeFeedback({
      judgement: { result: 'unknown', source: 'not_judged' },
      blindSpot: { kind: 'diagnosis_pending' },
    })

    expect(feedback?.blindSpot?.recorded).toBe(false)
  })

  it('保留有效的 observationId 并忽略空白值（#351）', () => {
    const withObs = decodePracticeFeedback({
      observationId: ' obs_123 ',
      judgement: { result: 'unknown', source: 'not_judged' },
    })
    const blankObs = decodePracticeFeedback({
      observationId: '   ',
      judgement: { result: 'unknown', source: 'not_judged' },
    })

    expect(withObs?.observationId).toBe('obs_123')
    expect(blankObs?.observationId).toBeNull()
  })
})
