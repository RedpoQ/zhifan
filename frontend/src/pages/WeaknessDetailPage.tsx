import { useEffect, useState } from 'react'
import { ArrowLeft, Loader2 } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { saveCurrentDocumentId } from '@/lib/document-session'
import { getReviewTasks, getWeaknessDetail } from '@/lib/api'
import type { ReviewTaskResponse, ReviewTaskStatus, WeaknessItemResponse } from '@/lib/api-types'

// Copy for the historical review-task panel. Kept page-local: it is prose
// written for this detail view, not the queue's short status label.
//
// R1-005 phase 1 froze the weakness queue: these labels describe what the row
// *was*, never an action a learner can still take.
const TASK_STATUS_LABELS: Record<ReviewTaskStatus, string> = {
  pending: '历史记录：曾待回看',
  in_progress: '历史记录：曾处于回看中',
  awaiting_validation: '历史记录：曾等待再次验证',
  validated: '历史记录：本轮验证曾通过（不等于永久掌握）',
}

const TASK_STATUS_EXPLANATIONS: Record<ReviewTaskStatus, string> = {
  pending: '这条历史任务已停止推进，不会再引导你重新验证。',
  in_progress: '这条历史任务已停止推进，不会再引导你重新验证。',
  awaiting_validation: '这条历史任务停在等待验证，已停止推进。',
  validated: '这条历史任务的验证结果原样保留，但不代表掌握。',
}

// Most weaknesses never had a task; that is now the normal shape, not a gap.
const NO_TASK_STATUS_LABEL = '没有历史复习任务'
const NO_TASK_STATUS_EXPLANATION = '弱点不再排队生成回看任务，因此没有历史任务是正常状态。'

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
      <div className="flex h-64 items-center justify-center" data-weakness-detail-status="loading">
        <Loader2 className="h-6 w-6 motion-safe:animate-spin text-[var(--primary)]" />
        <span className="ml-3 text-sm text-[var(--secondary)]">
          正在加载复习详情...
        </span>
      </div>
    )
  }

  if (error || !item) {
    return (
      <div className="space-y-6" data-weakness-detail-status="error">
        <section className={`${SURFACE_SECTION} px-6 py-6`}>
          <Button asChild variant="secondary" className="gap-2">
            <Link to="/weakness">
              <ArrowLeft className="h-4 w-4" />
              返回弱点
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
    <div className="space-y-6" data-weakness-detail-status="ready">
      <section className={`${SURFACE_SECTION} px-6 py-6`}>
        <Button asChild variant="secondary" className="gap-2">
          <Link to={backTo}>
            <ArrowLeft className="h-4 w-4" />
            返回弱点
          </Link>
        </Button>
        <p className="mt-5 text-sm font-medium text-[var(--primary-dark)]">弱点详情</p>
        <h1 className="mt-2 text-3xl font-semibold text-[var(--ink)]">
          {item.concept || '未掌握内容'}
        </h1>
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">
          {item.missingPoint}
        </p>
      </section>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="space-y-6">
          <article className={`${SURFACE_SECTION} p-6`}>
            <p className="text-base font-semibold text-[var(--ink)]">遗漏点</p>
            <p
              className="mt-4 rounded-card border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5 text-sm leading-7 text-[var(--error-text)]"
              data-weakness-missing-point-status={item.missingPoint ? 'present' : 'empty'}
            >
              {item.missingPoint || '暂无遗漏点记录'}
            </p>
          </article>

          <article className={`${SURFACE_SECTION} p-6`}>
            <p className="text-base font-semibold text-[var(--ink)]">错误原因</p>
            <p
              className="mt-4 text-sm leading-7 text-[var(--secondary)]"
              data-weakness-error-reason-status={item.errorReason ? 'present' : 'empty'}
            >
              {item.errorReason || '暂无错误原因记录'}
            </p>
          </article>
        </section>

        <section className="space-y-6">
          <article className={`${SURFACE_SECTION} p-6`}>
            <p className="text-base font-semibold text-[var(--ink)]">历史复习任务（已停止推进）</p>
            <div
              className="mt-4 rounded-card border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-4 text-sm leading-7 text-[var(--primary-dark)]"
              data-task-status={reviewTask?.status ?? 'none'}
              aria-live="polite"
            >
              {taskStatusLabel}
            </div>
            <p
              className="mt-3 text-xs leading-6 text-[var(--secondary)]"
              data-task-status-explanation={reviewTask?.status ?? 'none'}
            >
              {taskStatusExplanation}
            </p>
          </article>

          {item.sourceRefs.length > 0 && (
            <article className={`${SURFACE_SECTION} p-6`}>
              <p className="text-base font-semibold text-[var(--ink)]">原文依据</p>
              <div className="mt-4 space-y-4">
                {item.sourceRefs.map((source, index) => (
                  <div
                    key={`${source.page}-${index}`}
                    className={`${SURFACE_BLOCK} px-4 py-4`}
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
