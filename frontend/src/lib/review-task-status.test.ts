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
      'border-[var(--info-border)] bg-[var(--info-bg)] text-[var(--info-text)]',
      'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]',
      'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
      'border-[var(--success-border)] bg-[var(--success-chip-bg)] text-[var(--success-text)]',
    ])
  })

  it('styles statuses with semantic tokens that stay distinct', () => {
    const styles = STATUSES.map((status) => REVIEW_TASK_STYLES[status])
    // 每个状态用同一套形状：边框 + 底色 + 文字都是 token，不写色值。
    for (const style of styles) {
      expect(style).toMatch(/border-\[var\(--[a-z-]+\)\]/)
      expect(style).toMatch(/bg-\[var\(--[a-z-]+\)\]/)
      expect(style).toMatch(/text-\[var\(--[a-z-]+\)\]/)
      // 原始调色板（`border-emerald-200`）不得回到状态映射里。
      expect(style).not.toMatch(/-\d{2,3}("|\s|$)/)
    }
    // 四个状态仍然可区分：底色各自不同（等待验证=success 绿底，已验证通过=success chip 青绿底）。
    expect(new Set(styles).size).toBe(STATUSES.length)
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
