import { useEffect, useRef, useState } from 'react'
import { ArrowRight, MessageSquareText, RefreshCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession } from '@/lib/agent/session-store'
import {
  TERMINAL_RUN_STATES,
  type CoachRecommendation,
} from '@/lib/clients/agent'
import {
  acceptCoachRecommendation,
  StudyThreadApiError,
} from '@/lib/clients/study-threads'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

type RecommendationFeedback = {
  kind: 'info' | 'error'
  reason: string | null
  message: string
}

function actionLabel(
  rec: CoachRecommendation,
  accepting: boolean,
): string {
  if (rec.status === 'expired') return '建议已过期'
  if (rec.kind === 'practice_question') {
    if (accepting) return '正在打开练习…'
    return rec.status === 'accepted' ? '打开建议练习' : '做一道针对练习'
  }
  if (accepting) return '正在发送…'
  return rec.status === 'accepted' ? '已发起这一步解释' : '继续这一步解释'
}

function recommendationReasonMessage(reason: StudyThreadApiError): {
  reasonKey: string | null
  message: string
} {
  if (reason.code === 'REVISION_CONFLICT') {
    if (reason.reason === 'active_challenge_conflict') {
      return {
        reasonKey: 'active_challenge_conflict',
        message: '当前线程还有一道未完成的正式练习，请先处理当前题后再打开建议练习。',
      }
    }
    if (reason.reason === 'recommendation_expired') {
      return {
        reasonKey: 'recommendation_expired',
        message: '线程已有新变化，这条建议已过期，请刷新当前线程。',
      }
    }
    if (reason.reason === 'thread_revision_stale') {
      return {
        reasonKey: 'thread_revision_stale',
        message: '学习线程版本已变化，请先刷新当前线程后再试。',
      }
    }
    return {
      reasonKey: reason.reason,
      message: reason.message || '当前线程状态已变化，请刷新后再试。',
    }
  }
  if (reason.code === 'RESOURCE_NOT_FOUND') {
    return {
      reasonKey: reason.reason ?? 'not_found',
      message: '找不到这条建议或对应的学习线程，请刷新后再试。',
    }
  }
  return {
    reasonKey: reason.reason,
    message: reason.message || '执行建议失败，请稍后重试。',
  }
}

export function CoachRecommendations({
  recommendations,
  routeThreadId,
}: {
  recommendations: readonly CoachRecommendation[]
  routeThreadId: string | null
}) {
  const [acceptingIds, setAcceptingIds] = useState<string[]>([])
  const [feedbackById, setFeedbackById] = useState<Record<string, RecommendationFeedback>>({})
  const [refreshing, setRefreshing] = useState(false)
  const inFlightRef = useRef(new Set<string>())
  const routeThreadIdRef = useRef(routeThreadId)

  useEffect(() => {
    routeThreadIdRef.current = routeThreadId
  }, [routeThreadId])

  if (recommendations.length === 0) return null

  function setFeedback(id: string, next: RecommendationFeedback | null) {
    setFeedbackById((current) => {
      if (!next) {
        if (!(id in current)) return current
        const copy = { ...current }
        delete copy[id]
        return copy
      }
      return { ...current, [id]: next }
    })
  }

  function isStillOnSourceThread(sourceThreadId: string, activeRouteThreadId: string | null): boolean {
    const bridge = threadWorkbenchBridge.getSnapshot()
    const session = agentSession.getSnapshot()
    return (
      bridge.threadId === sourceThreadId &&
      session.context.selection.studyThreadId === sourceThreadId &&
      (activeRouteThreadId === null || activeRouteThreadId === sourceThreadId)
    )
  }

  async function handleRefreshThread(sourceThreadId: string, recommendationId: string) {
    if (refreshing) return
    setRefreshing(true)
    try {
      const bridge = threadWorkbenchBridge.getSnapshot()
      if (bridge.threadId === sourceThreadId && bridge.onRefreshBundle) {
        await bridge.onRefreshBundle()
      }
      await agentSession.refreshTranscript()
      setFeedback(recommendationId, null)
    } finally {
      setRefreshing(false)
    }
  }

  async function handleAccept(rec: CoachRecommendation) {
    if (rec.status === 'expired') return
    if (rec.kind === 'explain_step' && rec.status === 'accepted') return
    if (inFlightRef.current.has(rec.recommendationId)) return

    if (rec.kind === 'explain_step') {
      const snap = agentSession.getSnapshot()
      const coachBusy =
        snap.sending || (snap.run !== null && !TERMINAL_RUN_STATES.has(snap.run.state))
      if (coachBusy) {
        setFeedback(rec.recommendationId, {
          kind: 'error',
          reason: 'conversation_busy',
          message: '教练正在回复上一条，请等待完成或先停止后再继续这一步解释。',
        })
        return
      }
    }

    inFlightRef.current.add(rec.recommendationId)
    setAcceptingIds((current) =>
      current.includes(rec.recommendationId) ? current : [...current, rec.recommendationId],
    )
    setFeedback(rec.recommendationId, null)

    try {
      const result = await acceptCoachRecommendation(rec.threadId, rec.recommendationId, {
        expectedThreadRevision: rec.threadRevision,
      })

      if (result.target.kind === 'challenge') {
        agentSession.updateRecommendationStatus(rec.recommendationId, 'accepted')
        if (isStillOnSourceThread(rec.threadId, routeThreadIdRef.current)) {
          threadWorkbenchBridge.openAcceptedChallenge(rec.threadId, result.target.challengeId)
          await threadWorkbenchBridge.getSnapshot().onRefreshBundle?.()
          setFeedback(rec.recommendationId, {
            kind: 'info',
            reason: result.status,
            message:
              result.status === 'already_applied'
                ? '已回到这条建议对应的正式练习。'
                : '已在中央打开针对练习。',
          })
        } else {
          setFeedback(rec.recommendationId, {
            kind: 'info',
            reason: 'background_thread',
            message: '已为来源线程准备好这道练习，切回原线程即可作答，未打断当前视图。',
          })
        }
        return
      }

      const snap = agentSession.getSnapshot()
      const coachBusy =
        snap.sending || (snap.run !== null && !TERMINAL_RUN_STATES.has(snap.run.state))
      if (coachBusy) {
        setFeedback(rec.recommendationId, {
          kind: 'error',
          reason: 'conversation_busy',
          message: '教练正在回复上一条，请等待完成或先停止后再继续这一步解释。',
        })
        return
      }

      const sent = await agentSession.send(result.target.prompt)
      if (!sent) {
        setFeedback(rec.recommendationId, {
          kind: 'error',
          reason: 'send_failed',
          message: agentSession.getSnapshot().error || '发起这一步解释失败，请稍后重试。',
        })
        return
      }
      agentSession.updateRecommendationStatus(rec.recommendationId, 'accepted')
    } catch (reason) {
      if (reason instanceof StudyThreadApiError) {
        const mapped = recommendationReasonMessage(reason)
        if (mapped.reasonKey === 'recommendation_expired') {
          agentSession.updateRecommendationStatus(rec.recommendationId, 'expired')
        }
        setFeedback(rec.recommendationId, {
          kind: 'error',
          reason: mapped.reasonKey,
          message: mapped.message,
        })
      } else {
        setFeedback(rec.recommendationId, {
          kind: 'error',
          reason: null,
          message:
            reason instanceof Error && reason.message ? reason.message : '接受建议失败，请稍后重试。',
        })
      }
    } finally {
      inFlightRef.current.delete(rec.recommendationId)
      setAcceptingIds((current) => current.filter((id) => id !== rec.recommendationId))
    }
  }

  return (
    <div className="space-y-2 pt-1" data-testid="coach-recommendations">
      {recommendations.map((rec) => {
        const accepting = acceptingIds.includes(rec.recommendationId)
        const feedback = feedbackById[rec.recommendationId]
        const disabled =
          accepting ||
          rec.status === 'expired' ||
          (rec.kind === 'explain_step' && rec.status === 'accepted')
        const canOpenActiveChallenge =
          feedback?.reason === 'active_challenge_conflict' &&
          isStillOnSourceThread(rec.threadId, routeThreadId)
        const needsRefresh =
          feedback?.reason === 'recommendation_expired' ||
          feedback?.reason === 'thread_revision_stale'

        return (
          <div
            key={rec.recommendationId}
            data-testid={`coach-recommendation-${rec.recommendationId}`}
            data-recommendation-kind={rec.kind}
            data-recommendation-status={rec.status}
            className="space-y-2 rounded-card border border-[var(--brand-border)] bg-[var(--brand-blue-soft)] p-3 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="font-semibold text-[var(--ink)]">{rec.title}</p>
              {rec.status === 'accepted' ? (
                <span className="rounded-control bg-[var(--panel-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--secondary)]">
                  已采纳
                </span>
              ) : rec.status === 'expired' ? (
                <span className="rounded-control bg-[var(--panel-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--secondary)]">
                  已过期
                </span>
              ) : null}
            </div>
            {rec.reason ? (
              <p className="leading-relaxed text-[var(--secondary)]">{rec.reason}</p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant={rec.status === 'accepted' ? 'secondary' : 'primary'}
                data-testid={`coach-recommendation-accept-${rec.recommendationId}`}
                disabled={disabled}
                onClick={() => void handleAccept(rec)}
                className="h-8 min-h-0 px-3 text-xs"
              >
                <Icon
                  icon={rec.kind === 'practice_question' ? ArrowRight : MessageSquareText}
                  className="h-4 w-4"
                />
                {actionLabel(rec, accepting)}
              </Button>
            </div>
            {feedback ? (
              <div
                role={feedback.kind === 'error' ? 'alert' : 'status'}
                data-testid={`coach-recommendation-feedback-${rec.recommendationId}`}
                data-feedback-reason={feedback.reason ?? undefined}
                className={
                  feedback.kind === 'error'
                    ? 'space-y-1.5 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] p-2 text-[var(--error-text)]'
                    : 'text-[var(--secondary)]'
                }
              >
                <p className="leading-relaxed">{feedback.message}</p>
                {canOpenActiveChallenge || needsRefresh ? (
                  <div className="flex flex-wrap gap-2">
                    {canOpenActiveChallenge ? (
                      <Button
                        type="button"
                        variant="secondary"
                        data-testid={`coach-recommendation-view-active-${rec.recommendationId}`}
                        onClick={() =>
                          threadWorkbenchBridge.switchTab(rec.threadId, 'challenge', {
                            recordPrevious: true,
                          })
                        }
                        className="h-7 min-h-0 px-2.5 text-xs"
                      >
                        查看当前练习
                      </Button>
                    ) : null}
                    {needsRefresh ? (
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={refreshing}
                        data-testid={`coach-recommendation-refresh-${rec.recommendationId}`}
                        onClick={() => void handleRefreshThread(rec.threadId, rec.recommendationId)}
                        className="h-7 min-h-0 px-2.5 text-xs"
                      >
                        <Icon icon={RefreshCw} className="h-3.5 w-3.5" />
                        {refreshing ? '刷新中…' : '刷新当前线程'}
                      </Button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}
