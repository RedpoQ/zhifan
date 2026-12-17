import type { TodayReviews } from '@/lib/clients/release'
import type { ReviewSession, TodayCheckItem } from '@/lib/clients/review'

/** 「今天」与「练习 / 到期复习」共用的今日复习状态筛选与队列上限。 */
export const TODAY_REVIEW_STATES = ['prepared', 'active'] as const
export const TODAY_REVIEW_PREVIEW_LIMIT = 5
export const TODAY_CHECK_FETCH_LIMIT = 10
export const TODAY_SESSION_FETCH_LIMIT = 20

export type TodayReviewQueue = {
  dueCards: TodayReviews['items']
  recoverableCards: TodayReviews['recoverableItems']
  deferredReason: TodayReviews['deferredReason']
  dueChecks: TodayCheckItem[]
  otherChecks: TodayCheckItem[]
  unscheduledSessions: ReviewSession[]
  totalCount: number
  otherCount: number
}

/**
 * 统一派生今日复习队列与待复习计数（`/` 今日台、左侧「今天」角标、`/practice` 首屏共用）。
 *
 * 规则：
 * - `dueChecks` 只计已到期且来源可用的手动排期；
 * - 若一个未结束会话（`prepared` / `active`）已经在 `dueChecks` 中，去重不重复计数；
 * - `totalCount = dueCards.length + dueChecks.length + unscheduledSessions.length`。
 */
export function buildTodayReviewQueue({
  dueReviews,
  checks,
  sessions,
  previewLimit = TODAY_REVIEW_PREVIEW_LIMIT,
}: {
  dueReviews: TodayReviews
  checks: readonly TodayCheckItem[]
  sessions: readonly ReviewSession[]
  previewLimit?: number
}): TodayReviewQueue {
  const dueCards = dueReviews.items
  const dueChecks = checks.filter((item) => item.dueStatus === 'due' && item.sourceStatus === 'ready')
  const otherChecks = checks.filter((item) => item.dueStatus !== 'due' || item.sourceStatus !== 'ready')
  const scheduledSessions = new Set(
    dueChecks.map((item) => item.sessionId).filter((id): id is string => Boolean(id)),
  )
  const unscheduledSessions = sessions
    .filter(
      (item) =>
        (item.state === 'prepared' || item.state === 'active') && !scheduledSessions.has(item.id),
    )
    .slice(0, previewLimit)
  const otherCount = dueChecks.length + unscheduledSessions.length

  return {
    dueCards,
    recoverableCards: dueReviews.recoverableItems,
    deferredReason: dueReviews.deferredReason,
    dueChecks,
    otherChecks,
    unscheduledSessions,
    totalCount: dueCards.length + otherCount,
    otherCount,
  }
}
