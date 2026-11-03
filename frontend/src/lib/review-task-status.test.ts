import { describe, expect, it } from 'vitest'

import type { ReviewTaskStatus } from './api-types'
import {
  REVIEW_TASK_LABELS,
  REVIEW_TASK_STYLES,
  reviewTaskAction,
  reviewTaskCta,
} from './review-task-status'

const STATUSES: ReviewTaskStatus[] = [
  'pending',
  'in_progress',
  'awaiting_validation',
  'validated',
]

describe('review task status semantics', () => {
  it('labels every status', () => {
    expect(STATUSES.map((status) => REVIEW_TASK_LABELS[status])).toEqual([
      '待开始',
      '复习中',
      '等待再次验证',
      '本轮验证通过',
    ])
  })

  it('styles every status', () => {
    expect(STATUSES.map((status) => REVIEW_TASK_STYLES[status])).toEqual([
      'border-blue-200 bg-blue-50 text-blue-700',
      'border-amber-200 bg-amber-50 text-amber-700',
      'border-emerald-200 bg-emerald-50 text-emerald-700',
      'border-teal-200 bg-teal-50 text-teal-700',
    ])
  })

  it('labels the primary call to action per status', () => {
    expect(STATUSES.map((status) => reviewTaskCta(status))).toEqual([
      '开始复习',
      '继续复习',
      '开始验证',
      '本轮验证通过',
    ])
  })

  it('maps each status to the action the queue button performs', () => {
    expect(STATUSES.map((status) => reviewTaskAction(status))).toEqual([
      'start',
      'review',
      'validation',
      'done',
    ])
  })

  it('keeps the pre-refactor behavior for an unknown status', () => {
    // Not reachable through the typed API; the queue used to fall through to the
    // validated copy and to the "open the unit" branch, and that is unchanged.
    const unknown = 'archived' as unknown as ReviewTaskStatus

    expect(REVIEW_TASK_LABELS[unknown]).toBeUndefined()
    expect(REVIEW_TASK_STYLES[unknown]).toBeUndefined()
    expect(reviewTaskCta(unknown)).toBe('本轮验证通过')
    expect(reviewTaskAction(unknown)).toBe('review')
  })
})
