import { useState } from 'react'
import { ChevronDown } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import {
  nextIdempotencyKey,
  notifyStudyThreadsChanged,
  returnThreadToMainline,
  shelveThreadQuestion,
  wrapUpThread,
  type StudyThread,
  type StudyThreadContinuityState,
} from '@/lib/clients/study-threads'

type BusyAction = 'shelve' | 'return' | 'wrap' | null

type ThreadContinuitySectionProps = {
  thread: StudyThread
  continuity: StudyThreadContinuityState | undefined
  onRefreshBundle: () => Promise<void> | void
}

function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

export function ThreadContinuitySection({
  thread,
  continuity,
  onRefreshBundle,
}: ThreadContinuitySectionProps) {
  const [question, setQuestion] = useState('')
  const [summary, setSummary] = useState('')
  const [nextActionDraft, setNextActionDraft] = useState<string | null>(null)
  const [busy, setBusy] = useState<BusyAction>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const nextAction = nextActionDraft ?? thread.nextAction ?? ''

  const activeQuestion = continuity?.activeQuestion ?? null
  const [expanded, setExpanded] = useState(() => Boolean(activeQuestion))
  const [prevHasActiveQuestion, setPrevHasActiveQuestion] = useState(() => Boolean(activeQuestion))
  const hasActiveQuestion = Boolean(activeQuestion)
  if (prevHasActiveQuestion !== hasActiveQuestion) {
    setPrevHasActiveQuestion(hasActiveQuestion)
    if (hasActiveQuestion) setExpanded(true)
  }
  const mainlineSummary = continuity?.mainline.checkpointSummary ?? thread.checkpointSummary
  const mainlineNextAction = continuity?.mainline.nextAction ?? thread.nextAction
  const mainlinePosition = mainlineNextAction ?? mainlineSummary ?? thread.problemStatement

  async function handleShelve(event: React.FormEvent) {
    event.preventDefault()
    if (!question.trim() || busy) return
    setBusy('shelve')
    setError(null)
    setNotice(null)
    try {
      const result = await shelveThreadQuestion(thread.id, {
        idempotencyKey: nextIdempotencyKey('shelve-question'),
        expectedThreadRevision: thread.revision,
        question: question.trim(),
      })
      setQuestion('')
      notifyStudyThreadsChanged()
      await onRefreshBundle()
      setNotice(
        result.status === 'already_applied'
          ? '这条疑问已经保存。'
          : '已把疑问搁置，主线位置和下一步保持不变。',
      )
    } catch (reason: unknown) {
      setError(errorMessage(reason, '搁置疑问失败，请重试'))
    } finally {
      setBusy(null)
    }
  }

  async function handleReturn() {
    if (busy) return
    const trimmed = nextAction.trim()
    if (!trimmed && !thread.nextAction) {
      setError('回到主线需要明确的下一步。')
      return
    }
    setBusy('return')
    setError(null)
    setNotice(null)
    try {
      const result = await returnThreadToMainline(thread.id, {
        idempotencyKey: nextIdempotencyKey('return-mainline'),
        expectedThreadRevision: thread.revision,
        ...(trimmed ? { nextAction: trimmed } : {}),
      })
      notifyStudyThreadsChanged()
      await onRefreshBundle()
      setNextActionDraft(result.thread.nextAction ?? null)
      setNotice('已回到主线，下一步已明确。')
    } catch (reason: unknown) {
      setError(errorMessage(reason, '回到主线失败，请重试'))
    } finally {
      setBusy(null)
    }
  }

  async function handleWrapUp(includeSummary: boolean) {
    if (busy) return
    const trimmedNext = nextAction.trim()
    if (!trimmedNext) {
      setError('收尾需要明确的下一步。')
      return
    }
    const trimmedSummary = includeSummary ? summary.trim() : ''
    setBusy('wrap')
    setError(null)
    setNotice(null)
    try {
      const result = await wrapUpThread(thread.id, {
        idempotencyKey: nextIdempotencyKey('wrap-up-thread'),
        expectedThreadRevision: thread.revision,
        nextAction: trimmedNext,
        ...(trimmedSummary ? { checkpointSummary: trimmedSummary } : {}),
      })
      setSummary('')
      notifyStudyThreadsChanged()
      await onRefreshBundle()
      setNextActionDraft(result.thread.nextAction ?? null)
      setNotice(
        result.summarySkipped
          ? '已跳过总结，只记下下一步；之后仍可继续这条学习。'
          : '收尾已记录，下一步已明确；之后仍可继续这条学习。',
      )
    } catch (reason: unknown) {
      setError(errorMessage(reason, '收尾失败，请重试'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section
      data-testid="thread-continuity"
      aria-label="疑问与收尾"
      className="mx-auto w-full max-w-[68ch] border-t border-[var(--border-soft)] pt-4 text-sm"
    >
      <details
        open={expanded || Boolean(notice || error)}
        onToggle={(event) => setExpanded(event.currentTarget.open)}
        className="group rounded-card border border-[var(--border-soft)] bg-[var(--surface)]"
      >
        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-2 text-xs select-none hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] [&::-webkit-details-marker]:hidden">
          <div className="flex min-w-0 items-center gap-2">
            <Icon
              icon={ChevronDown}
              className="size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] group-open:rotate-180"
              iconClassName="size-4"
            />
            <h2 className="shrink-0 font-semibold tracking-wide text-[var(--ink)]">
              疑问与收尾
            </h2>
            {activeQuestion ? (
              <span className="shrink-0 rounded-control bg-[var(--brand-blue-soft)] px-2 py-1 font-medium text-[var(--primary)]">
                1 条搁置疑问
              </span>
            ) : null}
          </div>
          <p
            data-testid="mainline-position"
            className="min-w-0 truncate text-xs text-[var(--secondary)]"
            title={mainlinePosition}
          >
            主线位置：{mainlinePosition}
          </p>
        </summary>

        <div className="space-y-3 border-t border-[var(--border-soft)] px-4 py-3">

      {activeQuestion && (
        <div
          data-testid="active-question"
          className="space-y-2 border-l-2 border-[var(--primary)] bg-[var(--surface-soft)] px-3 py-2"
        >
          <p className="leading-relaxed text-[var(--ink)]">
            搁置中的疑问：{activeQuestion.question}
          </p>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            回到主线后继续：
            {activeQuestion.mainlineNextAction ??
              activeQuestion.mainlineCheckpointSummary ??
              mainlinePosition}
          </p>
          <Button
            type="button"
            variant="secondary"
            data-testid="active-question-return"
            disabled={Boolean(busy)}
            onClick={() => void handleReturn()}
          >
            回到主线
          </Button>
        </div>
      )}

      <form
        onSubmit={(event) => {
          event.preventDefault()
          void handleShelve(event)
        }}
        className="space-y-2"
      >
        <label
          htmlFor="continuity-question"
          className="block text-xs font-medium text-[var(--secondary)]"
        >
          临时岔开的疑问（先留着，不丢主线位置）
        </label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            id="continuity-question"
            data-testid="shelve-question-input"
            type="text"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="例如：先记下 CDN 的疑问，稍后再问"
            className="h-9 min-w-0 flex-1 rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 text-sm text-[var(--ink)] placeholder:text-[var(--muted)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
          <Button
            type="submit"
            variant="secondary"
            data-testid="shelve-question-submit"
            disabled={Boolean(busy) || !question.trim()}
            className="h-9 min-h-9 shrink-0 whitespace-nowrap px-3 text-xs"
          >
            {busy === 'shelve' ? '保存中…' : '先留着疑问'}
          </Button>
        </div>
      </form>

      <form
        onSubmit={(event) => {
          event.preventDefault()
          void handleWrapUp(true)
        }}
        className="space-y-2 border-t border-[var(--border-soft)] pt-3"
      >
        <label
          htmlFor="continuity-summary"
          className="block text-xs font-medium text-[var(--secondary)]"
        >
          收尾总结（可选，可跳过）
        </label>
        <textarea
          id="continuity-summary"
          data-testid="wrap-up-summary-input"
          rows={2}
          value={summary}
          onChange={(event) => setSummary(event.target.value)}
          className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] p-2 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
        <label
          htmlFor="continuity-next-action"
          className="block text-xs font-medium text-[var(--secondary)]"
        >
          下一步（明确）
        </label>
        <input
          id="continuity-next-action"
          data-testid="wrap-up-next-action-input"
          type="text"
          value={nextAction}
          onChange={(event) => setNextActionDraft(event.target.value)}
          className="h-9 w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-3 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
        <div className="flex flex-wrap justify-end gap-2">
          <Button
            type="button"
            variant="secondary"
            data-testid="wrap-up-skip-summary"
            disabled={Boolean(busy) || !nextAction.trim()}
            onClick={() => void handleWrapUp(false)}
            className="h-9 min-h-9 shrink-0 whitespace-nowrap px-3 text-xs"
          >
            跳过总结，只记下一步
          </Button>
          <Button
            type="submit"
            variant="secondary"
            data-testid="wrap-up-submit"
            disabled={Boolean(busy) || !nextAction.trim()}
            className="h-9 min-h-9 shrink-0 whitespace-nowrap px-3 text-xs"
          >
            {busy === 'wrap' ? '保存中…' : '收尾并记下一步'}
          </Button>
        </div>
      </form>

      {error && (
        <p role="alert" className="text-xs leading-relaxed text-[var(--error-text)]">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="text-xs leading-relaxed text-[var(--secondary)]">
          {notice}
        </p>
      )}
        </div>
      </details>
    </section>
  )
}
