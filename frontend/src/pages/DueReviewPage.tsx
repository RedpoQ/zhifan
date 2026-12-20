/** 今日学习台的一张到期卡：读目标 → 作答 → 反馈，三个互斥相位。 */
import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Info, RotateCw, XCircle } from 'lucide-react'
import { createPortal } from 'react-dom'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { useTopNavSlot } from '@/components/layout/TopNavSlotContext'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { SURFACE_GROUP } from '@/components/ui/surface'
import { CARD_TITLE } from '@/components/ui/typography'
import { createDueRecall, submitAnswer } from '@/lib/api'
import type { AnswerSubmitResponse } from '@/lib/api-types'
import {
  generateDueReviewVariant,
  getDueReviewTarget,
  getTodayReviews,
  type DueReviewSelectionReason,
  type DueReviewTarget,
} from '@/lib/clients/release'
import { listReviewSessions, listTodayChecks } from '@/lib/clients/review'
import { listStudyThreads } from '@/lib/clients/study-threads'
import { isEvidenceRecoveryV1Enabled } from '@/lib/evidence-recovery-flag'
import { hasPublishedOtherReviewCount, publishReviewCount } from '@/lib/chrome/palette-recent-cache'
import { REVIEW_FEEDBACK_VERDICT_LABELS } from '@/lib/review/review-labels'
import {
  TODAY_CHECK_FETCH_LIMIT,
  TODAY_REVIEW_PREVIEW_LIMIT,
  TODAY_REVIEW_STATES,
  TODAY_SESSION_FETCH_LIMIT,
  buildTodayReviewQueue,
  type TodayReviewQueue,
} from '@/lib/review/today-queue'
import { dueReviewPath, pageTitleForPath, studyThreadPath } from '@/lib/routes'
import { notifyUnitReleaseChanged } from '@/lib/study-thread/release-badge'

const TODAY_REVIEW_LIMIT = TODAY_REVIEW_PREVIEW_LIMIT
const REVIEW_SURFACE = `${SURFACE_GROUP} p-5 sm:p-6`
type ReviewProgress = { current: number; total: number }

const ANSWER_FIELD_CLASS =
  'block w-full min-h-32 rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] px-4 py-4 text-sm shadow-card leading-6 text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

const SELECTION_LABELS: Record<DueReviewSelectionReason, string> = {
  unseen: '未见过的题',
  retry: '补做未通过的题',
  redo: '重做已有题（不视为新情景）',
  transfer: '换境题',
}

const VERDICT_TONE: Record<
  AnswerSubmitResponse['result'],
  { icon: typeof CheckCircle2; className: string }
> = {
  correct: {
    icon: CheckCircle2,
    className: 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]',
  },
  partial: {
    icon: AlertTriangle,
    className: 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]',
  },
  wrong: {
    icon: XCircle,
    className: 'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]',
  },
  unknown: {
    icon: Info,
    className: 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--ink)]',
  },
}

type Preparation = 'variant' | 'recall'

type Phase =
  | { status: 'loading' }
  | {
      status: 'answering'
      target: DueReviewTarget
      draft: string
      error: string | null
    }
  | {
      status: 'submitting'
      target: DueReviewTarget
      draft: string
    }
  | { status: 'view_only'; target: DueReviewTarget }
  | { status: 'no_question'; target: DueReviewTarget }
  | {
      status: 'feedback'
      target: DueReviewTarget
      result: AnswerSubmitResponse
    }
  | { status: 'error'; message: string }

function describeError(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `due-review-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function submissionFingerprint(target: DueReviewTarget, answer: string): string {
  return JSON.stringify({
    cardId: target.cardId,
    questionId: target.question?.id ?? null,
    expectedReviewDueAt: target.dueAt,
    answer,
  })
}

type QueueState =
  | { status: 'loading' }
  | {
      status: 'ready'
      queue: TodayReviewQueue
      remainingToday: number
      deferredReason: 'daily_limit' | null
      sourcesSucceeded: boolean
    }
  | { status: 'error' }

/** 作答已经保存。只重读服务端队列与其余待办来源，失败或重试都不重复提交。 */
function ReviewContinuation({ cardId, current }: { cardId: string; current: number }) {
  const [state, setState] = useState<QueueState>({ status: 'loading' })
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([
      getTodayReviews({ limit: TODAY_REVIEW_LIMIT, signal: controller.signal }),
      listTodayChecks({ limit: TODAY_CHECK_FETCH_LIMIT, signal: controller.signal }),
      listReviewSessions({
        states: TODAY_REVIEW_STATES,
        limit: TODAY_SESSION_FETCH_LIMIT,
        signal: controller.signal,
      }),
    ]).then(([dueResult, checkResult, sessionResult]) => {
      if (controller.signal.aborted) return
      if (dueResult.status === 'rejected') {
        publishReviewCount(null)
        setState({ status: 'error' })
        return
      }
      const dueReviews = dueResult.value
      const checks = checkResult.status === 'fulfilled' ? checkResult.value : []
      const sessions = sessionResult.status === 'fulfilled' ? sessionResult.value : []
      const queue = buildTodayReviewQueue({
        dueReviews,
        dueSource: { succeeded: true, fetchLimit: TODAY_REVIEW_LIMIT },
        checks,
        checkSource: {
          succeeded: checkResult.status === 'fulfilled',
          fetchLimit: TODAY_CHECK_FETCH_LIMIT,
        },
        sessions,
        sessionSource: {
          succeeded: sessionResult.status === 'fulfilled',
          fetchLimit: TODAY_SESSION_FETCH_LIMIT,
        },
        previewLimit: TODAY_REVIEW_LIMIT,
      })
      const sourcesSucceeded =
        checkResult.status === 'fulfilled' &&
        sessionResult.status === 'fulfilled' &&
        !queue.checkSourceFailed &&
        !queue.sessionSourceFailed
      if (queue.complete) {
        const otherCount = queue.otherCount ?? 0
        if (otherCount > 0 || hasPublishedOtherReviewCount()) {
          publishReviewCount(dueReviews.remainingToday, otherCount)
        } else {
          publishReviewCount(dueReviews.remainingToday)
        }
      } else {
        publishReviewCount(null, null)
      }
      setState({
        status: 'ready',
        queue,
        remainingToday: dueReviews.remainingToday,
        deferredReason: dueReviews.deferredReason,
        sourcesSucceeded,
      })
    })
    return () => controller.abort()
  }, [retry])

  if (state.status === 'loading') {
    return <p role="status" className="text-sm text-[var(--secondary)]">已保存，正在读取复习队列…</p>
  }
  if (state.status === 'error') {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <p role="status" data-testid="due-review-queue-error" className="text-sm text-[var(--secondary)]">
          作答已保存，暂时无法读取剩余的到期卡。
        </p>
        <Button onClick={() => { setState({ status: 'loading' }); setRetry((n) => n + 1) }}>
          <Icon icon={RotateCw} />重试读取
        </Button>
      </div>
    )
  }

  const { queue, remainingToday, deferredReason, sourcesSucceeded } = state
  const totalKnown = queue.complete
  const items = queue.dueCards
  const next = items.find((item) => item.cardId !== cardId)
  const finishedTitle = deferredReason === 'daily_limit' ? '已达到今日复习上限' : '本轮到期卡已完成'
  const remainingCards = items.filter((item) => item.cardId !== cardId).length
  const remainingArrangements = totalKnown
    ? remainingCards + (queue.otherCount ?? 0)
    : null
  const heading = next
    ? `接下来 · ${next.unitTitle}`
    : remainingToday > 0
      ? '这张卡仍在复习队列中'
      : finishedTitle

  return (
    <div className="space-y-3 border-t border-[var(--border-soft)] pt-4" aria-live="polite">
      <h3 className={CARD_TITLE}>{heading}</h3>
      {totalKnown && (
        <p data-testid="due-review-remaining" className="text-sm tabular-nums text-[var(--secondary)]">
          本轮剩余 {remainingToday} 张卡
          {deferredReason === 'daily_limit' && ' · 受每日复习上限限制，部分项目已延后。'}
        </p>
      )}
      {!totalKnown && (
        <div className="flex flex-wrap items-center gap-3">
          <p data-testid="due-review-partial-error" role="status" className="text-sm text-[var(--secondary)]">
            {sourcesSucceeded
              ? '作答已保存，但当前队列未包含全部复习安排，剩余安排数量未知。'
              : '作答已保存，但部分复习安排暂时无法读取，剩余安排数量未知。'}
          </p>
          <Button onClick={() => { setState({ status: 'loading' }); setRetry((n) => n + 1) }}>
            <Icon icon={RotateCw} />重试读取
          </Button>
        </div>
      )}
      {totalKnown && !next && remainingToday === 0 && remainingArrangements !== null && remainingArrangements > 0 && (
        <p data-testid="due-review-remaining-arrangements" className="text-sm tabular-nums text-[var(--secondary)]">
          还有 {remainingArrangements} 项其他复习安排
        </p>
      )}
      {totalKnown && !next && remainingToday === 0 && remainingArrangements !== null && remainingArrangements > 0 && (
        <Button variant="primary" className="min-h-9 text-[length:var(--text-detail)] font-medium" asChild>
          <Link to="/" replace>返回剩余安排<Icon icon={ArrowRight} /></Link>
        </Button>
      )}
      {next && (
        <Button variant="primary" className="min-h-9 text-[length:var(--text-detail)] font-medium" asChild>
          <Link to={dueReviewPath(next.cardId)} replace
            state={{ reviewProgress: { current: current + 1, total: current + remainingToday } }}>
            下一张<Icon icon={ArrowRight} />
          </Link>
        </Button>
      )}
      {(!totalKnown || (!next && (remainingToday > 0 || remainingArrangements === 0))) && (
        <Button variant="primary" className="min-h-9 text-[length:var(--text-detail)] font-medium" asChild>
          <Link to="/" replace>回到今天</Link>
        </Button>
      )}
    </div>
  )
}

/**
 * 换境题与闭卷自查的状态区（#719）：能用的给按钮，不能用的先说明原因。
 *
 * 两者都读单元原文。把一个无资料的目标的卡读回来时，状态位已经说明它们不可用，
 * 所以读者不会先点一下才知道要收 409。
 */
function DueReviewPreparationPanel({
  target,
  busy,
  error,
  onPrepare,
}: {
  target: DueReviewTarget
  busy: Preparation | null
  error: string | null
  onPrepare: (kind: Preparation) => void
}) {
  const { variant, recall } = target.preparation
  const offerVariant = variant.available && target.selectionReason !== 'transfer'
  const unavailable = [variant, recall].filter((item) => !item.available)
  if (!offerVariant && !recall.available && unavailable.length === 0) return null
  return (
    <div className="space-y-2">
      {(offerVariant || recall.available) && (
        <div className="flex flex-wrap gap-2">
          {offerVariant && (
            <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs font-medium" disabled={busy !== null} onClick={() => onPrepare('variant')}>
              {busy === 'variant' ? '正在生成换境题…' : '生成换境题'}
            </Button>
          )}
          {recall.available && (
            <Button type="button" variant="ghost" className="min-h-8 px-3 text-xs font-medium" disabled={busy !== null} onClick={() => onPrepare('recall')}>
              {busy === 'recall' ? '正在准备自查…' : '闭卷自查'}
            </Button>
          )}
        </div>
      )}
      {unavailable.length > 0 && (
        <ul
          data-testid="due-review-preparation"
          data-preparation="unavailable"
          className="space-y-1 text-sm text-[var(--secondary)]"
        >
          {unavailable.map((item, index) => (
            <li key={`${item.unavailableReason ?? 'unavailable'}-${index}`} data-reason={item.unavailableReason ?? 'unknown'}>
              {item.message}
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-sm text-[var(--error-text)]">{error}</p>}
    </div>
  )
}

export function DueReviewPage() {
  const { cardId = '' } = useParams()
  // 每张卡独立持有草稿、反馈与提交标识。切换卡片时直接进入新卡的加载态。
  return <DueReviewCard key={cardId} cardId={cardId} />
}

function DueReviewCard({ cardId }: { cardId: string }) {
  const navigate = useNavigate()
  const topNav = useTopNavSlot()
  const locationState = useLocation().state as
    | { reviewProgress?: ReviewProgress; threadId?: string }
    | null
  const progress: ReviewProgress | undefined = locationState?.reviewProgress
  const stateThreadId =
    typeof locationState?.threadId === 'string' && locationState.threadId.trim()
      ? locationState.threadId.trim()
      : null
  const current = progress?.current ?? 1
  const [phase, setPhase] = useState<Phase>({ status: 'loading' })
  const [matchedThreadId, setMatchedThreadId] = useState<string | null>(null)
  const [loadNonce, setLoadNonce] = useState(0)
  const [preparation, setPreparation] = useState<Preparation | null>(null)
  const [preparationError, setPreparationError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const submitInFlightRef = useRef(false)
  const preparationInFlight = useRef<AbortController | null>(null)
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null)

  useEffect(() => {
    mountedRef.current = true
    const controller = new AbortController()
    getDueReviewTarget(cardId, controller.signal)
      .then((target) => {
        if (!mountedRef.current || controller.signal.aborted) return
        if (target.availability === 'view_only') {
          setPhase({ status: 'view_only', target })
          return
        }
        if (target.question === null) {
          setPhase({ status: 'no_question', target })
          return
        }
        setPhase({ status: 'answering', target, draft: '', error: null })
      })
      .catch((reason: unknown) => {
        if (!mountedRef.current || controller.signal.aborted) return
        setPhase({ status: 'error', message: describeError(reason, '读取到期卡失败') })
      })
    return () => {
      mountedRef.current = false
      controller.abort()
      preparationInFlight.current?.abort()
      preparationInFlight.current = null
    }
  }, [cardId, loadNonce])

  const targetUnitId =
    phase.status === 'answering' ||
    phase.status === 'submitting' ||
    phase.status === 'feedback' ||
    phase.status === 'view_only' ||
    phase.status === 'no_question'
      ? phase.target.learningUnitId
      : null

  useEffect(() => {
    if (!isEvidenceRecoveryV1Enabled()) return
    if (stateThreadId || !targetUnitId) return
    const controller = new AbortController()
    listStudyThreads({ limit: 50, signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return
        const found = res.threads.find(
          (thread) => thread.sourceRef?.learningUnitId === targetUnitId,
        )
        setMatchedThreadId(found?.id ?? null)
      })
      .catch(() => {
        if (!controller.signal.aborted) setMatchedThreadId(null)
      })
    return () => controller.abort()
  }, [stateThreadId, targetUnitId])

  const backlinkThreadId = isEvidenceRecoveryV1Enabled()
    ? stateThreadId ?? matchedThreadId
    : null

  async function prepare(kind: Preparation) {
    if (phase.status !== 'answering' && phase.status !== 'no_question') return
    if (preparationInFlight.current || submitInFlightRef.current) return
    const { target } = phase
    if (target.cardId !== cardId) return
    const request = new AbortController()
    preparationInFlight.current = request
    setPreparation(kind)
    setPreparationError(null)
    const isCurrent = () => !request.signal.aborted && mountedRef.current
    try {
      if (kind === 'recall') {
        const task = await createDueRecall({ cardId, expectedReviewDueAt: target.dueAt })
        if (!isCurrent()) return
        const query = new URLSearchParams({ questionId: task.questionId, cardId, dueAt: target.dueAt })
        navigate(`/recall/${encodeURIComponent(task.documentId)}/${encodeURIComponent(task.learningUnitId)}?${query}`)
      } else {
        const next = await generateDueReviewVariant(target)
        if (!isCurrent()) return
        if (!next.question || next.cardId !== cardId || next.dueAt !== target.dueAt) {
          throw new Error('换境题与当前到期卡不匹配。')
        }
        idempotencyRef.current = null
        setPhase({ status: 'answering', target: next, draft: '', error: null })
      }
    } catch (reason: unknown) {
      if (isCurrent()) setPreparationError(describeError(reason, '无法准备复查，请重试。'))
    } finally {
      if (preparationInFlight.current === request) {
        preparationInFlight.current = null
        setPreparation(null)
      }
    }
  }

  async function submit() {
    if (phase.status !== 'answering' || preparationInFlight.current || submitInFlightRef.current) return
    const { target, draft } = phase
    if (target.question === null || target.cardId !== cardId) return
    const answer = draft.trim()
    if (!answer) {
      setPhase({ ...phase, error: '先写下你的答案，再提交。' })
      return
    }
    const fingerprint = submissionFingerprint(target, answer)
    if (idempotencyRef.current?.fingerprint !== fingerprint) {
      idempotencyRef.current = { fingerprint, key: newIdempotencyKey() }
    }
    const idempotencyKey = idempotencyRef.current.key
    submitInFlightRef.current = true
    setPhase({ status: 'submitting', target, draft })
    try {
      const result = await submitAnswer(
        target.question.id,
        answer,
        undefined,
        undefined,
        idempotencyKey,
        { cardId: target.cardId, dueAt: target.dueAt },
      )
      // A material-free Objective target owns no unit, so there is no unit badge
      // to refresh (#289).
      if (target.learningUnitId !== null) notifyUnitReleaseChanged(target.learningUnitId)
      if (!mountedRef.current) return
      idempotencyRef.current = null
      setPhase({ status: 'feedback', target, result })
    } catch (reason: unknown) {
      if (!mountedRef.current) return
      setPhase({ status: 'answering', target, draft, error: describeError(reason, '提交失败') })
    } finally {
      submitInFlightRef.current = false
    }
  }

  return (
    <div className="mx-auto w-full -mt-2 max-w-[656px] space-y-6 [overflow-wrap:anywhere]">
      {topNav && createPortal(
        <Link to="/" className="inline-flex min-h-8 items-center gap-2 rounded-control px-3 text-xs font-medium text-[var(--secondary)] hover:bg-[var(--state-hover)]">
          <Icon icon={ArrowLeft} className="size-4" iconClassName="size-3.5" />今天
        </Link>, topNav,
      )}
      <div className="flex min-h-8 items-center gap-3 text-xs text-[var(--secondary)]">
        <h1 className="font-medium text-[var(--ink)]">{pageTitleForPath('/review/due/')}</h1>
        {progress && <span className="tabular-nums font-medium">{current} / {progress.total}</span>}
        <div
          role={progress ? 'progressbar' : undefined}
          aria-label={progress ? '本轮复习进度' : undefined}
          aria-valuemin={progress ? 0 : undefined}
          aria-valuemax={progress ? progress.total : undefined}
          aria-valuenow={progress ? current - (phase.status === 'feedback' ? 0 : 1) : undefined}
          className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--surface-soft)]"
        >
          {progress && <div className="h-full bg-[var(--primary)]"
            style={{ width: `${(current - (phase.status === 'feedback' ? 0 : 1)) / progress.total * 100}%` }} />}
        </div>
        {backlinkThreadId && (
          <Link to={studyThreadPath(backlinkThreadId)} data-testid="due-review-back-to-thread"
            className="inline-flex min-h-8 items-center rounded-control px-3 font-medium hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]">
            回到学习线程
          </Link>
        )}
        <Link to="/" data-testid="due-review-exit"
          className="inline-flex min-h-8 items-center rounded-control px-3 font-medium hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]">
          返回今天
        </Link>
      </div>

      {phase.status === 'loading' ? (
        <section data-testid="due-review-phase" data-phase="loading" className={REVIEW_SURFACE}>
          <p role="status" className="text-sm text-[var(--muted)]">正在读取到期卡…</p>
        </section>
      ) : phase.status === 'error' ? (
        <section data-testid="due-review-phase" data-phase="error" className={`${REVIEW_SURFACE} space-y-3`}>
          <p role="alert" className="text-sm text-[var(--error-text)]">{phase.message}</p>
          <Button type="button" variant="secondary" onClick={() => {
            setPhase({ status: 'loading' })
            setLoadNonce((n) => n + 1)
          }}>
            <Icon icon={RotateCw} className="h-5 w-5" />
            重试
          </Button>
        </section>
      ) : phase.status === 'view_only' ? (
        <section data-testid="due-review-phase" data-phase="view_only" className={`${REVIEW_SURFACE} space-y-3`}>
          <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
          <p data-testid="due-review-view-only" className="text-sm text-[var(--secondary)]">
            {phase.target.recovery && !phase.target.recovery.canRead
              ? '资料已重新解析，这张到期任务保留记录，但无法作答或回看。'
              : '资料已重新解析，这张到期任务仅可回看，不能继续作答。'}
          </p>
          {phase.target.recovery && (
            <p data-testid="due-review-view-only-reason" data-reason={phase.target.recovery.reason}
              className="text-sm text-[var(--secondary)]">
              {phase.target.recovery.message}
            </p>
          )}
          {phase.target.recovery?.canRead && phase.target.recovery.documentId && phase.target.recovery.learningUnitId && (
            <Button asChild variant="primary" className="min-h-9 text-[length:var(--text-detail)] font-medium">
              <Link
                to={`/read/${encodeURIComponent(phase.target.recovery.documentId)}/${encodeURIComponent(phase.target.recovery.learningUnitId)}`}
                data-testid="due-review-old-reading">
                回看旧版章节
              </Link>
            </Button>
          )}
        </section>
      ) : phase.status === 'no_question' ? (
        <section data-testid="due-review-phase" data-phase="no_question" className={`${REVIEW_SURFACE} space-y-3`}>
          <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
          <p className="text-sm text-[var(--secondary)]">
            {phase.target.learningUnitId === null
              ? '这个目标的题暂时无法作答。'
              : '这张卡暂无可直接作答的题。可以生成换境题，或用原文做闭卷自查。'}
          </p>
        </section>
      ) : phase.status === 'feedback' ? (
        (() => {
          const tone = VERDICT_TONE[phase.result.result]
          return (
            <section data-testid="due-review-phase" data-phase="feedback" className={`${REVIEW_SURFACE} space-y-4`}>
              <div className="space-y-2.5">
                <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
                <div
                  role="status"
                  aria-live="polite"
                  className={`flex items-center gap-2 rounded-control border-l-2 px-3 py-2.5 text-sm font-medium ${tone.className}`}
                >
                  <Icon icon={tone.icon} className="size-4 shrink-0" iconClassName="size-4" />
                  <p data-testid="due-review-verdict">
                    {REVIEW_FEEDBACK_VERDICT_LABELS[phase.result.result]}
                  </p>
                </div>
              </div>
              {phase.result.missingPoints.length > 0 && (
                <div className="space-y-1.5 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] p-3">
                  <p className="text-xs font-medium text-[var(--secondary)]">遗漏要点</p>
                  <ul className="list-disc space-y-1 pl-5 text-sm text-[var(--ink)]">
                    {phase.result.missingPoints.map((point) => <li key={point}>{point}</li>)}
                  </ul>
                </div>
              )}
              {phase.result.explanation && (
                <div className="space-y-1 rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] p-3">
                  <p className="text-xs font-medium text-[var(--secondary)]">解析说明</p>
                  <p className="text-sm leading-relaxed text-[var(--secondary)]">{phase.result.explanation}</p>
                </div>
              )}
              <ReviewContinuation cardId={phase.target.cardId} current={current} />
            </section>
          )
        })()
      ) : (
        <section data-testid="due-review-phase" data-phase={phase.status} className="space-y-5">
          {phase.target.materialState === 'retained_same_content' && (
            <p role="status" data-testid="due-review-material-state"
              className="rounded-control border-l-2 border-[var(--border)] bg-[var(--surface-soft)] px-3 py-2 text-sm text-[var(--secondary)]">
              资料已重新解析（内容一致），沿用原到期任务，仍可作答。
            </p>
          )}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs font-medium leading-5 text-[var(--secondary)]">
              <span className="rounded-control bg-[var(--surface-soft)] px-2 py-0.5 text-[var(--ink)]">
                到期复习
              </span>
              <h2>{phase.target.unitTitle}</h2>
              {phase.target.selectionReason && (
                <span className="rounded-control border border-[var(--border-soft)] bg-[var(--panel-bg)] px-2 py-0.5 text-[var(--secondary)]">
                  {SELECTION_LABELS[phase.target.selectionReason]}
                </span>
              )}
            </div>
            <p className="whitespace-pre-wrap text-xl font-semibold leading-7 text-[var(--ink)]">
              {phase.target.question?.stem}
            </p>
          </div>
          <div data-testid="due-review-answer-area">
            <label htmlFor="due-review-answer" className="sr-only">
              你的答案
            </label>
            <textarea
              id="due-review-answer"
              onKeyDown={(event) => {
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void submit()
                }
              }}
              data-testid="due-review-answer"
              rows={3}
              value={phase.draft}
              disabled={phase.status === 'submitting' || preparation !== null}
              onChange={(event) => {
                if (phase.status !== 'answering') return
                setPhase({ ...phase, draft: event.target.value, error: null })
              }}
              placeholder="按题目要求输入答案"
              className={ANSWER_FIELD_CLASS}
            />
          </div>
          {phase.status === 'answering' && phase.error && (
            <p role="alert" className="text-sm text-[var(--error-text)]">{phase.error}</p>
          )}
          <div className="flex items-center justify-between gap-2 border-t border-[var(--border-soft)] pt-4">
            <Button type="button" variant="primary" className="min-h-9 text-[length:var(--text-detail)] font-medium"
              disabled={phase.status === 'submitting' || preparation !== null} onClick={() => void submit()}>
              {phase.status === 'submitting' ? '提交中…' : '提交答案'}
            </Button>
            <kbd className="text-xs text-[var(--muted)]">{formatPlatformShortcut('Enter')}</kbd>
          </div>
        </section>
      )}

      {(phase.status === 'answering' || phase.status === 'no_question') && (
        <DueReviewPreparationPanel
          target={phase.target}
          busy={preparation}
          error={preparationError}
          onPrepare={(kind) => void prepare(kind)}
        />
      )}
    </div>
  )
}
