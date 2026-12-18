/**
 * 练习进度与身份的唯一只读派生（#949）。
 *
 * 首页推荐线程和题包小结共用「已作答 / 总数 / 是否全部作答」这一份口径：
 * 只认服务端回执里的 `submissions[itemId]`，草稿、提示辅助都不是完成。
 * 本模块只做纯派生与按需只读读取，不生成题包、不写库。
 */
import {
  getPracticePack,
  type PracticePack,
  type PracticePackReadResponse,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'

export type PracticePackProgress = {
  totalItems: number
  answeredCount: number
  completed: boolean
  nextUnansweredItemId: string | null
  nextUnansweredIndex: number | null
}

export type PracticePackThreadIdentity = {
  id: string
  sourceRef?: { learningUnitId?: string | null } | null
  objectiveVersionId?: string | null
}

/**
 * 已提交作答按真正未提交 itemId 定位下一题。未提交草稿与提示辅助不改变
 * 「已作答」计数，也不把使用提示说成独立掌握。
 */
export function derivePracticePackProgress(
  pack: PracticePack,
  results: Record<string, SubmitPracticePackItemResult>,
): PracticePackProgress {
  let answeredCount = 0
  let nextUnansweredItemId: string | null = null
  let nextUnansweredIndex: number | null = null
  pack.items.forEach((item, index) => {
    if (results[item.itemId]) {
      answeredCount += 1
      return
    }
    if (nextUnansweredItemId === null) {
      nextUnansweredItemId = item.itemId
      nextUnansweredIndex = index
    }
  })
  const totalItems = pack.items.length
  return {
    totalItems,
    answeredCount,
    completed: totalItems > 0 && answeredCount === totalItems,
    nextUnansweredItemId,
    nextUnansweredIndex,
  }
}

/**
 * 响应必须属于所请求的线程；题包目标（学习单元 / 能力目标版本）与线程已知
 * 身份冲突时也拒绝，避免把别的线程或旧目标的题包贴到当前卡上。
 */
export function packResponseMatchesThread(
  thread: PracticePackThreadIdentity,
  response: PracticePackReadResponse,
): boolean {
  if (!response || response.threadId !== thread.id) return false
  const pack = response.pack
  if (!pack) return true
  const packUnit = pack.unitId ?? response.unitId ?? null
  const packObjective = pack.objectiveVersionId ?? response.objectiveVersionId ?? null
  const threadUnit = thread.sourceRef?.learningUnitId ?? null
  const threadObjective = thread.objectiveVersionId ?? null
  if (packObjective && threadObjective && packObjective !== threadObjective) return false
  if (packObjective && !threadObjective && threadUnit) return false
  if (packUnit && threadUnit && packUnit !== threadUnit) return false
  if (packUnit && threadObjective && !threadUnit) return false
  return true
}

/**
 * 首页只为主推荐线程按需读取一次已有题包（只读 GET，不触发生成）。
 * 任何身份不符、无题包或读取失败都返回 null，由调用方保留普通续学入口。
 */
export async function readPracticePackProgress(
  thread: PracticePackThreadIdentity,
  signal?: AbortSignal,
): Promise<PracticePackProgress | null> {
  const response = await getPracticePack(thread.id, signal)
  if (!packResponseMatchesThread(thread, response)) return null
  if (response.status !== 'ready' || !response.pack) return null
  const progress = derivePracticePackProgress(response.pack, response.submissions ?? {})
  if (progress.totalItems === 0) return null
  return progress
}
