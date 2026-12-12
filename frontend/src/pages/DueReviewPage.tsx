/** 今日学习台的一张到期卡：读目标 → 作答 → 反馈，三个互斥相位。 */
import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, RotateCw } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { PageHeader } from '@/components/ui/page-header'
import { SURFACE_SECTION } from '@/components/ui/surface'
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
import { REVIEW_FEEDBACK_VERDICT_LABELS } from '@/lib/review/review-labels'
import { pageTitleForPath } from '@/lib/routes'
import { notifyUnitReleaseChanged } from '@/lib/study-thread/release-badge'

const TODAY_REVIEW_LIMIT = 5

const ANSWER_FIELD_CLASS =
  'w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm leading-6 text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

const SELECTION_LABELS: Record<DueReviewSelectionReason, string> = {
  unseen: '未见过的题',
  retry: '补做未通过的题',
  redo: '重做已有题（不视为新情景）',
  transfer: '换境题',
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
  | { status: 'no_question'; target: DueReviewTarget }
  | {
      status: 'feedback'
      target: DueReviewTarget
      result: AnswerSubmitResponse
      remainingToday: number | null
      deferredReason: 'daily_limit' | null
      queueError: string | null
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
            <Button type="button" variant="secondary" disabled={busy !== null} onClick={() => onPrepare('variant')}>
              {busy === 'variant' ? '正在生成换境题…' : '生成换境题'}
            </Button>
          )}
          {recall.available && (
            <Button type="button" variant="ghost" disabled={busy !== null} onClick={() => onPrepare('recall')}>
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
  const params = useParams()
  const navigate = useNavigate()
  const cardId = params.cardId ?? ''
  const [phase, setPhase] = useState<Phase>({ status: 'loading' })
  const [loadNonce, setLoadNonce] = useState(0)
  const [preparation, setPreparation] = useState<Preparation | null>(null)
  const [preparationError, setPreparationError] = useState<string | null>(null)
  const mountedRef = useRef(true)
  const currentCardIdRef = useRef(cardId)
  currentCardIdRef.current = cardId
  const submitInFlightRef = useRef<string | null>(null)
  const preparationInFlight = useRef<AbortController | null>(null)
  const idempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  // One abortable read owns every load/retry. A cardId change starts a new read
  // and aborts the previous one; stale responses never write phase.
  useEffect(() => {
    const controller = new AbortController()
    setPhase({ status: 'loading' })
    setPreparation(null)
    setPreparationError(null)
    getDueReviewTarget(cardId, controller.signal)
      .then((target) => {
        if (!mountedRef.current || controller.signal.aborted) return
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
      controller.abort()
      preparationInFlight.current?.abort()
      preparationInFlight.current = null
    }
  }, [cardId, loadNonce])

  async function prepare(kind: Preparation) {
    if (phase.status !== 'answering' && phase.status !== 'no_question') return
    if (preparationInFlight.current || submitInFlightRef.current === cardId) return
    const { target } = phase
    if (target.cardId !== cardId) return
    const request = new AbortController()
    preparationInFlight.current = request
    setPreparation(kind)
    setPreparationError(null)
    const isCurrent = () => !request.signal.aborted && mountedRef.current && currentCardIdRef.current === cardId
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
    if (phase.status !== 'answering' || preparationInFlight.current || submitInFlightRef.current === cardId) return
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
    submitInFlightRef.current = cardId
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
      if (!mountedRef.current || currentCardIdRef.current !== cardId) return
      idempotencyRef.current = null
      // The POST is committed. A queue read failure is shown beside this
      // feedback; it must never turn a saved answer into "提交失败".
      setPhase({
        status: 'feedback',
        target,
        result,
        remainingToday: null,
        deferredReason: null,
        queueError: null,
      })
      try {
        const queue = await getTodayReviews({ limit: TODAY_REVIEW_LIMIT })
        if (!mountedRef.current || currentCardIdRef.current !== cardId) return
        setPhase((current) => (
          current.status === 'feedback' && current.target.cardId === target.cardId
            ? {
                ...current,
                remainingToday: queue.remainingToday,
                deferredReason: queue.deferredReason,
              }
            : current
        ))
      } catch (queueReason: unknown) {
        if (!mountedRef.current || currentCardIdRef.current !== cardId) return
        setPhase((current) => (
          current.status === 'feedback' && current.target.cardId === target.cardId
            ? { ...current, queueError: describeError(queueReason, '队列读数暂不可用') }
            : current
        ))
      }
    } catch (reason: unknown) {
      if (!mountedRef.current || currentCardIdRef.current !== cardId) return
      setPhase({ status: 'answering', target, draft, error: describeError(reason, '提交失败') })
    } finally {
      if (submitInFlightRef.current === cardId) submitInFlightRef.current = null
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5">
      <PageHeader title={pageTitleForPath('/review/due/')} />
      <Link
        to="/"
        data-testid="due-review-exit"
        className="inline-flex items-center gap-1 text-sm text-[var(--secondary)] transition-colors hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      >
        <Icon icon={ArrowLeft} className="h-4 w-4" />
        返回今日学习台
      </Link>

      {(phase.status === 'answering' || phase.status === 'no_question') && (
        <DueReviewPreparationPanel
          target={phase.target}
          busy={preparation}
          error={preparationError}
          onPrepare={(kind) => void prepare(kind)}
        />
      )}

      {phase.status === 'loading' ? (
        <section data-testid="due-review-phase" data-phase="loading" className={SURFACE_SECTION}>
          <p role="status" className="text-sm text-[var(--muted)]">正在读取到期卡…</p>
        </section>
      ) : phase.status === 'error' ? (
        <section data-testid="due-review-phase" data-phase="error" className={`${SURFACE_SECTION} space-y-3`}>
          <p role="alert" className="text-sm text-[var(--error-text)]">{phase.message}</p>
          <Button type="button" variant="secondary" onClick={() => setLoadNonce((n) => n + 1)}>
            <Icon icon={RotateCw} className="h-5 w-5" />
            重试
          </Button>
        </section>
      ) : phase.status === 'no_question' ? (
        <section data-testid="due-review-phase" data-phase="no_question" className={`${SURFACE_SECTION} space-y-3`}>
          <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
          <p className="text-sm text-[var(--secondary)]">
            {phase.target.learningUnitId === null
              ? '这个目标的题暂时无法作答。'
              : '这张卡暂无可直接作答的题。可以生成换境题，或用原文做闭卷自查。'}
          </p>
        </section>
      ) : phase.status === 'feedback' ? (
        <section data-testid="due-review-phase" data-phase="feedback" className={`${SURFACE_SECTION} space-y-3`}>
          <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
          <p data-testid="due-review-verdict" className="text-sm font-medium text-[var(--ink)]">
            {REVIEW_FEEDBACK_VERDICT_LABELS[phase.result.result]}
          </p>
          {phase.result.missingPoints.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm text-[var(--secondary)]">
              {phase.result.missingPoints.map((point) => <li key={point}>{point}</li>)}
            </ul>
          )}
          {phase.result.explanation && (
            <p className="text-sm text-[var(--secondary)]">{phase.result.explanation}</p>
          )}
          {phase.remainingToday !== null && (
            <p data-testid="due-review-remaining" className="text-sm tabular-nums text-[var(--ink)]">
              今日待复习 {phase.remainingToday} 项
            </p>
          )}
          {phase.deferredReason === 'daily_limit' && (
            <p className="text-sm text-[var(--secondary)]">受每日复习上限限制，部分项目已延后。</p>
          )}
          {phase.queueError && (
            <p role="status" data-testid="due-review-queue-error" className="text-sm text-[var(--secondary)]">
              作答已保存；队列读数暂不可用，返回今日学习台会重新读取。
            </p>
          )}
        </section>
      ) : (
        <section data-testid="due-review-phase" data-phase={phase.status} className={`${SURFACE_SECTION} space-y-4`}>
          <div className="space-y-1">
            <h2 className={CARD_TITLE}>{phase.target.unitTitle}</h2>
            <p className="text-xs text-[var(--secondary)]">
              {phase.target.selectionReason ? SELECTION_LABELS[phase.target.selectionReason] : ''}
            </p>
          </div>
          <p className="whitespace-pre-wrap text-sm text-[var(--ink)]">
            {phase.target.question?.stem}
          </p>
          <div className="space-y-2" data-testid="due-review-answer-area">
            <label htmlFor="due-review-answer" className="block text-sm font-medium text-[var(--ink)]">
              你的答案
            </label>
            <textarea
              id="due-review-answer"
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
          <Button
            type="button"
            variant="primary"
            disabled={phase.status === 'submitting' || preparation !== null}
            onClick={() => void submit()}
          >
            {phase.status === 'submitting' ? '提交中…' : '提交答案'}
          </Button>
        </section>
      )}
    </div>
  )
}
