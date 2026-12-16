/**
 * 复习领域里跨组件共享的**文案唯一所有者**。
 *
 * 这些映射原先只在 `components/review/ReviewView.tsx` 里是本地常量；复习工作区
 * 也要显示同样的自评、反馈来源、结论与建议原因，复制一份就会出现两套措辞
 * （ARCHITECTURE_CONTRACT §5）。所以映射搬到本文件，ReviewView 与工作区都从这里读。
 *
 * 所有文案只描述**已记录的事实**：`completed` 不是「已掌握」，`model_inference`
 * 不是「正确答案」；历史自评来源以响应保存的 sourceType 展示。
 */

import { verdictLabel } from '@/lib/verdict-labels'
import type {
  ReviewFeedbackSource,
  ReviewFeedbackVerdict,
  ReviewScopeKind,
  ReviewSelfAssessment,
  ReviewSessionState,
  ReviewSourceType,
} from '@/lib/clients/review'

export const REVIEW_SESSION_STATE_LABELS: Record<ReviewSessionState, string> = {
  prepared: '已准备',
  active: '进行中',
  completed: '已结束',
  abandoned: '已放弃',
}

export const REVIEW_SELF_ASSESSMENT_LABELS: Record<ReviewSelfAssessment, string> = {
  understood: '记得（自报）',
  partial: '部分记得（自报）',
  unsure: '不确定/还不会（自报）',
}

export const REVIEW_SELF_ASSESSMENT_TEXT: Record<ReviewSelfAssessment, string> = {
  understood: '记得',
  partial: '部分记得',
  unsure: '不确定/还不会',
}

function selfAssessmentSourcePhrase(source: ReviewSourceType): string {
  return source === 'model_inference' ? '模型推断' : '应用记录'
}

export function reviewSelfAssessmentLabel(
  assessment: ReviewSelfAssessment,
  source: ReviewSourceType,
): string {
  const value = REVIEW_SELF_ASSESSMENT_TEXT[assessment]
  if (source === 'user_report') return `我的自评（用户自报）：${value}`
  return `其它来源自评（${selfAssessmentSourcePhrase(source)}）：${value}`
}

/** 卡片标题与 `reviewSelfAssessmentLabel` 的来源措辞保持一致。 */
export function reviewSelfAssessmentHeading(source: ReviewSourceType): string {
  if (source === 'user_report') return '我的自评（仅自我记录，不是判定）'
  return `其它来源自评（${selfAssessmentSourcePhrase(source)}，仅记录，不是判定）`
}

export const REVIEW_FEEDBACK_SOURCE_LABELS: Record<ReviewFeedbackSource, string> = {
  model_inference: '模型反馈',
  user_report: '用户补充',
}

export const REVIEW_FEEDBACK_VERDICT_LABELS: Record<ReviewFeedbackVerdict, string> = {
  correct: verdictLabel('correct'),
  partial: verdictLabel('partial'),
  wrong: verdictLabel('wrong'),
  unknown: verdictLabel('unknown'),
}

export const REVIEW_SCOPE_KIND_LABELS: Record<ReviewScopeKind, string> = {
  concept: '概念',
  note: '笔记',
  resource_section: '资料段落',
  capability: '能力',
  phase: '阶段',
}

/**
 * `/next-suggestion` 的 `reasons` 按已知代码显示原因。
 */
export const SUGGESTION_REASON_LABELS: Record<string, string> = {
  no_explicit_due_date: '还没有明确的检查时间（不会因此被排成最差）',
  explicit_due_at: '已手动指定检查时间',
  teaching_segment_closed: '转教学已经结束',
  unanswered_prompt: '还有题目没有作答',
  hint_was_used: '本次使用过提示',
  self_reported_partial: '自评为「部分记得」',
  self_reported_unsure: '自评为「不确定」',
  session_state_prepared: '会话尚未开始',
  session_state_active: '会话仍在进行',
  session_state_completed: '会话已结束',
  session_state_abandoned: '会话已放弃',
}

export function suggestionReasonLabel(reason: string): string {
  return Object.hasOwn(SUGGESTION_REASON_LABELS, reason)
    ? SUGGESTION_REASON_LABELS[reason]
    : '原因未识别'
}

/** Old persisted schedules did not preserve the assessment's source. */
export function describeScheduleReason(reason: string): string {
  return reason
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part.length > 0)
    .map((part) => {
      if (part === 'self_reported_partial') return '记录为「部分记得」（来源未核验）'
      if (part === 'self_reported_unsure') return '记录为「不确定」（来源未核验）'
      return suggestionReasonLabel(part)
    })
    .join('；')
}
