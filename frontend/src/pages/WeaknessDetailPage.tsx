import { useEffect, useState } from 'react'
import { ArrowLeft, Loader2 } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { saveCurrentDocumentId } from '@/lib/document-session'
import { getReviewTasks, getWeaknessDetail } from '@/lib/api'
import type { ReviewTaskResponse, ReviewTaskStatus, WeaknessItemResponse } from '@/lib/api-types'

// Copy for the review-task panel. Kept page-local: it is prose written for this
// detail view, not the queue's short status label.
const TASK_STATUS_LABELS: Record<ReviewTaskStatus, string> = {
  pending: '待开始回看关联学习单元',
  in_progress: '正在回看关联学习单元',
  awaiting_validation: '复习动作已完成，等待再次验证',
  validated: '本轮验证通过（不等于永久掌握）',
}

const TASK_STATUS_EXPLANATIONS: Record<ReviewTaskStatus, string> = {
  pending: '开始并完成回看后，系统会引导你重新回答关联问题进行验证。',
  in_progress: '完成当前回看后，系统会引导你重新回答关联问题进行验证。',
  awaiting_validation: '复习动作已经完成，下一步是重新回答关联问题以完成本轮验证。',
  validated: '本轮验证已经通过；这不等于永久掌握，但当前不再处于“尚未验证”状态。',
}

// The item can exist without any review task yet.
const NO_TASK_STATUS_LABEL = '薄弱点仍待验证'
const NO_TASK_STATUS_EXPLANATION = '尚未找到可用的复习任务，因此当前薄弱点尚未进入验证流程。'

export function WeaknessDetailPage() {
  const params = useParams()
  const weaknessId = params.id ?? ''

  const [item, setItem] = useState<WeaknessItemResponse | null>(null)
  const [reviewTask, setReviewTask] = useState<ReviewTaskResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false

    async function loadDetail() {
      setLoading(true)
      setError(null)
      try {
        const data = await getWeaknessDetail(weaknessId)
        const taskList = data.documentId
          ? await getReviewTasks(data.documentId)
          : { tasks: [] }
        if (!cancelled) {
          if (data.documentId) {
            saveCurrentDocumentId(data.documentId)
          }
          setItem(data)
          setReviewTask(
            taskList.tasks.find((task) => task.weaknessItemId === data.id) ?? null,
          )
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载详情失败')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    if (weaknessId) {
      void loadDetail()
    }

    return () => {
      cancelled = true
    }
  }, [weaknessId])

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载复习详情...
        </span>
      </div>
    )
  }

  if (error || !item) {
    return (
      <div className="space-y-6">
        <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
          <Button asChild variant="secondary" className="gap-2">
            <Link to="/weakness">
              <ArrowLeft className="h-4 w-4" />
              返回复习队列
            </Link>
          </Button>
          <p className="mt-5 text-sm text-[var(--error-text)]">
            {error || '未掌握点不存在'}
          </p>
        </section>
      </div>
    )
  }

  const backTo = item.documentId ? `/weakness/document/${item.documentId}` : '/weakness'
  // The ladders this replaces ended in an unconditional fallback, so a status
  // outside the union still rendered the no-task copy instead of nothing.
  const taskStatusLabel = reviewTask
    ? TASK_STATUS_LABELS[reviewTask.status] ?? NO_TASK_STATUS_LABEL
    : NO_TASK_STATUS_LABEL
  const taskStatusExplanation = reviewTask
    ? TASK_STATUS_EXPLANATIONS[reviewTask.status] ?? NO_TASK_STATUS_EXPLANATION
    : NO_TASK_STATUS_EXPLANATION

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <Button asChild variant="secondary" className="gap-2">
          <Link to={backTo}>
            <ArrowLeft className="h-4 w-4" />
            返回复习队列
          </Link>
        </Button>
        <p className="mt-5 text-sm font-medium text-[var(--primary-dark)]">复习详情</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">
          {item.concept || '未掌握内容'}
        </h1>
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">
          {item.missingPoint}
        </p>
      </section>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="space-y-6">
          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">遗漏点</p>
            <p className="mt-4 rounded-[22px] border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5 text-sm leading-7 text-[var(--error-text)]">
              {item.missingPoint || '暂无遗漏点记录'}
            </p>
          </article>

          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">错误原因</p>
            <p className="mt-4 text-sm leading-7 text-[var(--secondary)]">
              {item.errorReason || '暂无错误原因记录'}
            </p>
          </article>
        </section>

        <section className="space-y-6">
          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">复习任务状态</p>
            <div className="mt-4 rounded-[18px] border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-4 text-sm leading-7 text-[var(--primary-dark)]">
              {taskStatusLabel}
            </div>
            <p className="mt-3 text-xs leading-6 text-[var(--secondary)]">
              {taskStatusExplanation}
            </p>
          </article>

          {item.sourceRefs.length > 0 && (
            <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
              <p className="text-base font-semibold text-[var(--ink)]">原文依据</p>
              <div className="mt-4 space-y-4">
                {item.sourceRefs.map((source, index) => (
                  <div
                    key={`${source.page}-${index}`}
                    className="rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
                  >
                    <p className="text-sm font-medium text-[var(--primary-dark)]">
                      第 {source.page} 页
                    </p>
                    <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">
                      {source.excerpt}
                    </p>
                  </div>
                ))}
              </div>
            </article>
          )}
        </section>
      </div>
    </div>
  )
}
