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
  needsReviewItems: TodayReviews['needsReviewItems']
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

const DUE_STATUS_ORDER: Record<TodayCheckItem['dueStatus'], number> = {
  due: 0,
  future: 1,
  unknown: 2,
}

const OPEN_SESSION_STATE_ORDER: Record<'active' | 'prepared', number> = {
  active: 0,
  prepared: 1,
}

function parseInstant(value: string | null | undefined): number | null {
  if (!value) return null
  const text = value.trim()
  if (!text) return null
  const ms = Date.parse(text)
  return Number.isNaN(ms) ? null : ms
}

function compareText(a: string, b: string): number {
  if (a < b) return -1
  if (a > b) return 1
  return 0
}

function nonBlank(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const text = value.trim()
  return text || null
}

function compareCheckPriority(a: TodayCheckItem, b: TodayCheckItem): number {
  const sourceDiff = (a.sourceStatus === 'ready' ? 0 : 1) - (b.sourceStatus === 'ready' ? 0 : 1)
  if (sourceDiff !== 0) return sourceDiff
  const statusDiff = DUE_STATUS_ORDER[a.dueStatus] - DUE_STATUS_ORDER[b.dueStatus]
  if (statusDiff !== 0) return statusDiff
  const aDue = parseInstant(a.dueAt)
  const bDue = parseInstant(b.dueAt)
  if (aDue !== null && bDue !== null && aDue !== bDue) return aDue - bDue
  if (aDue !== null && bDue === null) return -1
  if (aDue === null && bDue !== null) return 1
  if (a.revision !== b.revision) return b.revision - a.revision
  return compareText(a.scheduleId, b.scheduleId)
}

function compareOpenSessionPriority(a: ReviewSession, b: ReviewSession): number {
  const aState =
    a.state === 'active' ? OPEN_SESSION_STATE_ORDER.active : OPEN_SESSION_STATE_ORDER.prepared
  const bState =
    b.state === 'active' ? OPEN_SESSION_STATE_ORDER.active : OPEN_SESSION_STATE_ORDER.prepared
  if (aState !== bState) return aState - bState
  const aUpdated = parseInstant(a.updatedAt)
  const bUpdated = parseInstant(b.updatedAt)
  if (aUpdated !== null && bUpdated !== null && aUpdated !== bUpdated) return bUpdated - aUpdated
  if (aUpdated !== null && bUpdated === null) return -1
  if (aUpdated === null && bUpdated !== null) return 1
  const aCreated = parseInstant(a.createdAt)
  const bCreated = parseInstant(b.createdAt)
  if (aCreated !== null && bCreated !== null && aCreated !== bCreated) return aCreated - bCreated
  if (aCreated !== null && bCreated === null) return -1
  if (aCreated === null && bCreated !== null) return 1
  return compareText(a.id, b.id)
}

function canonicalScopeKey(
  scopeKind: ReviewSession['scopeKind'] | null,
  scope: ReviewSession['scope'] | null,
): string | null {
  if (!scopeKind || !scope || typeof scope !== 'object') return null
  if (scopeKind === 'resource_section') {
    const { documentId, unitId } = scope as { documentId?: unknown; unitId?: unknown }
    const doc = nonBlank(documentId)
    const unit = nonBlank(unitId)
    return doc && unit ? JSON.stringify(['resource_section', doc, unit]) : null
  }
  if (scopeKind === 'note') {
    const id = nonBlank((scope as { noteId?: unknown }).noteId)
    return id ? JSON.stringify(['note', id]) : null
  }
  if (scopeKind === 'concept') {
    const id = nonBlank((scope as { conceptId?: unknown }).conceptId)
    return id ? JSON.stringify(['concept', id]) : null
  }
  if (scopeKind === 'capability') {
    const id = nonBlank((scope as { capabilityId?: unknown }).capabilityId)
    return id ? JSON.stringify(['capability', id]) : null
  }
  if (scopeKind === 'phase') {
    const id = nonBlank((scope as { phaseId?: unknown }).phaseId)
    return id ? JSON.stringify(['phase', id]) : null
  }
  return null
}

function resourceSectionUnitId(
  scopeKind: ReviewSession['scopeKind'] | null,
  scope: ReviewSession['scope'] | null,
): string | null {
  if (scopeKind !== 'resource_section' || !scope || typeof scope !== 'object') return null
  return nonBlank((scope as { unitId?: unknown }).unitId)
}

/**
 * 统一派生今日复习队列与待复习计数（`/` 今日台、左侧「今天」角标、`/practice` 首屏共用）。
 *
 * 规则：
 * - `checks` / `sessions` 不是数组时按该来源失败处理：不参与聚合，也不把空数组当成没有待办；
 * - 同一非空 `sessionId` 的多条手动排期合并为一条：优先 `sourceStatus === 'ready'`，
 *   再按 `due` < `future` < `unknown`、最早 `dueAt`、最新 `revision`、`scheduleId` 升序选取；
 *   `sessionId` 为空的行保持独立不合并；
 * - 凡 `sourceStatus === 'ready'` 的排期（含 `dueChecks` 与 `otherChecks`）已覆盖的 `sessionId`，
 *   都不再出现在 `unscheduledSessions` 中，避免同一会话同时落入待办列表与「其他排期」；
 * - 未排期的开放会话（`prepared` / `active`）先按 `id` 去重，再按规范化非空范围身份
 *   （`resource_section` 的 `documentId + unitId`、`noteId`、`conceptId`、`capabilityId`、`phaseId`）
 *   合并，绝不按标题合并；代表行优先 `active`、再最新 `updatedAt`、最早 `createdAt`、`id` 升序；
 * - `dueCards` 是服务端返回的本轮到期卡预览（按 `cardId` 防御去重），`remainingToday` /
 *   `deferredReason` 保留服务端事实；当 `targetKind === 'unit'` 且 `learningUnitId` 非空时，
 *   同一单元的 `resource_section` 到期排期与开放会话由 `dueCard` 作为唯一 FSRS 入口承接；
 * - 每路来源分开看「请求成功」与「可证明全量」：使用去重前的原始返回条数判断是否触达窗口上限；
 *   任一路无法证明时 `totalCount` / `otherCount` 为 `null`，不把已加载的部分计数当成完整总数；
 * - `previewCount` 是页面目前展开的行数，来源完整时 `previewTruncated` 说明它与总数不同；
 * - `totalCount = dueCards.length + dueChecks.length + 未结束且未排期且去重后的会话总数`（仅来源完整时）。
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
  const rawDueCards = dueReviews.items
  const dueCards: TodayReviews['items'] = []
  const seenCardIds = new Set<string>()
  for (const item of rawDueCards) {
    const cardId = nonBlank(item.cardId)
    if (cardId) {
      if (seenCardIds.has(cardId)) continue
      seenCardIds.add(cardId)
    }
    dueCards.push(item)
  }
  const dueCardUnitIds = new Set(
    dueCards
      .filter((item) => item.targetKind === 'unit')
      .map((item) => nonBlank(item.learningUnitId))
      .filter((id): id is string => id !== null),
  )

  const checkRows = Array.isArray(checks) ? checks : []
  const sessionRows = Array.isArray(sessions) ? sessions : []
  const checkSucceeded = Array.isArray(checks) && checkSource.succeeded
  const sessionSucceeded = Array.isArray(sessions) && sessionSource.succeeded

  const dedupedChecks: TodayCheckItem[] = []
  const checkIndexBySession = new Map<string, number>()
  for (const item of checkRows) {
    const sessionId = nonBlank(item.sessionId)
    if (!sessionId) {
      dedupedChecks.push(item)
      continue
    }
    const existingIndex = checkIndexBySession.get(sessionId)
    if (existingIndex === undefined) {
      checkIndexBySession.set(sessionId, dedupedChecks.length)
      dedupedChecks.push(item)
      continue
    }
    if (compareCheckPriority(item, dedupedChecks[existingIndex]) < 0) {
      dedupedChecks[existingIndex] = item
    }
  }

  const scheduledSessions = new Set(
    dedupedChecks
      .filter((item) => item.sourceStatus === 'ready')
      .map((item) => nonBlank(item.sessionId))
      .filter((id): id is string => id !== null),
  )
  const dueChecks = dedupedChecks.filter((item) => {
    if (item.dueStatus !== 'due' || item.sourceStatus !== 'ready') return false
    const unitId = resourceSectionUnitId(item.scopeKind, item.scope)
    return !(unitId && dueCardUnitIds.has(unitId))
  })
  const otherChecks = dedupedChecks.filter(
    (item) => item.dueStatus !== 'due' || item.sourceStatus !== 'ready',
  )

  const openSessionsById: ReviewSession[] = []
  const openIndexById = new Map<string, number>()
  for (const item of sessionRows) {
    if (item.state !== 'prepared' && item.state !== 'active') continue
    const sessionId = nonBlank(item.id)
    if (sessionId && scheduledSessions.has(sessionId)) continue
    const unitId = resourceSectionUnitId(item.scopeKind, item.scope)
    if (unitId && dueCardUnitIds.has(unitId)) continue
    if (!sessionId) {
      openSessionsById.push(item)
      continue
    }
    const existingIndex = openIndexById.get(sessionId)
    if (existingIndex === undefined) {
      openIndexById.set(sessionId, openSessionsById.length)
      openSessionsById.push(item)
      continue
    }
    if (compareOpenSessionPriority(item, openSessionsById[existingIndex]) < 0) {
      openSessionsById[existingIndex] = item
    }
  }

  const openSessions: ReviewSession[] = []
  const openIndexByScope = new Map<string, number>()
  for (const item of openSessionsById) {
    const scopeKey = canonicalScopeKey(item.scopeKind, item.scope)
    if (!scopeKey) {
      openSessions.push(item)
      continue
    }
    const existingIndex = openIndexByScope.get(scopeKey)
    if (existingIndex === undefined) {
      openIndexByScope.set(scopeKey, openSessions.length)
      openSessions.push(item)
      continue
    }
    if (compareOpenSessionPriority(item, openSessions[existingIndex]) < 0) {
      openSessions[existingIndex] = item
    }
  }

  const unscheduledSessions = openSessions.slice(0, previewLimit)
  const dueCardsComplete = sourceComplete(dueSource, rawDueCards.length)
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
    needsReviewItems: dueReviews.needsReviewItems,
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
