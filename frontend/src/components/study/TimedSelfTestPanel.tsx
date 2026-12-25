/**
 * 轻量定时自测面板（Issue #872）。
 *
 * 读取、开始、保存草稿/标疑/跳过与交卷都只走 `self-tests` client；倒计时显示
 * 来自服务端持久化的 deadline/remaining，不使用本地时间重置计时。交卷成功后
 * 只展示既有 Answer owner 返回的判定与解释，不推进 FSRS 或排期。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Clock, Flag, Info, SkipForward, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import {
  getSelfTest,
  newSelfTestIdempotencyKey,
  SelfTestApiError,
  startSelfTest,
  submitSelfTest,
  updateSelfTestItem,
  type SelfTestItem,
  type SelfTestSession,
} from '@/lib/clients/self-tests'
import { verdictLabel } from '@/lib/verdict-labels'

type ItemEdit = {
  answer: string
  markedDoubt: boolean
  skipped: boolean
  dirty: boolean
}

const STATUS_LABELS: Record<string, string> = {
  answered: '已作答',
  skipped: '已跳过（不计错）',
  unanswered: '未作答（不计错）',
}

function describeError(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '自测请求失败，请稍后重试'
}

function isAlreadySubmitted(error: unknown): boolean {
  return error instanceof SelfTestApiError && (
    error.code === 'SELF_TEST_ALREADY_SUBMITTED' ||
    error.code === 'SELF_TEST_ITEM_LOCKED'
  )
}

function isExpiredError(error: unknown): boolean {
  return error instanceof SelfTestApiError && error.code === 'SELF_TEST_EXPIRED'
}

function formatRemaining(seconds: number | null): string {
  if (seconds === null) return '尚未开始'
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function editFromItem(item: SelfTestItem): ItemEdit {
  return {
    answer: item.draftAnswer,
    markedDoubt: item.markedDoubt,
    skipped: item.skipped,
    dirty: false,
  }
}

export function TimedSelfTestPanel({
  selfTestId,
  onClose,
}: {
  selfTestId: string
  onClose?: () => void
}) {
  const [session, setSession] = useState<SelfTestSession | null>(null)
  const [edits, setEdits] = useState<Record<string, ItemEdit>>({})
  const [loading, setLoading] = useState(true)
  const [savingId, setSavingId] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [fetchedAt, setFetchedAt] = useState(0)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const submitKeyRef = useRef(newSelfTestIdempotencyKey('self-test-submit'))
  const itemRefs = useRef(new Map<string, HTMLLIElement>())

  function scrollToItem(itemId: string) {
    const element = itemRefs.current.get(itemId)
    if (!element) return
    element.focus({ preventScroll: true })
    if (typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'center' })
    }
  }

  const applySession = useCallback(
    (next: SelfTestSession, forceIds: readonly string[] = []) => {
      setSession(next)
      setFetchedAt(Date.now())
      setNowMs(Date.now())
      setEdits((previous) => {
        const merged: Record<string, ItemEdit> = {}
        for (const item of next.items) {
          merged[item.id] = previous[item.id]?.dirty && !forceIds.includes(item.id)
            ? previous[item.id]
            : editFromItem(item)
        }
        return merged
      })
    },
    [],
  )

  const loadSession = useCallback(async () => {
    let current = await getSelfTest(selfTestId)
    if (current.status === 'prepared') {
      current = await startSelfTest(selfTestId)
    }
    applySession(current)
  }, [selfTestId, applySession])

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    getSelfTest(selfTestId, controller.signal)
      .then((current) => current.status === 'prepared'
        ? startSelfTest(selfTestId, controller.signal)
        : current)
      .then((current) => {
        if (active && !controller.signal.aborted) applySession(current)
      })
      .catch((cause) => {
        if (active && !controller.signal.aborted) setError(describeError(cause))
      })
      .finally(() => {
        if (active && !controller.signal.aborted) setLoading(false)
      })
    return () => {
      active = false
      controller.abort()
    }
  }, [selfTestId, applySession])

  const status = session?.status
  useEffect(() => {
    if (status !== 'active') return
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [status])

  const remaining = useMemo(() => {
    if (!session || session.remainingSeconds === null) return null
    if (session.status === 'submitted') return 0
    const elapsed = Math.max(0, Math.floor((nowMs - fetchedAt) / 1000))
    return Math.max(0, session.remainingSeconds - elapsed)
  }, [session, fetchedAt, nowMs])
  const timedOut = Boolean(
    session && session.status === 'active' &&
    session.startedAt !== null && remaining === 0,
  )

  function setItemEdit(item: SelfTestItem, patch: Partial<Omit<ItemEdit, 'dirty'>>) {
    setEdits((previous) => ({
      ...previous,
      [item.id]: {
        ...(previous[item.id] ?? editFromItem(item)),
        ...patch,
        dirty: true,
      },
    }))
  }

  async function saveItem(itemId: string) {
    const edit = edits[itemId]
    if (!edit || savingId || submitting) return
    setSavingId(itemId)
    setError(null)
    try {
      const next = await updateSelfTestItem(selfTestId, itemId, {
        answer: edit.answer,
        markedDoubt: edit.markedDoubt,
        skipped: edit.skipped,
      })
      applySession(next, [itemId])
    } catch (cause) {
      if (isAlreadySubmitted(cause)) {
        try {
          await loadSession()
        } catch {
          setError(describeError(cause))
        }
      } else if (isExpiredError(cause)) {
        setError(describeError(cause))
        await loadSession().catch(() => undefined)
      } else {
        setError(describeError(cause))
      }
    } finally {
      setSavingId(null)
    }
  }

  async function handleSubmit() {
    if (!session || session.status === 'submitted' || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      if (!timedOut) {
        for (const item of session.items) {
          const edit = edits[item.id]
          if (!edit?.dirty) continue
          try {
            const next = await updateSelfTestItem(selfTestId, item.id, {
              answer: edit.answer,
              markedDoubt: edit.markedDoubt,
              skipped: edit.skipped,
            })
            applySession(next, [item.id])
          } catch (cause) {
            if (isExpiredError(cause)) break
            throw cause
          }
        }
      }
      const submitted = await submitSelfTest(selfTestId, {
        idempotencyKey: submitKeyRef.current,
      })
      applySession(submitted)
    } catch (cause) {
      if (isAlreadySubmitted(cause)) {
        try {
          await loadSession()
        } catch {
          setError(describeError(cause))
        }
      } else {
        setError(describeError(cause))
      }
    } finally {
      setSubmitting(false)
    }
  }

  if (loading) {
    return (
      <section data-testid="timed-self-test" aria-label="定时自测" className="rounded-panel border border-[var(--border-soft)] p-4">
        <p role="status" className="text-sm text-[var(--secondary)]">正在读取定时自测…</p>
      </section>
    )
  }

  if (!session) {
    return (
      <section data-testid="timed-self-test" aria-label="定时自测" className="rounded-panel border border-[var(--border-soft)] p-4">
        <p role="alert" className="text-sm text-[var(--error-text)]">{error ?? '暂时无法读取定时自测。'}</p>
        {onClose && <Button type="button" onClick={onClose}>返回练习</Button>}
      </section>
    )
  }

  const submitted = session.status === 'submitted'
  const feedback = submitted ? session.feedback : undefined
  const progress = submitted && feedback ? feedback.counts : session.counts

  return (
    <section
      data-testid="timed-self-test"
      data-status={session.status}
      aria-label="定时自测"
      className="space-y-4 rounded-panel border border-[var(--border-soft)] p-4"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">{session.title ?? '定时自测'}</h2>
          <p className="text-detail text-[var(--secondary)]">
            {submitted
              ? '已交卷，以下为既有判定所有者返回的反馈。'
              : timedOut
                ? '时间已到；作答修改已冻结，可以交卷查看结果。'
                : '题目与答案范围已在创建时固定；退出后重开不会重置计时。'}
          </p>
        </div>
        <div className="flex items-center gap-2 text-sm tabular-nums">
          {!submitted && (
            <span
              data-testid="self-test-timer"
              aria-live="off"
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-control border px-2.5 text-xs font-medium ${
                remaining === 0
                  ? 'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]'
                  : remaining !== null && remaining <= 60
                    ? 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                    : 'border-[var(--border-soft)] bg-[var(--surface-soft)] text-[var(--ink)]'
              }`}
            >
              <Icon icon={Clock} className="size-3.5" iconClassName="size-3.5" />
              剩余 {formatRemaining(remaining)}
              {remaining === 0 ? '（已超时）' : ''}
            </span>
          )}
          {onClose && (
            <Button type="button" variant="secondary" className="min-h-8 px-3 text-xs" onClick={onClose}>返回练习</Button>
          )}
        </div>
      </header>

      {error && <p role="alert" className="text-sm text-[var(--error-text)]">{error}</p>}

      <p data-testid="self-test-counts" className="text-detail tabular-nums text-[var(--secondary)]">
        共 {progress.total} 题 · 已答 {progress.answered} · 跳过 {progress.skipped} · 未答 {progress.unanswered} · 标疑 {progress.markedDoubt}
      </p>

      {submitted && feedback ? (
        <div className="space-y-4" data-testid="self-test-feedback">
          <div
            role="status"
            aria-live="polite"
            className="rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2.5 text-detail text-[var(--secondary)]"
          >
            判定统计：正确 {feedback.counts.correct} · 部分正确 {feedback.counts.partial} · 错误 {feedback.counts.wrong} · 无法判定 {feedback.counts.unknown}；跳过与未答不计错。
            本次自测不推进复习排期，也不写入正式证据。
          </div>
          <ol className="space-y-3">
            {feedback.items.map((entry) => {
              const verdictIcon =
                entry.result === 'correct'
                  ? CheckCircle2
                  : entry.result === 'partial'
                    ? AlertTriangle
                    : entry.result === 'wrong'
                      ? XCircle
                      : Info
              const verdictBorder =
                entry.result === 'correct'
                  ? 'border-l-[var(--success-border)]'
                  : entry.result === 'partial'
                    ? 'border-l-[var(--warning-border)]'
                    : entry.result === 'wrong'
                      ? 'border-l-[var(--error-border)]'
                      : 'border-l-[var(--border)]'
              return (
                <li
                  key={entry.itemId}
                  data-testid={`self-test-feedback-${entry.questionId}`}
                  className={`space-y-2 rounded-control border border-[var(--border-soft)] border-l-2 bg-[var(--panel-bg)] p-3 text-sm ${verdictBorder}`}
                >
                  <p className="flex flex-wrap items-center gap-1.5 font-medium text-[var(--ink)]">
                    <Icon icon={verdictIcon} className="size-4 shrink-0" iconClassName="size-4" />
                    <span>
                      {entry.sequence}. {STATUS_LABELS[entry.status]}
                      {entry.result ? ` · ${verdictLabel(entry.result)}` : ''}
                      {entry.markedDoubt ? ' · 已标疑' : ''}
                    </span>
                  </p>
                  {entry.missingPoints.length > 0 && (
                    <p className="text-detail text-[var(--secondary)]">
                      遗漏要点：{entry.missingPoints.join('；')}
                    </p>
                  )}
                  {entry.explanation && (
                    <p className="text-detail leading-relaxed text-[var(--secondary)]">{entry.explanation}</p>
                  )}
                </li>
              )
            })}
          </ol>
        </div>
      ) : (
        <>
          <nav aria-label="自测题号导航" className="flex flex-wrap gap-1.5">
            {session.items.map((item) => {
              const edit = edits[item.id] ?? editFromItem(item)
              const answered = !edit.skipped && edit.answer.trim().length > 0
              const stateLabel = edit.skipped
                ? '已跳过'
                : answered
                  ? '已作答'
                  : '未作答'
              const chipClass = edit.markedDoubt
                ? 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                : edit.skipped
                  ? 'border-[var(--border)] bg-[var(--surface-soft)] text-[var(--muted)]'
                  : answered
                    ? 'border-[var(--primary)] bg-[var(--brand-blue-soft)] text-[var(--ink)]'
                    : 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] hover:bg-[var(--state-hover)]'
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-label={`跳到第 ${item.sequence} 题（${stateLabel}${edit.markedDoubt ? '，已标疑' : ''}）`}
                  onClick={() => scrollToItem(item.id)}
                  className={`inline-flex min-h-7 items-center gap-1 rounded-control border px-2 text-xs font-medium tabular-nums transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${chipClass}`}
                >
                  <span>{item.sequence}</span>
                  {edit.markedDoubt && <Icon icon={Flag} className="size-3" iconClassName="size-3" />}
                  {!edit.markedDoubt && edit.skipped && <Icon icon={SkipForward} className="size-3" iconClassName="size-3" />}
                </button>
              )
            })}
          </nav>
          <ol className="space-y-4">
            {session.items.map((item) => {
              const edit = edits[item.id] ?? editFromItem(item)
              const busy = savingId === item.id || submitting
              const answered = !edit.skipped && edit.answer.trim().length > 0
              return (
                <li
                  key={item.id}
                  ref={(el) => {
                    if (el) itemRefs.current.set(item.id, el)
                    else itemRefs.current.delete(item.id)
                  }}
                  tabIndex={-1}
                  data-testid={`self-test-item-${item.questionId}`}
                  className="space-y-2.5 rounded-control border border-[var(--border-soft)] bg-[var(--surface)] p-3.5 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <p className="text-sm font-medium leading-relaxed text-[var(--ink)]">
                      {item.sequence}. {item.stem}
                    </p>
                    <div className="flex shrink-0 flex-wrap items-center gap-1.5 text-xs">
                      {edit.markedDoubt && (
                        <span className="inline-flex items-center gap-1 rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-2 py-0.5 text-[var(--warning-text)]">
                          <Icon icon={Flag} className="size-3" iconClassName="size-3" />
                          已标疑
                        </span>
                      )}
                      <span className="rounded-control bg-[var(--surface-soft)] px-2 py-0.5 text-[var(--secondary)]">
                        {edit.skipped ? '已跳过' : edit.dirty ? '未保存改动' : answered ? '已保存' : '未作答'}
                      </span>
                    </div>
                  </div>
                  <textarea
                    aria-label={`第 ${item.sequence} 题作答`}
                    placeholder={edit.skipped ? '本题已标记为跳过' : '输入你的答案…'}
                    className="min-h-20 w-full rounded-card border border-[var(--border-soft)] bg-[var(--panel-bg)] p-3 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
                    value={edit.answer}
                    disabled={edit.skipped || busy || timedOut}
                    onChange={(event) => setItemEdit(item, { answer: event.target.value })}
                  />
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant={edit.markedDoubt ? 'secondary' : 'ghost'}
                      aria-pressed={edit.markedDoubt}
                      className="min-h-8 px-3 text-xs"
                      disabled={busy || timedOut}
                      onClick={() => setItemEdit(item, { markedDoubt: !edit.markedDoubt })}
                    >
                      标疑
                    </Button>
                    <Button
                      type="button"
                      variant={edit.skipped ? 'secondary' : 'ghost'}
                      aria-pressed={edit.skipped}
                      className="min-h-8 px-3 text-xs"
                      disabled={busy || timedOut}
                      onClick={() => setItemEdit(item, {
                        skipped: !edit.skipped,
                        ...(edit.skipped ? {} : { answer: '' }),
                      })}
                    >
                      跳过
                    </Button>
                    <Button
                      type="button"
                      variant={edit.dirty ? 'secondary' : 'ghost'}
                      className="min-h-8 px-3 text-xs"
                      disabled={busy || timedOut || !edit.dirty}
                      onClick={() => void saveItem(item.id)}
                    >
                      保存本题
                    </Button>
                  </div>
                </li>
              )
            })}
          </ol>
          <div className="flex items-center gap-3 border-t border-[var(--border-soft)] pt-3">
            <Button
              type="button"
              variant="primary"
              disabled={submitting || savingId !== null}
              onClick={() => void handleSubmit()}
            >
              {submitting ? '正在交卷…' : '交卷'}
            </Button>
            <span className="text-detail text-[var(--secondary)]">
              {timedOut
                ? '时间已到，仅按服务端已保存的作答交卷。'
                : '交卷会一次性写入已作答题目的正式 Attempt；跳过与未答不记错。'}
            </span>
          </div>
        </>
      )}
    </section>
  )
}
