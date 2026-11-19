/**
 * 「本次复习记录（Review Evidence）」四格。
 *
 * 四格只写**已经记下来的事实**：用了几次提示、作答了几次且自评是什么、后端给出
 * 的下次复习日期。没有数据就写「尚未…」，不填示例数字，也不出现掌握率、记忆
 * 强度或「巩固中」这类结论（会话的 `mastery` 恒为 `null`）。
 *
 * 下次复习日期只展示**已记录的排期**：`review_session_service._suggestion()` 不会
 * 计算任何日期，`dueAt` 是调用方传入后原样回显，`reasons` 只是事实码。所以这里
 * 不写「算法推荐」——那句话暗示了一个并不存在的排期计算。
 */

import { SURFACE_BLOCK } from '@/components/ui/surface'
import type { ReviewHint, ReviewResponse, ReviewSchedule, ReviewSession } from '@/lib/clients/review'
import type { QuestionShape } from '@/lib/review/question-shape'
import { REVIEW_QUESTION_KIND_LABELS } from '@/lib/review/question-shape'
import { dueDateLabel, scopeLabel } from '@/lib/review/review-facts'
import {
  describeScheduleReason,
  reviewSelfAssessmentLabel,
} from '@/lib/review/review-labels'

type Props = {
  session: ReviewSession
  shape: QuestionShape
  hints: ReviewHint[]
  responses: ReviewResponse[]
  schedule: ReviewSchedule | null
  todayLocalDate: string
}

function latestResponse(responses: ReviewResponse[]): ReviewResponse | null {
  return responses.length > 0 ? responses[responses.length - 1] : null
}

function nextCheckText(
  schedule: ReviewSchedule | null,
  todayLocalDate: string,
): string {
  if (!schedule) return '还没安排下次复习'
  const due = dueDateLabel(schedule.dueAt, todayLocalDate)
  if (!due) {
    const reason = describeScheduleReason(schedule.reason)
    return `已记录一次排期，但没有具体日期${reason ? `（依据：${reason}）` : ''}`
  }
  return `下次复习：${due.date}（${due.relative}）`
}

export function ReviewEvidence({
  session,
  shape,
  hints,
  responses,
  schedule,
  todayLocalDate,
}: Props) {
  const latest = latestResponse(responses)
  const hintDetail =
    hints.length === 0
      ? '未使用提示'
      : `已用提示 ${hints.length} 次`
  const assessment = latest
    ? latest.selfAssessment === null
      ? `已记录 ${responses.length} 次作答 · 未自评`
      : `已记录 ${responses.length} 次作答 · ${reviewSelfAssessmentLabel(
          latest.selfAssessment,
          latest.selfAssessmentSource ?? latest.sourceType,
        )}`
    : '尚未作答'

  return (
    <section
      className={`space-y-3 ${SURFACE_BLOCK} px-4 py-4`}
      data-testid="review-evidence"
      aria-label="本次复习记录"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-[var(--ink)]">本次复习记录（Review Evidence）</h3>
        <p className="text-xs text-[var(--secondary)]">
          只记录已发生的事实；结束一次复习不代表已经掌握。
        </p>
      </div>
      <div className="grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div
          className="rounded-xl border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2"
          data-testid="review-evidence-topic"
        >
          <span className="block text-xs text-[var(--secondary)]">复习知识点与题型</span>
          <span className="mt-1 block break-words font-medium text-[var(--ink)]">
            {scopeLabel(session)}（{REVIEW_QUESTION_KIND_LABELS[shape.kind]}）
          </span>
        </div>
        <div
          className="rounded-xl border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2"
          data-testid="review-evidence-hints"
        >
          <span className="block text-xs text-[var(--secondary)]">提示使用情况</span>
          <span className="mt-1 block font-medium text-[var(--ink)]">{hintDetail}</span>
        </div>
        <div
          className="rounded-xl border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2"
          data-testid="review-evidence-state"
        >
          <span className="block text-xs text-[var(--secondary)]">记忆评估状态</span>
          <span className="mt-1 block font-medium text-[var(--ink)]">{assessment}</span>
          <span className="mt-1 block text-xs text-[var(--secondary)]">
            {latest === null || latest.selfAssessment === null
              ? '本次没有记录自评'
              : (latest.selfAssessmentSource ?? latest.sourceType) === 'user_report'
                ? '自评是用户自报，不是判定'
                : `记录来源：${latest.selfAssessmentSource ?? latest.sourceType}，不是用户自报`}
          </span>
        </div>
        <div
          className="rounded-xl border border-[var(--border)] bg-[var(--state-hover)] px-3 py-2"
          data-testid="review-evidence-next"
        >
          <span className="block text-xs text-[var(--secondary)]">下次复习安排</span>
          <span className="mt-1 block font-medium text-[var(--ink)]">
            {nextCheckText(schedule, todayLocalDate)}
          </span>
          {schedule ? (
            <span className="mt-1 block text-xs text-[var(--secondary)]">
              这条日期来自已记录的排期（review_schedules），不是系统推算的。
            </span>
          ) : (
            <span className="mt-1 block text-xs text-[var(--secondary)]">
              点页面下方的「明天 / 3 天后 / 7 天后」会写入一条排期记录；日期由你选定。
            </span>
          )}
        </div>
      </div>
    </section>
  )
}
