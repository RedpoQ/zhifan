import type { TodayReviews } from '@/lib/clients/release'
import type { ReviewSession, TodayCheckItem } from '@/lib/clients/review'

/** 「今天」与「练习 / 到期复习」共用的今日复习状态筛选与队列上限。 */
export const TODAY_REVIEW_STATES = ['prepared', 'active'] as const
export const TODAY_REVIEW_PREVIEW_LIMIT = 5
export const TODAY_CHECK_FETCH_LIMIT = 10
export const TODAY_SESSION_FETCH_LIMIT = 20

export type TodayQueueSourceFacts = {
  /** 请求本身是否成功；失败时不能把空数组当成没有待办。 */
  succeeded: boolean
  /** 请求时交给服务端的窗口大小；返回条数到达上限时无法证明没有更多。 */
  fetchLimit: number
}

export type TodayReviewQueue = {
  dueCards: TodayReviews['items']
  recoverableCards: TodayReviews['recoverableItems']
  remainingToday: TodayReviews['remainingToday']
  deferredReason: TodayReviews['deferredReason']
  dueChecks: TodayCheckItem[]
  otherChecks: TodayCheckItem[]
  unscheduledSessions: ReviewSession[]
  dueCardsComplete: boolean
  checksComplete: boolean
  sessionsComplete: boolean
  /** 本轮读取是否可判定为该来源失败（请求失败或返回的不是数组）。 */
  checkSourceFailed: boolean
  sessionSourceFailed: boolean
  complete: boolean
  cardRoundCount: number | null
  otherCount: number | null
  totalCount: number | null
  previewCount: number
  previewTruncated: boolean
}

function sourceComplete(source: TodayQueueSourceFacts, loadedCount: number): boolean {
  return source.succeeded && source.fetchLimit > 0 && loadedCount < source.fetchLimit
}

/**
 * 统一派生今日复习队列与待复习计数（`/` 今日台、左侧「今天」角标、`/practice` 首屏共用）。
 *
 * 规则：
 * - `checks` / `sessions` 不是数组时按该来源失败处理：不参与聚合，也不把空数组当成没有待办；
 * - `dueChecks` 只计已到期且来源可用的手动排期，按 `sessionId` 与会话去重，不看标题或文案；
 * - `dueCards` 是服务端返回的本轮到期卡预览，`remainingToday` / `deferredReason` 保留服务端事实；
 * - 每路来源分开看「请求成功」与「可证明全量」：请求失败，或返回条数到达传入的窗口上限，
 *   都不能证明全量；任一路无法证明时 `totalCount` / `otherCount` 为 `null`，
 *   不把已加载的部分计数当成完整总数，`previewTruncated` 也不宣布截断总数；
 * - `previewCount` 是页面目前展开的行数，来源完整时 `previewTruncated` 说明它与总数不同；
 * - `totalCount = dueCards.length + dueChecks.length + 未结束且未排期的会话总数`（仅来源完整时）。
 */
export function buildTodayReviewQueue({
  dueReviews,
  dueSource,
  checks,
  checkSource,
  sessions,
  sessionSource,
  previewLimit = TODAY_REVIEW_PREVIEW_LIMIT,
}: {
  dueReviews: TodayReviews
  dueSource: TodayQueueSourceFacts
  checks: readonly TodayCheckItem[] | null | undefined
  checkSource: TodayQueueSourceFacts
  sessions: readonly ReviewSession[] | null | undefined
  sessionSource: TodayQueueSourceFacts
  previewLimit?: number
}): TodayReviewQueue {
  const dueCards = dueReviews.items
  const checkRows = Array.isArray(checks) ? checks : []
  const sessionRows = Array.isArray(sessions) ? sessions : []
  const checkSucceeded = Array.isArray(checks) && checkSource.succeeded
  const sessionSucceeded = Array.isArray(sessions) && sessionSource.succeeded
  const dueChecks = checkRows.filter((item) => item.dueStatus === 'due' && item.sourceStatus === 'ready')
  const otherChecks = checkRows.filter((item) => item.dueStatus !== 'due' || item.sourceStatus !== 'ready')
  const scheduledSessions = new Set(
    dueChecks.map((item) => item.sessionId).filter((id): id is string => Boolean(id)),
  )
  const openSessions = sessionRows.filter(
    (item) =>
      (item.state === 'prepared' || item.state === 'active') && !scheduledSessions.has(item.id),
  )
  const unscheduledSessions = openSessions.slice(0, previewLimit)
  const dueCardsComplete = sourceComplete(dueSource, dueCards.length)
  const checksComplete = sourceComplete(
    { succeeded: checkSucceeded, fetchLimit: checkSource.fetchLimit },
    checkRows.length,
  )
  const sessionsComplete = sourceComplete(
    { succeeded: sessionSucceeded, fetchLimit: sessionSource.fetchLimit },
    sessionRows.length,
  )
  const complete = dueCardsComplete && checksComplete && sessionsComplete
  const loadedOtherCount = dueChecks.length + openSessions.length
  const otherCount = complete ? loadedOtherCount : null
  const totalCount = complete ? dueCards.length + loadedOtherCount : null
  const previewCount = dueCards.length + dueChecks.length + unscheduledSessions.length

  return {
    dueCards,
    recoverableCards: dueReviews.recoverableItems,
    remainingToday: dueReviews.remainingToday,
    deferredReason: dueReviews.deferredReason,
    dueChecks,
    otherChecks,
    unscheduledSessions,
    dueCardsComplete,
    checksComplete,
    sessionsComplete,
    checkSourceFailed: !checkSucceeded,
    sessionSourceFailed: !sessionSucceeded,
    complete,
    cardRoundCount: dueCardsComplete ? dueCards.length : null,
    otherCount,
    totalCount,
    previewCount,
    previewTruncated: totalCount !== null && previewCount < totalCount,
  }
}
