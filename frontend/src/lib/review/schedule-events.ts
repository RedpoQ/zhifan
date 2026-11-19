/**
 * 「会话排期已变」的唯一真相源。
 *
 * 为什么需要它：排期的**写入**发生在复习工作区（「明天 / 3 天后 / 7 天后」→
 * `POST /api/review-sessions/:id/schedules`），而排期的**读取**只有一处
 * （复习页的 `listReviewSchedules`）。写入方原先自己留一份 `scheduled` 状态，
 * 读取方又留一份 `schedules`，于是同屏出现两个互相矛盾的事实：Review Evidence
 * 显示「下次复习 2026-11-13」，左侧队列卡片仍写「尚未安排下次复习」。
 * 这是诚实性问题，不是刷新体验问题，所以只允许一份事实。
 *
 * 边界（ARCHITECTURE_CONTRACT §5「同一业务规则不得复制」）：
 * - **写入方只 publish**：`scheduleReviewNextCheck` 成功返回后调用一次
 *   {@link publishReviewSchedule}。失败 / 409 的路径不调用——界面不许假装成功。
 * - **读取方只 subscribe**：页面用 {@link useResolvedSchedules} 把「一次读取」
 *   与「已发布事实」合并成**唯一**可供渲染的列表，再传给所有展示方（队列行、
 *   Review Evidence、已记录的下次复习）。展示层不得再自持第二份 schedule 状态。
 * - 这里只保存在本会话内存里（不写 localStorage / SQLite）；刷新或切走再回来时
 *   以 `listReviewSchedules` 的真实读取为准，见 {@link mergePublishedSchedules}。
 *
 * **为什么不按行 `revision` 判新旧**：后端的排期写入是 append-only 的
 * `INSERT`（`review_session_service.py` 的 `insert_schedule(..., revision=1)`），
 * 每次 POST 都是**新 id、新行、revision 恒为 1**；`revision` 只在原地
 * `UPDATE`（`update_schedule_state`）时自增。因此「两个行的 revision 谁大」回答的是
 * 「谁被原地改过几次」，不是「谁写得更晚」——用它会得出「同一会话第二次写入不生效」。
 * 判断先后只用后端真实存在的写入时间字段：`updatedAt`（缺省退回 `createdAt`）。
 */

import { useMemo, useSyncExternalStore } from 'react'

import type { ReviewSchedule } from '@/lib/clients/review'
import { scheduleWrittenAt } from '@/lib/review/review-facts'

/** 写入成功后已确认的排期，按会话归属。`sessionId` 为 null 的排期无从归属，不进这里。 */
type PublishedSchedules = ReadonlyMap<string, ReviewSchedule>

const NONE: PublishedSchedules = new Map()

let published: PublishedSchedules = NONE
const listeners = new Set<() => void>()

function emit(next: PublishedSchedules): void {
  published = next
  for (const listener of listeners) listener()
}

export function subscribePublishedSchedules(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function getPublishedSnapshot(): PublishedSchedules {
  return published
}

/**
 * 发布一条**写入成功**的排期。
 *
 * 调用点只有一个：`scheduleReviewNextCheck` 的 resolve 分支。只有严格更晚的写入
 * 覆盖已有的已发布事实；写入时间相同（后端时间戳是秒级，两次写入落在同一秒）或
 * 读不出时间时保留先发布的那条——同一秒里的两行连后端也无法区分先后，保留先确认
 * 的那条比按 id / revision 猜一个顺序更诚实，下一次读取会把两行都读回来。
 */
export function publishReviewSchedule(schedule: ReviewSchedule): void {
  const sessionId = schedule.sessionId
  if (!sessionId) return
  const current = published.get(sessionId)
  if (current) {
    const currentAt = scheduleWrittenAt(current)
    const nextAt = scheduleWrittenAt(schedule)
    if (currentAt === null || nextAt === null || currentAt >= nextAt) return
  }
  const next = new Map(published)
  next.set(sessionId, schedule)
  emit(next)
}

/**
 * 已知可发布事实（只读视图，给测试与调试用；界面不直接读它）。
 */
export function getPublishedSchedules(): PublishedSchedules {
  return published
}

/**
 * 把「一次读取」与实际写入的已发布事实合并。
 *
 * 规则（全部只看后端真实字段，不看行 `revision`）：
 *
 * 1. 读取里**已经有**这条已发布的行（按 id）→ 什么都不做：后端已经把它读回来了，
 *    读取就是事实，内存副本不必也不该再插一条。
 * 2. 读取里没有这个会话的任何行（例如读取窗口截断、或写入发生在读取之后）→
 *    补上这条已确认的写入。写入真的提交过，界面不能假装没有。
 * 3. 读取里有这个会话的行，但**没有**这次写入的行：
 *    - 读取里存在比这次写入**更晚**的行（`scheduleWrittenAt` 严格更大）→ 读取胜出，
 *      保持读取结果不动（内存事件不独占真相）；
 *    - 否则这次写入更新 → **替换该会话的整组行**，而不只是 `findIndex` 命中的第一条。
 *      后端 `list_schedules` 按 `(due_at IS NULL), due_at, created_at DESC, id` 排序，
 *      同一会话多行时第一条是**最早到期**那行，不是最新写入那行；只换第一条会留下
 *      旧日期被当成「下一次」。
 *
 * 时间戳相同（秒级精度下两次写入落在同一秒）时读取胜出：读取是对服务端的一次观测，
 * 一个读不出先后的内存副本不该盖住它。
 */
export function mergePublishedSchedules(
  read: ReviewSchedule[],
  publishedSchedules: PublishedSchedules,
): ReviewSchedule[] {
  if (publishedSchedules.size === 0) return read
  let merged = [...read]
  for (const [sessionId, schedule] of publishedSchedules) {
    const group = merged.filter((item) => item.sessionId === sessionId)
    if (group.length === 0) {
      merged = [...merged, schedule]
      continue
    }
    if (group.some((item) => item.id === schedule.id)) continue

    const nextAt = scheduleWrittenAt(schedule)
    const readAt = group.reduce<number | null>((newest, item) => {
      const value = scheduleWrittenAt(item)
      if (value === null) return newest
      return newest === null || value > newest ? value : newest
    }, null)
    if (nextAt === null) continue
    if (readAt !== null && readAt >= nextAt) continue

    // 整组替换：旧行仍留在 append-only 表里，但已被这次更新的排期取代。
    const firstIndex = merged.findIndex((item) => item.sessionId === sessionId)
    const rest = merged.filter((item) => item.sessionId !== sessionId)
    rest.splice(Math.min(firstIndex, rest.length), 0, schedule)
    merged = rest
  }
  return merged
}

/** 订阅「排期已变」。`getSnapshot` 只在真的发布时换引用，不会每次渲染都新建对象。 */
export function usePublishedSchedules(): PublishedSchedules {
  return useSyncExternalStore(subscribePublishedSchedules, getPublishedSnapshot)
}

/**
 * 页面唯一可用的排期列表 = 本次读取 + 已发布事实。
 * 所有展示该会话排期的地方都从这里取值，不各自维护一份。
 */
export function useResolvedSchedules(read: ReviewSchedule[]): ReviewSchedule[] {
  const publishedSchedules = usePublishedSchedules()
  return useMemo(
    () => mergePublishedSchedules(read, publishedSchedules),
    [read, publishedSchedules],
  )
}
