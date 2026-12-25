/**
 * 一次 OpenUI 作答的**后端反馈**（判定 / 盲区 / 复习跟进）。
 *
 * 边界：
 * - 这不是证据本身，而是「宿主刚写完的事实」的回执。判定由后端 `answer_service`
 *   得出，前端不复判、不猜正确率，也不把「用了提示」显示成「答错」；
 * - 解码是不可信输入：字段缺失或类型不对只丢该字段（或整体返回 `null`），
 *   绝不抛错让整页崩掉；
 * - 未知的 `kind` / `result` 值降级为 `unknown`，不新增枚举猜测。
 */

export type OpenUIVerdict = 'correct' | 'partial' | 'wrong' | 'unknown'

export type OpenUIJudgement = {
  result: OpenUIVerdict
  /** `app_judged` 表示后端真的按判定合同判过；`not_judged` 表示没有判定依据。 */
  source: 'app_judged' | 'not_judged'
  attemptId: string | null
  weaknessItemId: string | null
  missingPoints: string[]
  errorReason: string
  reason: string | null
}

export type OpenUIBlindSpotKind = 'wrong_answer' | 'hint_dependency' | 'diagnosis_pending'

export type OpenUIBlindSpot = {
  kind: OpenUIBlindSpotKind
  /** 弱点行是否真的写入了。未写入时前端只能显示「待诊断」，不能说已记录。 */
  recorded: boolean
  weaknessItemId: string | null
  missingPoint: string
  errorReason: string
}

export type OpenUIReviewFollowup = {
  sessionId: string
  scheduleId: string | null
  /** 没有调度模型时恒为 `null`，表示「未指定日期」，不是「最差」。 */
  dueAt: string | null
  state: string | null
  reasons: string[]
  scopeKind: string
}

export type OpenUIPracticeFeedback = {
  observationId: string | null
  judgement: OpenUIJudgement
  blindSpot: OpenUIBlindSpot | null
  review: OpenUIReviewFollowup | null
  /** 后端明确说明「没有发生什么」（例如未绑定题目、复习排期未建立）。 */
  notes: string[]
  /**
   * 这道题**算不算复习**。后端说的是题型的性质，不是这次结果：
   * `not_counted` 表示这是一道开放讨论题（或同类），作答不会被判定，也永不排入复习；
   * 缺字段时按 `scheduled` 处理（旧后端的回答没有这个字段，但也从未这样声明过不计入）。
   */
  reviewPolicy: 'scheduled' | 'not_counted'
}

const VERDICTS: readonly OpenUIVerdict[] = ['correct', 'partial', 'wrong', 'unknown']
const BLIND_SPOT_KINDS: readonly OpenUIBlindSpotKind[] = [
  'wrong_answer',
  'hint_dependency',
  'diagnosis_pending',
]

export function decodePracticeFeedback(input: unknown): OpenUIPracticeFeedback | null {
  if (!isRecord(input)) return null

  const judgement = decodeJudgement(input.judgement)
  if (!judgement) return null

  return {
    observationId: optionalText(input.observationId),
    judgement,
    blindSpot: decodeBlindSpot(input.blindSpot),
    review: decodeReview(input.review),
    notes: stringList(input.notes),
    reviewPolicy: input.reviewPolicy === 'not_counted' ? 'not_counted' : 'scheduled',
  }
}

function decodeJudgement(value: unknown): OpenUIJudgement | null {
  if (!isRecord(value)) return null
  const source = value.source === 'app_judged' ? 'app_judged' : 'not_judged'
  return {
    result: verdict(value.result),
    source,
    attemptId: optionalText(value.attemptId),
    weaknessItemId: optionalText(value.weaknessItemId),
    missingPoints: stringList(value.missingPoints),
    errorReason: optionalText(value.errorReason) ?? '',
    reason: optionalText(value.reason),
  }
}

function decodeBlindSpot(value: unknown): OpenUIBlindSpot | null {
  if (!isRecord(value)) return null
  const kind = BLIND_SPOT_KINDS.find((candidate) => candidate === value.kind)
  if (!kind) return null
  return {
    kind,
    recorded: value.recorded === true,
    weaknessItemId: optionalText(value.weaknessItemId),
    missingPoint: optionalText(value.missingPoint) ?? '',
    errorReason: optionalText(value.errorReason) ?? '',
  }
}

function decodeReview(value: unknown): OpenUIReviewFollowup | null {
  if (!isRecord(value)) return null
  const sessionId = optionalText(value.sessionId)
  // 没有会话标识就没有可跳转的复习入口：这条跟进不显示，而不是给一个死链接。
  if (!sessionId) return null
  return {
    sessionId,
    scheduleId: optionalText(value.scheduleId),
    dueAt: optionalText(value.dueAt),
    state: optionalText(value.state),
    reasons: stringList(value.reasons),
    scopeKind: optionalText(value.scopeKind) ?? 'concept',
  }
}

function verdict(value: unknown): OpenUIVerdict {
  return VERDICTS.find((candidate) => candidate === value) ?? 'unknown'
}

function optionalText(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const text = value.trim()
  return text.length > 0 ? text : null
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string')
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
