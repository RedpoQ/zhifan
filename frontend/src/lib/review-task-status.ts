import type { ReviewTaskStatus } from './api-types'

/**
 * Single source of the review-task status semantics that the UI renders.
 *
 * The four statuses come from the API contract (`ReviewTaskStatus`); the queue
 * page owns the only short label / badge style / primary-action copy used in the
 * app, so they live here instead of being re-declared per page.
 */
export const REVIEW_TASK_LABELS: Record<ReviewTaskStatus, string> = {
  pending: '待开始',
  in_progress: '复习中',
  awaiting_validation: '等待再次验证',
  validated: '本轮验证通过',
}

/**
 * Badge classes for a status badge (`rounded-full border px-…` shell).
 *
 * 只引用语义 token：四个状态仍然可区分——待开始=信息蓝、复习中=警告橙、
 * 等待再次验证=成功绿底、本轮验证通过=成功 chip 底（原来的 emerald 与 teal 两档
 * 分别对应 `--success-bg` 与 `--success-chip-bg`，色相与主次都不变）。
 */
export const REVIEW_TASK_STYLES: Record<ReviewTaskStatus, string> = {
  pending: 'border-[var(--info-border)] bg-[var(--info-bg)] text-[var(--info-text)]',
  in_progress: 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]',
  awaiting_validation:
    'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
  validated:
    'border-[var(--success-border)] bg-[var(--success-chip-bg)] text-[var(--success-text)]',
}

/** Copy of the queue card's primary button. */
const REVIEW_TASK_CTAS: Record<ReviewTaskStatus, string> = {
  pending: '开始复习',
  in_progress: '继续复习',
  awaiting_validation: '开始验证',
  validated: '本轮验证通过',
}

/** What the queue card's primary button does for a status. */
export type ReviewTaskAction = 'start' | 'review' | 'validation' | 'done'

/**
 * Copy for the queue's primary button.
 *
 * Kept as a function rather than an exported map: the previous queue code ended
 * in an unconditional `return '本轮验证通过'`, so any value outside the union
 * rendered the validated copy. The fallthrough preserves that exact behavior.
 */
export function reviewTaskCta(status: ReviewTaskStatus): string {
  return REVIEW_TASK_CTAS[status] ?? REVIEW_TASK_CTAS.validated
}

/**
 * Action the queue's primary button performs.
 *
 * `done` is the only outcome that leaves the button disabled; every other status
 * (including an unexpected one, as before) opens the unit or the validation view.
 */
export function reviewTaskAction(status: ReviewTaskStatus): ReviewTaskAction {
  if (status === 'pending') return 'start'
  if (status === 'awaiting_validation') return 'validation'
  if (status === 'validated') return 'done'
  return 'review'
}
