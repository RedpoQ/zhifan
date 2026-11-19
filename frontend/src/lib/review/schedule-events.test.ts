/**
 * 排期事件库的规则测试（纯逻辑，不渲染）：
 * - 只有拿到真实写入结果才发布；失败路径没有可发布的东西（调用点决定）；
 * - 同一会话 revision 更大的事实胜出，不会被迟到的旧响应覆盖；
 * - 「一次读取」与「已发布事实」合并后只有一条：读取更新时读取胜出。
 */

import { describe, expect, it } from 'vitest'

import type { ReviewSchedule } from '@/lib/clients/review'

import {
  getPublishedSchedules,
  mergePublishedSchedules,
  publishReviewSchedule,
  subscribePublishedSchedules,
} from './schedule-events'

function schedule(
  sessionId: string | null,
  dueAt: string | null,
  revision = 1,
  overrides: Partial<ReviewSchedule> = {},
): ReviewSchedule {
  const writtenAt = overrides.createdAt ?? '2026-11-07T00:00:00Z'
  return {
    id: `sch-${sessionId ?? 'none'}-${revision}`,
    sessionId,
    scopeKind: 'resource_section',
    scope: { documentId: 'doc_1', unitId: 'unit_1' },
    dueAt,
    state: 'scheduled',
    reason: 'explicit_due_at',
    evidence: {},
    revision,
    createdAt: writtenAt,
    updatedAt: writtenAt,
    mastery: null,
    capabilityConclusion: null,
    ...overrides,
  }
}

describe('排期事件：发布与合并', () => {
  it('同一会话只保留 revision 更大的事实，迟到的小 revision 不覆盖', () => {
    publishReviewSchedule(schedule('sess-store-a', '2026-11-08', 2))
    publishReviewSchedule(schedule('sess-store-a', '2026-11-01', 1))

    const stored = getPublishedSchedules().get('sess-store-a')
    expect(stored?.dueAt).toBe('2026-11-08')
    expect(stored?.revision).toBe(2)
    expect(getPublishedSchedules().size).toBe(1)
  })

  it('一次读取比已发布事实更新时，读取胜出', () => {
    const read = [schedule('sess-store-b', '2026-11-20', 3)]
    const merged = mergePublishedSchedules(
      read,
      new Map([['sess-store-b', schedule('sess-store-b', '2026-11-08', 2)]]),
    )
    expect(merged).toHaveLength(1)
    expect(merged[0].dueAt).toBe('2026-11-20')
  })

  it('读取里没有该会话时，已发布的写入事实补上（写入已真实提交）', () => {
    const merged = mergePublishedSchedules(
      [schedule('sess-store-c', null, 1)],
      new Map([['sess-store-d', schedule('sess-store-d', '2026-11-08', 1)]]),
    )
    expect(merged.map((item) => item.sessionId)).toEqual(['sess-store-c', 'sess-store-d'])
  })

  it('同一会话的旧行 revision 同为 1 时，写入更晚到期日的新行仍然生效', () => {
    // 后端每次 POST 都插一行新记录、`revision` 恒为 1（`insert_schedule(..., revision=1)`）：
    // 一次读取读回来的旧行与刚写入的新行 revision 相同，按 revision 判新旧会保留旧日期。
    const read = [
      schedule('sess-group', '2026-11-20', 1, {
        id: 'sch-old',
        createdAt: '2026-11-06T00:00:00Z',
      }),
    ]
    const fresh = schedule('sess-group', '2026-11-08', 1, {
      id: 'sch-fresh',
      createdAt: '2026-11-07T04:00:00Z',
    })

    const merged = mergePublishedSchedules(read, new Map([['sess-group', fresh]]))

    // 只有一个事实：这次写入的日期，旧行整组被替换掉。
    expect(merged).toHaveLength(1)
    expect(merged[0].id).toBe('sch-fresh')
    expect(merged[0].dueAt).toBe('2026-11-08')
  })

  it('同一会话在读取里有多行时，整组一起替换，不只换命中的第一条', () => {
    // 后端 `list_schedules` 按 `due_at` 升序返回：同会话多行时第一条是最早到期那行。
    const read = [
      schedule('sess-multi', '2026-11-09', 1, { id: 'sch-a', createdAt: '2026-11-05T00:00:00Z' }),
      schedule('sess-multi', '2026-11-20', 1, { id: 'sch-b', createdAt: '2026-11-06T00:00:00Z' }),
      schedule('sess-other', '2026-11-30', 1, { id: 'sch-c' }),
    ]
    const fresh = schedule('sess-multi', '2026-11-11', 1, {
      id: 'sch-fresh',
      createdAt: '2026-11-07T04:00:00Z',
    })

    const merged = mergePublishedSchedules(read, new Map([['sess-multi', fresh]]))

    expect(merged.map((item) => item.id)).toEqual(['sch-fresh', 'sch-c'])
  })

  it('读取里已经有这次写入的行时不再补一条（后端已读回来，读取就是事实）', () => {
    const fresh = schedule('sess-seen', '2026-11-08', 1, {
      id: 'sch-fresh',
      createdAt: '2026-11-07T04:00:00Z',
    })
    const merged = mergePublishedSchedules([fresh], new Map([['sess-seen', fresh]]))
    expect(merged).toHaveLength(1)
    expect(merged[0].id).toBe('sch-fresh')
  })

  it('读取里有写入时刻更晚的行时，读取胜出且不被整组替换', () => {
    const read = [
      schedule('sess-later', '2026-11-09', 1, { id: 'sch-later', createdAt: '2026-11-07T05:00:00Z' }),
    ]
    const earlier = schedule('sess-later', '2026-11-08', 1, {
      id: 'sch-earlier',
      createdAt: '2026-11-07T04:00:00Z',
    })

    const merged = mergePublishedSchedules(read, new Map([['sess-later', earlier]]))
    expect(merged.map((item) => item.id)).toEqual(['sch-later'])
  })

  it('发布只按写入时刻覆盖：更晚的写入生效，同一时刻保留先确认的那条', () => {
    const first = schedule('sess-pub', '2026-11-08', 1, {
      id: 'sch-first',
      createdAt: '2026-11-07T04:00:00Z',
    })
    const later = schedule('sess-pub', '2026-11-14', 1, {
      id: 'sch-later',
      createdAt: '2026-11-07T04:00:05Z',
    })
    publishReviewSchedule(first)
    publishReviewSchedule(later)
    expect(getPublishedSchedules().get('sess-pub')?.id).toBe('sch-later')

    // 同一秒的第二次写入：先后读不出来，保留已确认的那条（不按 revision 猜）。
    publishReviewSchedule(schedule('sess-pub', '2026-11-01', 9, { id: 'sch-equal' }))
    expect(getPublishedSchedules().get('sess-pub')?.id).toBe('sch-later')
  })

  it('订阅者只在发布时被通知，取消订阅后不再收到', () => {
    let calls = 0
    const unsubscribe = subscribePublishedSchedules(() => {
      calls += 1
    })

    // 没有会话归属的排期无从发布：不通知，界面也没法据此更新哪一行。
    publishReviewSchedule(schedule(null, '2026-11-08', 1))
    expect(calls).toBe(0)

    publishReviewSchedule(schedule('sess-store-e', '2026-11-08', 1))
    expect(calls).toBe(1)

    unsubscribe()
    publishReviewSchedule(schedule('sess-store-e', '2026-11-09', 2))
    expect(calls).toBe(1)
  })
})
