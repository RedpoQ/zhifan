import { useState } from 'react'
import { Cpu, RefreshCw } from 'lucide-react'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession, type CoachReviewErrorKind } from '@/lib/agent/session-store'
import { setAgentOpen } from '@/lib/chrome/layout-preferences'
import type { CoachReviewBasis, CoachReviewSubmissionRef } from '@/lib/clients/agent'

export type CoachReviewActionProps = {
  threadId: string
  threadRevision: number
  submissionRef: CoachReviewSubmissionRef
  pendingJudgement?: boolean
  disabled?: boolean
  onRefreshThread?: () => Promise<void> | void
}

type ReviewInlineError = {
  key: string
  kind: CoachReviewErrorKind
  message: string
  reason: string | null
}

type ReviewStartedNote = {
  key: string
  /** `null`：服务端给的基准超出本客户端已知的三值，不说具体哪一种。 */
  basis: CoachReviewBasis | null
}

/**
 * 非「已判定」基准的完成文案。`Record` 的键是排除后的联合类型，所以后端再加
 * 一个基准时这里会编译失败，而不是悄悄落到默认文案。
 */
const STARTED_BASIS_NOTES: Record<
  Exclude<CoachReviewBasis, 'judged'>,
  string
> = {
  pending_judgement: '已交给右侧教练分析：当前只有作答观察记录，结果仍标记为待判断。',
  not_judged_by_design:
    '已交给右侧教练分析：这是一道开放讨论题，本来就不判定，也不计入复习。',
}

/**
 * 「已发起点评」的说明：一个基准对应一句可核对的话。
 *
 * `switch` 列出三个基准与 `null`，`never` 守门：后端再加基准时这里编译失败，
 * 不会默默拿「待判断」或「已判定」文案乱适配。
 */
function startedBasisNote(basis: CoachReviewBasis | null): string {
  switch (basis) {
    case 'pending_judgement':
    case 'not_judged_by_design':
      return STARTED_BASIS_NOTES[basis]
    case 'judged':
    case null:
      // 已判定，或服务端给的基准本客户端还读不懂（`null`）：不说具体哪一种。
      return '已交给右侧教练点评，回复完成后会在右栏给出下一步建议。'
    default: {
      const exhaustive: never = basis
      return exhaustive
    }
  }
}

function submissionIdentity(threadId: string, ref: CoachReviewSubmissionRef): string {
  if (ref.kind === 'practice_pack_item') {
    return `practice:${threadId}:${ref.itemId}`
  }
  return `openui:${threadId}:${ref.artifactId}:${ref.observationId}`
}

/**
 * 「请教练看这次作答」的唯一入口：题包和 OpenUI 共用。
 *
 * 点击后打开右侧教练栏，向 `/api/agent/coach-reviews` 发起一次绑定当前线程的
 * 点评 run；原题、作答与判定保留在中央，任何忙碌或未配置错误都在原题旁提示并保留重试。
 */
export function CoachReviewAction({
  threadId,
  threadRevision,
  submissionRef,
  pendingJudgement = false,
  disabled = false,
  onRefreshThread,
}: CoachReviewActionProps) {
  const [submitting, setSubmitting] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [inlineError, setInlineError] = useState<ReviewInlineError | null>(null)
  const [started, setStarted] = useState<ReviewStartedNote | null>(null)

  const key = submissionIdentity(threadId, submissionRef)
  const activeError = inlineError?.key === key ? inlineError : null
  const activeStarted = started?.key === key ? started : null

  async function handleRequestReview() {
    if (disabled || submitting) return
    setAgentOpen(true)
    setSubmitting(true)
    setInlineError(null)
    try {
      const result = await agentSession.startCoachReview({
        threadId,
        threadRevision,
        submissionRef,
      })
      if (result.ok) {
        setStarted({ key, basis: result.reviewBasis })
        return
      }
      setStarted(null)
      setInlineError({
        key,
        kind: result.kind,
        message: result.message,
        reason: result.reason,
      })
    } finally {
      setSubmitting(false)
    }
  }

  async function handleRefreshThread() {
    if (disabled || !onRefreshThread || refreshing) return
    setRefreshing(true)
    try {
      await onRefreshThread()
      setInlineError(null)
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <div className="space-y-2 pt-1" data-testid="coach-review-action">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="secondary"
          data-testid="coach-review-trigger"
          disabled={disabled || submitting}
          onClick={() => void handleRequestReview()}
          className="h-8 min-h-0 px-3 text-xs"
        >
          <Icon icon={Cpu} className="h-4 w-4" />
          {submitting ? '正在请教练点评…' : '请教练看这次作答'}
        </Button>
        {pendingJudgement && !activeStarted && !activeError ? (
          <span className="text-xs text-[var(--secondary)]">
            将只基于已保存的作答与提示记录分析
          </span>
        ) : null}
      </div>

      {activeStarted ? (
        <p
          role="status"
          data-testid="coach-review-started"
          className="text-xs leading-relaxed text-[var(--secondary)]"
        >
          {startedBasisNote(activeStarted.basis)}
        </p>
      ) : null}

      {activeError ? (
        <div
          role="alert"
          data-testid="coach-review-error"
          data-error-kind={activeError.kind}
          className="space-y-2 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] p-2.5 text-xs text-[var(--error-text)]"
        >
          {activeError.kind === 'model_not_configured' ? (
            <ModelGuidance reason={activeError.reason} heading={false} className="space-y-2" />
          ) : (
            <p className="leading-relaxed">{activeError.message}</p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {activeError.kind === 'thread_revision_stale' && onRefreshThread ? (
              <Button
                type="button"
                variant="secondary"
                data-testid="coach-review-refresh"
                disabled={disabled || refreshing}
                onClick={() => void handleRefreshThread()}
                className="h-8 min-h-0 px-3 text-xs"
              >
                <Icon icon={RefreshCw} className="h-4 w-4" />
                {refreshing ? '刷新中…' : '刷新线程'}
              </Button>
            ) : null}
            {activeError.kind !== 'submission_not_in_thread' ? (
              <Button
                type="button"
                variant="secondary"
                data-testid="coach-review-retry"
                disabled={disabled || submitting}
                onClick={() => void handleRequestReview()}
                className="h-8 min-h-0 px-3 text-xs"
              >
                重试
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}
