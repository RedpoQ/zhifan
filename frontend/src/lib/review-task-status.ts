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

/** Badge classes for a status badge (`rounded-full border px-…` shell). */
export const REVIEW_TASK_STYLES: Record<ReviewTaskStatus, string> = {
  pending: 'border-blue-200 bg-blue-50 text-blue-700',
  in_progress: 'border-amber-200 bg-amber-50 text-amber-700',
  awaiting_validation: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  validated: 'border-teal-200 bg-teal-50 text-teal-700',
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
