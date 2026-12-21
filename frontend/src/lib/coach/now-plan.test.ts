import { describe, expect, it } from 'vitest'

import {
  NOW_PLAN_BUDGET_MINUTES,
  NOW_PLAN_MAX_ACTIONS,
  buildNowPlan,
  type NowPlanFacts,
} from '@/lib/coach/now-plan'

function facts(overrides: Partial<NowPlanFacts> = {}): NowPlanFacts {
  return { dueReviews: [], todayChecks: [], threads: [], ...overrides }
}

describe('buildNowPlan', () => {
  it('没有真实事项时只给一个开始入口，不虚构清单', () => {
    const plan = buildNowPlan(facts())

    expect(plan.actions).toHaveLength(1)
    expect(plan.actions[0].kind).toBe('onboarding')
    expect(plan.actions[0].to).toBe('/threads')
    expect(plan.totalMinutes).toBe(plan.actions[0].minutes)
  })

  it('到期复查排在最前面，指向那张卡的作答深链', () => {
    const plan = buildNowPlan(
      facts({
        dueReviews: [
          { cardId: 'card-1', unitTitle: '图 3', dueAt: '2026-12-11T00:00:00+00:00' },
        ],
      }),
    )

    expect(plan.actions[0].kind).toBe('due-review')
    expect(plan.actions[0].title).toContain('图 3')
    expect(plan.actions[0].to).toBe('/review/due/card-1')
  })

  it('有事实时按优先级排满，总时长不超过 30 分钟', () => {
    const plan = buildNowPlan(
      facts({
        dueReviews: [
          { cardId: 'card-1', unitTitle: '图 3', dueAt: null },
          { cardId: 'card-2', unitTitle: '图 4', dueAt: null },
        ],
        todayChecks: [{ scheduleId: 'sch-1', title: '昨天的复盘', threadId: 'thread-1' }],
        threads: [
          {
            id: 'thread-1',
            title: '讲清因果链',
            problemStatement: '讲清图 3 的因果链',
            nextAction: '对照原文复述一遍',
          },
        ],
      }),
    )

    expect(plan.actions).toHaveLength(4)
    expect(plan.actions.length).toBeLessThanOrEqual(NOW_PLAN_MAX_ACTIONS)
    expect(plan.totalMinutes).toBeLessThanOrEqual(NOW_PLAN_BUDGET_MINUTES)
    // 真实事项优先：四个动作合计 28 分钟（6+6+10+6），预算 30 分钟还剩 2 分钟，
    // 不够收尾的 5 分钟（28+5=33 > 30），所以收尾动作不排进来。
    expect(plan.totalMinutes).toBe(28)
    expect(plan.actions.map((action) => action.kind)).toEqual([
      'due-review',
      'due-review',
      'continue-thread',
      'today-check',
    ])
  })

  it('线程没有标题时退回问题陈述首行，两者都为空才用固定文案', () => {
    const fromStatement = buildNowPlan(
      facts({
        threads: [
          {
            id: 'thread-1',
            title: '   ',
            problemStatement: '讲清图 3 的因果链\n第二行不算标题',
            nextAction: '对照原文复述一遍',
          },
        ],
      }),
    )
    expect(fromStatement.actions[0].title).toBe('继续「讲清图 3 的因果链」')

    // 标题与问题陈述都是空白：标题不能变成「继续「」」。
    const blank = buildNowPlan(
      facts({
        threads: [
          {
            id: 'thread-2',
            title: null,
            problemStatement: '   \n  ',
            nextAction: '对照原文复述一遍',
          },
        ],
      }),
    )
    expect(blank.actions[0].kind).toBe('continue-thread')
    expect(blank.actions[0].title).toBe('继续「学习线程」')
  })

  it('线程没写下一步时仍排成「继续」动作并直达该线程', () => {
    const plan = buildNowPlan(
      facts({
        threads: [
          {
            id: 'thread-1',
            title: '刚开的线程',
            problemStatement: '还没想清楚要做什么',
            nextAction: null,
          },
        ],
      }),
    )

    expect(plan.actions[0].kind).toBe('continue-thread')
    expect(plan.actions[0].to).toBe('/threads/thread-1')
    expect(plan.actions[0].detail).toBe('从上次停留位置继续下一步。')
    expect(plan.actions).toHaveLength(2)
  })

  it('到期卡再多也不超过 2 个动作，计划仍是一次坐下的量', () => {
    const dueReviews = Array.from({ length: 6 }, (_, index) => ({
      cardId: `card-${index}`,
      unitTitle: `单元 ${index}`,
      dueAt: null,
    }))

    const plan = buildNowPlan(facts({ dueReviews }))

    expect(plan.actions.filter((action) => action.kind === 'due-review')).toHaveLength(2)
    expect(plan.totalMinutes).toBeLessThanOrEqual(NOW_PLAN_BUDGET_MINUTES)
  })

  it('收尾动作与真实事项走同一套上限与预算', () => {
    const plan = buildNowPlan(
      facts({
        dueReviews: [{ cardId: 'card-1', unitTitle: '图 3', dueAt: null }],
        todayChecks: [{ scheduleId: 'sch-1', title: '昨天的复盘', threadId: null }],
      }),
    )

    expect(plan.actions.map((action) => action.kind)).toEqual([
      'due-review',
      'today-check',
      'wrap-up',
    ])
    expect(plan.actions.length).toBeLessThanOrEqual(NOW_PLAN_MAX_ACTIONS)
    expect(plan.totalMinutes).toBeLessThanOrEqual(NOW_PLAN_BUDGET_MINUTES)
  })

  it('预算还有余量时补一个收尾动作', () => {
    const plan = buildNowPlan(
      facts({
        todayChecks: [{ scheduleId: 'sch-1', title: null, threadId: null }],
      }),
    )

    expect(plan.actions.map((action) => action.kind)).toEqual(['today-check', 'wrap-up'])

    for (const action of plan.actions) {
      expect(action.to.startsWith('/')).toBe(true)
      expect(action.minutes).toBeGreaterThan(0)
      expect(action.title.trim()).not.toBe('')
    }
    expect(plan.totalMinutes).toBe(
      plan.actions.reduce((sum, action) => sum + action.minutes, 0),
    )
  })
})
