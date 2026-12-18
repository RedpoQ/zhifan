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
  remainingToday: TodayReviews['remainingToday']
  deferredReason: TodayReviews['deferredReason']
  dueChecks: TodayCheckItem[]
  otherChecks: TodayCheckItem[]
  unscheduledSessions: ReviewSession[]
  cardRoundCount: number
  otherCount: number
  totalCount: number | null
  previewCount: number
  previewTruncated: boolean
}

/**
 * 统一派生今日复习队列与待复习计数（`/` 今日台、左侧「今天」角标、`/practice` 首屏共用）。
 *
 * 规则：
 * - `dueChecks` 只计已到期且来源可用的手动排期，按 `sessionId` 与会话去重，不看标题或文案；
 * - `dueCards` 是服务端返回的本轮到期卡预览，`remainingToday` / `deferredReason` 保留服务端事实；
 * - `complete` 由调用方按三个来源是否都读取成功传入；不完整时 `totalCount` 为 `null`，
 *   不把已加载的部分计数当成完整总数，`previewTruncated` 也不宣布截断总数；
 * - `previewCount` 是页面目前展开的行数，来源完整时 `previewTruncated` 说明它与总数不同；
 * - `totalCount = dueCards.length + dueChecks.length + 未结束且未排期的会话总数`（仅来源完整时）。
 */
export function buildTodayReviewQueue({
  dueReviews,
  checks,
  sessions,
  complete,
  previewLimit = TODAY_REVIEW_PREVIEW_LIMIT,
}: {
  dueReviews: TodayReviews
  checks: readonly TodayCheckItem[]
  sessions: readonly ReviewSession[]
  complete: boolean
  previewLimit?: number
}): TodayReviewQueue {
  const dueCards = dueReviews.items
  const dueChecks = checks.filter((item) => item.dueStatus === 'due' && item.sourceStatus === 'ready')
  const otherChecks = checks.filter((item) => item.dueStatus !== 'due' || item.sourceStatus !== 'ready')
  const scheduledSessions = new Set(
    dueChecks.map((item) => item.sessionId).filter((id): id is string => Boolean(id)),
  )
  const openSessions = sessions.filter(
    (item) =>
      (item.state === 'prepared' || item.state === 'active') && !scheduledSessions.has(item.id),
  )
  const unscheduledSessions = openSessions.slice(0, previewLimit)
  const otherCount = dueChecks.length + openSessions.length
  const totalCount = complete ? dueCards.length + otherCount : null
  const previewCount = dueCards.length + dueChecks.length + unscheduledSessions.length

  return {
    dueCards,
    recoverableCards: dueReviews.recoverableItems,
    remainingToday: dueReviews.remainingToday,
    deferredReason: dueReviews.deferredReason,
    dueChecks,
    otherChecks,
    unscheduledSessions,
    cardRoundCount: dueCards.length,
    otherCount,
    totalCount,
    previewCount,
    previewTruncated: totalCount !== null && previewCount < totalCount,
  }
}
