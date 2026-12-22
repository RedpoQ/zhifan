import { generateLearningUnits, getLearningUnits } from '@/lib/api'
import type { LearningUnitResponse } from '@/lib/api-types'
import { findOrCreateUnitThread } from '@/lib/study-thread/open-unit-thread'

/**
 * 阅读位置的显式学习动作（Issue #1185）。
 *
 * 阅读不以组织教学为前提（#387），所以未组织资料只能读资料自己的区间；「在此处学习」
 * 是用户主动点的**一次**显式写入：先经既有 `generateLearningUnits` 组织当前资料
 * （确定性路径，不调用模型），再从组织结果里找回当前章节对应的单元，最后走既有的
 * `findOrCreateUnitThread`（复用裁决在服务端同一写事务内，这里不先列后建）。
 *
 * 组织没成功就不打开线程，也不拿无来源线程顶替（`study_thread_scope` 的资料分支
 * 要求 documentId + learningUnitId）。
 */
export class LearnHereError extends Error {}

/**
 * 当前章节对应的学习单元。
 *
 * 章节身份由服务端组织结果给出：`sectionKey` 是该单元第一个锚点所在的标题路径，
 * 所有者是 `teaching_organization.anchor_section`（标题路径的所有者是 `chunks.section`）。
 * 前端不按 chunk 自己再算一遍章节归属；对不上就是「这一章还没有对应单元」。
 */
export function unitForSection(
  units: readonly LearningUnitResponse[],
  sectionKey: string,
): LearningUnitResponse | null {
  return units.find((unit) => unit.sectionKey === sectionKey) ?? null
}

export type SectionLearnHereInput = {
  documentId: string
  /** 大纲给出的区间锚点，就是当前阅读页的 `?section=`。 */
  sectionKey: string
}

/** 未组织资料：组织一次，落到当前章节那个单元的学习线程。 */
export async function learnHereFromSection(
  input: SectionLearnHereInput,
  signal: AbortSignal,
): Promise<string> {
  const organized = await generateLearningUnits(input.documentId)
  const unit = unitForSection(organized.units, input.sectionKey)
  if (!unit) {
    throw new LearnHereError(
      '资料已经组织，但没有生成这一章对应的学习单元。可以继续阅读原文，或回到学习地图查看章节。',
    )
  }
  return findOrCreateUnitThread(unit, signal)
}

export type UnitLearnHereInput = {
  documentId: string
  unitId: string
}

/** 已组织资料：直接复用该单元已有的线程，不再组织一次。 */
export async function learnHereInUnit(
  input: UnitLearnHereInput,
  signal: AbortSignal,
): Promise<string> {
  const listing = await getLearningUnits(input.documentId)
  const unit = listing.units.find((item) => item.id === input.unitId)
  if (!unit) {
    throw new LearnHereError(
      '这一章已不在资料的当前结构里。可以继续阅读原文，或回到学习地图重新选择章节。',
    )
  }
  return findOrCreateUnitThread(unit, signal)
}
