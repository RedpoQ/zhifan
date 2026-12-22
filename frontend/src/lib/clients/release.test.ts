import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getDueReviewTarget,
  getStudySelection,
  getTodayReviews,
  decodeReleaseSummary,
  decodeUnitRelease,
  getLearningUnitRelease,
  getLearningUnitsRelease,
  getThreadReleaseSummary,
  isReleaseUnavailable,
} from './release'

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown) {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

const RELEASE_WIRE = {
  learning_unit_id: 'u1',
  state: 'consolidating',
  consecutive_independent_passes: 1,
  is_blind_spot: false,
  conditions: {
    in_session_independent_pass: true,
    cross_day_independent_passes: 0,
    required_cross_day_independent_passes: 1,
  },
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('release client（B0 只读投影）', () => {
  it('把后端的 snake_case 解析成领域类型，数值原样透传', () => {
    expect(decodeUnitRelease(RELEASE_WIRE)).toEqual({
      learningUnitId: 'u1',
      state: 'consolidating',
      consecutiveIndependentPasses: 1,
      isBlindSpot: false,
      conditions: {
        inSessionIndependentPass: true,
        crossDayIndependentPasses: 0,
        requiredCrossDayIndependentPasses: 1,
      },
    })
    expect(decodeReleaseSummary({ released: 1, total: 2 })).toEqual({ released: 1, total: 2 })
  })

  it('形状不符时抛错，不返回一个假的 0/0 或「已释放」', () => {
    expect(() => decodeUnitRelease({ ...RELEASE_WIRE, state: 'released?' })).toThrow(/release\.state/)
    expect(() =>
      decodeUnitRelease({ ...RELEASE_WIRE, conditions: { in_session_independent_pass: 'yes' } }),
    ).toThrow(/conditions/)
    expect(() => decodeReleaseSummary({ released: '1' })).toThrow(/summary\.released/)
  })

  it('GET 学习单元释放投影走传输层，路径对 id 做编码', async () => {
    transport.send.mockResolvedValueOnce(respond(200, RELEASE_WIRE))

    const release = await getLearningUnitRelease('u 1')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/learning-units/u%201/release',
    })
    expect(release.state).toBe('consolidating')
  })

  it('批量读取只发一次请求，传递 signal 并保留缺席 ID', async () => {
    const { signal } = new AbortController()
    transport.send.mockResolvedValueOnce(respond(200, { u1: RELEASE_WIRE }))

    await expect(getLearningUnitsRelease(['u1', 'missing'], signal)).resolves.toEqual(
      new Map([['u1', decodeUnitRelease(RELEASE_WIRE)]]),
    )
    expect(transport.send).toHaveBeenCalledExactlyOnceWith({
      method: 'GET',
      path: '/api/learning-units/release',
      query: { ids: 'u1,missing' },
      signal,
    })
  })

  it('批量读取透传后端错误，并拒绝无法对应到单元的投影', async () => {
    transport.send.mockResolvedValueOnce(respond(422, {
      detail: { code: 'RELEASE_IDS_REQUIRED', message: '请提供单元。' },
    }))
    await expect(getLearningUnitsRelease([])).rejects.toThrow('请提供单元。')
    transport.send.mockResolvedValueOnce(respond(200, { u2: RELEASE_WIRE }))
    await expect(getLearningUnitsRelease(['u2'])).rejects.toThrow(/learning_unit_id/)
  })

  it('GET 线程释放汇总走传输层', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { released: 0, total: 2 }))

    await expect(getThreadReleaseSummary('thread-1')).resolves.toEqual({ released: 0, total: 2 })
    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/study-threads/thread-1/release-summary',
    })
  })

  it('今日队列解码保留服务端单元名与限量读数，目标 GET 带 cardId', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      items: [{
        card_id: 'card-1', target_kind: 'unit', learning_unit_id: 'u1',
        objective_version_id: null, unit_title: '水的沸点',
        due_at: '2026-01-02T00:00:00Z', coverage: null, material_state: 'current',
      }],
      remaining_today: 1,
      deferred_reason: 'daily_limit',
      recoverable: [],
      needs_review: [],
    }))
    const reviews = await getTodayReviews({ limit: 5 })
    expect(reviews.items[0].unitTitle).toBe('水的沸点')
    expect(reviews.items[0]).toMatchObject({
      targetKind: 'unit', learningUnitId: 'u1', objectiveVersionId: null, coverage: null,
      materialState: 'current',
    })
    expect(reviews.recoverableItems).toEqual([])
    expect(reviews.remainingToday).toBe(1)
    expect(reviews.deferredReason).toBe('daily_limit')
    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET', path: '/api/review/today', query: { limit: '5' },
    })

    transport.send.mockResolvedValueOnce(respond(200, {
      card_id: 'card-1', target_kind: 'unit', learning_unit_id: 'u1',
      objective_version_id: null, unit_title: '水的沸点',
      due_at: '2026-01-02T00:00:00Z', question: null,
      selection_reason: null, no_question_reason: 'no_question',
      preparation: {
        variant: { available: true, unavailable_reason: null, message: null },
        recall: { available: true, unavailable_reason: null, message: null },
      },
      material_state: 'current', availability: 'answerable', recovery: null,
    }))
    const target = await getDueReviewTarget('card/1')
    expect(target).toEqual({
      cardId: 'card-1', targetKind: 'unit', learningUnitId: 'u1',
      objectiveVersionId: null, unitTitle: '水的沸点',
      dueAt: '2026-01-02T00:00:00Z', question: null,
      selectionReason: null, noQuestionReason: 'no_question',
      preparation: {
        variant: { available: true, unavailableReason: null, message: null },
        recall: { available: true, unavailableReason: null, message: null },
      },
      materialState: 'current', availability: 'answerable', recovery: null,
    })
    expect(transport.send).toHaveBeenLastCalledWith({
      method: 'GET', path: '/api/review/today/card%2F1',
    })
  })

  it('今日队列解码只读「需回看」投影并拒绝缺失该字段的响应', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      items: [], remaining_today: 0, deferred_reason: null, recoverable: [],
      needs_review: [{
        thread_id: 'thread-1', thread_title: '函数定义复习', item_id: 'item-1',
        prompt_summary: '函数定义必须同时满足哪一组要求？', needs_review: true,
        last_revealed_at: '2026-03-01T08:00:00+00:00',
      }],
    }))
    const reviews = await getTodayReviews({ limit: 5 })
    expect(reviews.needsReviewItems).toEqual([{
      threadId: 'thread-1', threadTitle: '函数定义复习', itemId: 'item-1',
      promptSummary: '函数定义必须同时满足哪一组要求？', needsReview: true,
      lastRevealedAt: '2026-03-01T08:00:00+00:00',
    }])

    transport.send.mockResolvedValueOnce(respond(200, {
      items: [], remaining_today: 0, deferred_reason: null, recoverable: [],
    }))
    await expect(getTodayReviews({ limit: 5 })).rejects.toThrow(/needs_review/)
  })

  it('无资料目标：单元为空、带上 #286 的覆盖结论，且不改写状态', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      items: [{
        card_id: 'release:objective:ov-1', target_kind: 'objective',
        learning_unit_id: null, objective_version_id: 'ov-1',
        unit_title: '回忆三个必要条件', due_at: '2026-01-02T00:00:00Z',
        coverage: {
          objectiveVersionId: 'ov-1',
          coverageStatus: 'unknown',
          coverageReasonCodes: ['material_set_source_revision_stale'],
          requiredDimensions: null,
        },
        material_state: 'current',
      }],
      remaining_today: 1,
      deferred_reason: null,
      recoverable: [],
      needs_review: [],
    }))
    const reviews = await getTodayReviews({ limit: 5 })
    expect(reviews.items[0]).toMatchObject({
      targetKind: 'objective',
      learningUnitId: null,
      objectiveVersionId: 'ov-1',
      coverage: {
        status: 'unknown',
        reasonCodes: ['material_set_source_revision_stale'],
      },
    })
  })

  it('未知的覆盖状态视为协议漂移，不当成没有结论', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      items: [{
        card_id: 'card-1', target_kind: 'unit', learning_unit_id: 'u1',
        objective_version_id: null, unit_title: '水的沸点',
        due_at: '2026-01-02T00:00:00Z',
        coverage: { coverageStatus: 'passed', coverageReasonCodes: [] },
        material_state: 'current',
      }],
      remaining_today: 1,
      deferred_reason: null,
      recoverable: [],
      needs_review: [],
    }))
    await expect(getTodayReviews({ limit: 5 })).rejects.toThrow(/coverageStatus/)
  })

  it('解码仅可回看的旧版到期项与到期卡的 view_only 恢复信息', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      items: [],
      remaining_today: 0,
      deferred_reason: null,
      recoverable: [{
        card_id: 'card-old', target_kind: 'unit', learning_unit_id: 'u1',
        objective_version_id: null, unit_title: '旧版章节',
        due_at: '2026-01-02T00:00:00Z', document_id: 'doc-1',
        content_revision_id: 'revision_old', can_read: true,
        reason: 'MATERIAL_CONTENT_CHANGED',
        message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
      }],
      needs_review: [],
    }))
    const reviews = await getTodayReviews({ limit: 5 })
    expect(reviews.recoverableItems).toEqual([{
      cardId: 'card-old', targetKind: 'unit', learningUnitId: 'u1',
      objectiveVersionId: null, unitTitle: '旧版章节',
      dueAt: '2026-01-02T00:00:00Z', documentId: 'doc-1',
      contentRevisionId: 'revision_old', canRead: true,
      reason: 'MATERIAL_CONTENT_CHANGED',
      message: '资料已重新解析，学习内容已变化；这张到期卡仅可回看旧版章节，不能继续作答。',
    }])

    transport.send.mockResolvedValueOnce(respond(200, {
      card_id: 'card-old', target_kind: 'unit', learning_unit_id: 'u1',
      objective_version_id: null, unit_title: '旧版章节',
      due_at: '2026-01-02T00:00:00Z', question: null,
      selection_reason: null, no_question_reason: null,
      preparation: {
        variant: { available: false, unavailable_reason: 'SOURCE_SUPERSEDED', message: '仅可回看' },
        recall: { available: false, unavailable_reason: 'SOURCE_SUPERSEDED', message: '仅可回看' },
      },
      material_state: 'current', availability: 'view_only',
      recovery: {
        reason: 'MATERIAL_CONTENT_CHANGED', message: '仅可回看',
        document_id: 'doc-1', learning_unit_id: 'u1', content_revision_id: 'revision_old',
        can_read: true,
      },
    }))
    const target = await getDueReviewTarget('card-old')
    expect(target.availability).toBe('view_only')
    expect(target.recovery).toEqual({
      reason: 'MATERIAL_CONTENT_CHANGED', message: '仅可回看',
      documentId: 'doc-1', learningUnitId: 'u1', contentRevisionId: 'revision_old',
      canRead: true,
    })
    expect(target.preparation.variant.unavailableReason).toBe('SOURCE_SUPERSEDED')
  })

  it('404 是可识别的「单元/线程不在了」，其它状态码保留后端文案', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, {
        detail: { code: 'LEARNING_UNIT_NOT_FOUND', message: '学习单元不存在。' },
      }),
    )
    const missing = await getLearningUnitRelease('u1').catch((reason: unknown) => reason)
    expect(isReleaseUnavailable(missing)).toBe(true)
    expect((missing as Error).message).toBe('学习单元不存在。')

    transport.send.mockResolvedValueOnce(respond(500, 'not json'))
    await expect(getThreadReleaseSummary('t1')).rejects.toThrow(/HTTP 500/)
  })
})

const SELECTION_WIRE = {
  selection_version: 'zhifan_study_selection_v1',
  read_only: true,
  status: 'known',
  mode: 'backlog_recovery',
  choice: 'retention',
  reason_codes: ['interruption_backlog_recovery', 'retention_preferred'],
  basis: {
    goal: null,
    due_count: 1,
    remaining_today: 0,
    deferred_reason: null,
    backlog_deferred: false,
    oldest_overdue_days: 14,
    interruption_days: 14,
    exam_window_days: 7,
    daily_review_limit: 5,
    recoverable_count: 0,
  },
  items: [{
    card_id: 'card-1', target_kind: 'unit', learning_unit_id: 'u1',
    objective_version_id: null, unit_title: '已释放单元',
    due_at: '2026-01-02T00:00:00Z', coverage: null, material_state: 'current',
    activity_kind: 'retention', reason_codes: ['released_retention_review'],
  }],
  limitations: ['no_new_schedule_or_history_write'],
}

describe('getStudySelection（#1183 只读学习选择）', () => {
  it('GET 走传输层，把后端的判定与队列顺序原样解析出来', async () => {
    transport.send.mockResolvedValueOnce(respond(200, SELECTION_WIRE))

    const selection = await getStudySelection()

    expect(transport.send).toHaveBeenCalledWith({ method: 'GET', path: '/api/review/selection' })
    expect(selection).toEqual({
      selectionVersion: 'zhifan_study_selection_v1',
      readOnly: true,
      status: 'known',
      mode: 'backlog_recovery',
      choice: 'retention',
      reasonCodes: ['interruption_backlog_recovery', 'retention_preferred'],
      items: [{
        cardId: 'card-1',
        unitTitle: '已释放单元',
        dueAt: '2026-01-02T00:00:00Z',
        activityKind: 'retention',
        reasonCodes: ['released_retention_review'],
      }],
      limitations: ['no_new_schedule_or_history_write'],
    })
  })

  it('没有依据时 choice 为空、status 为 unknown，不补一个默认优先级', async () => {
    transport.send.mockResolvedValueOnce(respond(200, {
      ...SELECTION_WIRE,
      status: 'unknown',
      mode: 'unknown',
      choice: null,
      reason_codes: ['insufficient_basis'],
      items: [],
    }))

    const selection = await getStudySelection()

    expect(selection.status).toBe('unknown')
    expect(selection.choice).toBeNull()
    expect(selection.items).toEqual([])
  })

  it('形状漂移时抛错，不当成「今天没有可选的卡」', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { ...SELECTION_WIRE, read_only: false }))
    await expect(getStudySelection()).rejects.toThrow(/read_only/)

    transport.send.mockResolvedValueOnce(respond(200, {
      ...SELECTION_WIRE,
      items: [{ ...SELECTION_WIRE.items[0], activity_kind: 'cramming' }],
    }))
    await expect(getStudySelection()).rejects.toThrow(/activity_kind/)

    transport.send.mockResolvedValueOnce(respond(200, { ...SELECTION_WIRE, mode: 'exam?' }))
    await expect(getStudySelection()).rejects.toThrow(/mode/)
  })

  it('读取失败说出是哪一次请求失败，不复用释放投影的 404 文案', async () => {
    transport.send.mockResolvedValueOnce(respond(404, 'not json'))
    await expect(getStudySelection()).rejects.toThrow('读取学习选择失败（HTTP 404）')
  })
})
