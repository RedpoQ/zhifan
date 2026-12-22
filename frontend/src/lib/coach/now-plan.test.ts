import { describe, expect, it } from 'vitest'

import {
  NOW_PLAN_BUDGET_MINUTES,
  NOW_PLAN_MAX_ACTIONS,
  buildNowPlan,
  type NowPlanFacts,
  type NowPlanSelection,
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

/**
 * 选择投影的夹具：与 `backend/tests/test_study_selection.py` 的「停了两周后的积压
 * 恢复」同形——已释放的卡判 `retention`，未释放的判 `training`，后端把 `choice`
 * 对应的类型排在最前，所以 `items`/`cardIds` 是 `retention → training`。
 */
const BACKLOG_SELECTION: NowPlanSelection = {
  status: 'known',
  mode: 'backlog_recovery',
  choice: 'retention',
  reasonCodes: ['interruption_backlog_recovery', 'retention_preferred'],
  cardIds: ['card-retention', 'card-training'],
}

const TWO_DUE_CARDS: NowPlanFacts['dueReviews'] = [
  { cardId: 'card-training', unitTitle: '未释放单元', dueAt: '2026-02-01T09:00:00+00:00' },
  { cardId: 'card-retention', unitTitle: '已释放单元', dueAt: '2026-02-01T09:00:00+00:00' },
]

describe('buildNowPlan 的学习选择输入', () => {
  it('照抄后端排好的卡片顺序：首选动作就是 choice 对应的那张卡', () => {
    const plan = buildNowPlan(facts({ dueReviews: TWO_DUE_CARDS, selection: BACKLOG_SELECTION }))

    // 同一组夹具下，后端的 `choice` 与它的 `items[0]` 都是 retention；前端首项必须一致。
    expect(plan.actions[0].id).toBe('due:card-retention')
    expect(plan.actions[1].id).toBe('due:card-training')
    expect(plan.selectionBasis).toBe('停了两周以上，先恢复；先做保持')
  })

  it('没有选择投影时保持各来源自己的顺序，也不声称优先', () => {
    const withoutSelection = buildNowPlan(facts({ dueReviews: TWO_DUE_CARDS }))
    const unknownSelection = buildNowPlan(
      facts({
        dueReviews: TWO_DUE_CARDS,
        selection: {
          status: 'unknown',
          mode: 'unknown',
          choice: null,
          reasonCodes: ['insufficient_basis'],
          cardIds: [],
        },
      }),
    )

    expect(withoutSelection.actions[0].id).toBe('due:card-training')
    expect(withoutSelection.selectionBasis).toBeNull()
    // `unknown` 不重排、不硬凑依据：两种输入给出同一个计划。
    expect(unknownSelection).toEqual(withoutSelection)
  })

  it('未知原因码不当作文案，也不影响顺序', () => {
    const plan = buildNowPlan(
      facts({
        dueReviews: TWO_DUE_CARDS,
        selection: { ...BACKLOG_SELECTION, reasonCodes: ['mystery_code', 'goal_context_ambiguous'] },
      }),
    )

    expect(plan.selectionBasis).toBe('停了两周以上，先恢复；先做保持；有多个考试目标，没有替你选')
    expect(plan.selectionBasis).not.toContain('mystery_code')
  })

  it('首项不是到期卡时，选择依据不贴到别的动作上', () => {
    const plan = buildNowPlan(
      facts({
        threads: [
          { id: 'thread-1', title: '讲清因果链', problemStatement: '讲清因果链', nextAction: '复述一遍' },
        ],
        selection: { ...BACKLOG_SELECTION, cardIds: [] },
      }),
    )

    expect(plan.actions[0].kind).toBe('continue-thread')
    expect(plan.selectionBasis).toBeNull()
  })

  it('投影里没有的卡保留原有相对顺序排在后面，不丢事实', () => {
    const plan = buildNowPlan(
      facts({
        dueReviews: [
          { cardId: 'card-extra', unitTitle: '队列外的一张', dueAt: null },
          ...TWO_DUE_CARDS,
        ],
        selection: { ...BACKLOG_SELECTION, cardIds: ['card-retention'] },
      }),
    )

    expect(plan.actions.map((action) => action.id)).toEqual([
      'due:card-retention',
      'due:card-extra',
      'wrap-up',
    ])
  })
})
