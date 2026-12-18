import {
  ArrowRight,
  CheckCircle2,
  HelpCircle,
  Lightbulb,
  NotebookPen,
  RefreshCw,
  StickyNote,
  XCircle,
} from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import type { Ref } from 'react'

import type {
  PracticePack,
  SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'
import { derivePracticePackProgress } from '@/lib/study-thread/practice-pack-progress'

const OBJECTIVE_KINDS = new Set(['true_false', 'single_choice', 'multiple_choice'])

type PracticePackSummaryData = {
  completed: boolean
  totalItems: number
  submittedCount: number
  objectiveCorrect: number
  otherCorrect: number
  wrongCount: number
  unjudgedShortCount: number
  unjudgedOtherCount: number
  hintAssistedCount: number
  hintUnknownCount: number
  scheduledCount: number
  outcomeSentence: string
  firstWrongItemId: string | null
  firstUnjudgedItemId: string | null
}

function isPendingVerdict(verdict: SubmitPracticePackItemResult): boolean {
  return (
    verdict.judged === false ||
    (verdict.result !== 'correct' && verdict.result !== 'wrong')
  )
}

function hintStateOfVerdict(
  verdict: SubmitPracticePackItemResult,
): 'shown' | 'not_recorded' | 'unknown' {
  const state = verdict.hintState?.state
  if (state === 'shown' || state === 'not_recorded' || state === 'unknown') {
    return state
  }
  if (verdict.hintUsed === true) return 'shown'
  if (verdict.hintUsed === false) return 'not_recorded'
  return 'unknown'
}

function derivePracticePackSummary(
  pack: PracticePack,
  results: Record<string, SubmitPracticePackItemResult>,
): PracticePackSummaryData {
  const progress = derivePracticePackProgress(pack, results)
  let objectiveCorrect = 0
  let otherCorrect = 0
  let wrongCount = 0
  let unjudgedShortCount = 0
  let unjudgedOtherCount = 0
  let hintAssistedCount = 0
  let hintUnknownCount = 0
  let scheduledCount = 0
  let firstWrongItemId: string | null = null
  let firstUnjudgedItemId: string | null = null

  for (const item of pack.items) {
    const verdict = results[item.itemId]
    if (!verdict) continue

    if (isPendingVerdict(verdict)) {
      if (firstUnjudgedItemId === null) firstUnjudgedItemId = item.itemId
      if (item.kind === 'short_answer') unjudgedShortCount += 1
      else unjudgedOtherCount += 1
    } else if (verdict.result === 'correct') {
      if (OBJECTIVE_KINDS.has(item.kind)) objectiveCorrect += 1
      else otherCorrect += 1
    } else if (verdict.result === 'wrong') {
      wrongCount += 1
      if (firstWrongItemId === null) firstWrongItemId = item.itemId
    } else if (firstUnjudgedItemId === null) {
      firstUnjudgedItemId = item.itemId
    }

    const hintState = hintStateOfVerdict(verdict)
    if (hintState === 'shown') hintAssistedCount += 1
    else if (hintState === 'unknown') hintUnknownCount += 1

    if (verdict.review?.scheduled === true) scheduledCount += 1
  }

  const totalItems = progress.totalItems
  const submittedCount = progress.answeredCount
  const parts: string[] = []
  if (objectiveCorrect > 0) parts.push(`客观题答对 ${objectiveCorrect} 道`)
  if (otherCorrect > 0) parts.push(`答对 ${otherCorrect} 道`)
  if (wrongCount > 0) parts.push(`待复盘 ${wrongCount} 道`)
  if (unjudgedShortCount > 0) parts.push(`简答待自查 ${unjudgedShortCount} 道`)
  if (unjudgedOtherCount > 0) parts.push(`待判断 ${unjudgedOtherCount} 道`)
  if (parts.length === 0 && submittedCount > 0) parts.push(`已作答 ${submittedCount} 道`)

  return {
    completed: progress.completed,
    totalItems,
    submittedCount,
    objectiveCorrect,
    otherCorrect,
    wrongCount,
    unjudgedShortCount,
    unjudgedOtherCount,
    hintAssistedCount,
    hintUnknownCount,
    scheduledCount,
    outcomeSentence: parts.join('，'),
    firstWrongItemId,
    firstUnjudgedItemId,
  }
}

export function PracticePackSummary({
  pack,
  results,
  onFocusItem,
  onOpenNote,
  onContinueLearning,
  onRegenerate,
  modelBlocked = false,
  modelPending = false,
  generating = false,
  submitInFlight = false,
  sectionRef,
}: {
  pack: PracticePack
  results: Record<string, SubmitPracticePackItemResult>
  onFocusItem: (itemId: string) => void
  onOpenNote?: () => void
  onContinueLearning?: () => void
  onRegenerate?: () => void
  modelBlocked?: boolean
  modelPending?: boolean
  generating?: boolean
  submitInFlight?: boolean
  sectionRef?: Ref<HTMLElement>
}) {
  const summary = derivePracticePackSummary(pack, results)
  if (!summary.completed) return null
  return (
    <PracticePackSummaryPanel
      summary={summary}
      onFocusItem={onFocusItem}
      onOpenNote={onOpenNote}
      onContinueLearning={onContinueLearning}
      onRegenerate={onRegenerate}
      modelBlocked={modelBlocked}
      modelPending={modelPending}
      generating={generating}
      submitInFlight={submitInFlight}
      sectionRef={sectionRef}
    />
  )
}

function PracticePackSummaryPanel({
  summary,
  onFocusItem,
  onOpenNote,
  onContinueLearning,
  onRegenerate,
  modelBlocked = false,
  modelPending = false,
  generating = false,
  submitInFlight = false,
  sectionRef,
}: {
  summary: PracticePackSummaryData
  onFocusItem: (itemId: string) => void
  onOpenNote?: () => void
  onContinueLearning?: () => void
  onRegenerate?: () => void
  modelBlocked?: boolean
  modelPending?: boolean
  generating?: boolean
  submitInFlight?: boolean
  sectionRef?: Ref<HTMLElement>
}) {
  const hasHintFacets = summary.hintAssistedCount > 0 || summary.hintUnknownCount > 0
  return (
    <section
      ref={sectionRef}
      tabIndex={-1}
      aria-label="本组练习小结"
      data-testid="practice-summary"
      className="space-y-3 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] p-4 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="inline-flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
          <Icon icon={HelpCircle} className="h-4 w-4 text-[var(--primary)]" />
          本组练习小结
        </h4>
        <span
          data-testid="practice-summary-total"
          className="text-xs tabular-nums text-[var(--secondary)]"
        >
          共 {summary.totalItems} 道
        </span>
      </div>

      <p
        data-testid="practice-summary-outcome"
        className="text-sm font-medium leading-relaxed text-[var(--ink)]"
      >
        {summary.outcomeSentence}
      </p>

      {(hasHintFacets || summary.scheduledCount > 0) && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {summary.hintAssistedCount > 0 && (
            <span
              data-testid="practice-summary-hint-assisted"
              className="inline-flex items-center gap-1 rounded-control border border-[var(--warning-border)] bg-[var(--warning-bg)] px-2 py-1 text-[var(--warning-text)]"
            >
              <Icon icon={Lightbulb} className="size-3.5" iconClassName="size-3.5" />
              提示辅助 {summary.hintAssistedCount} 道
            </span>
          )}
          {summary.hintUnknownCount > 0 && (
            <span
              data-testid="practice-summary-hint-unknown"
              className="inline-flex items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]"
            >
              <Icon icon={XCircle} className="size-3.5" iconClassName="size-3.5" />
              提示状态未知 {summary.hintUnknownCount} 道
            </span>
          )}
          {summary.scheduledCount > 0 && (
            <span
              data-testid="practice-summary-scheduled"
              className="inline-flex items-center gap-1 rounded-control border border-[var(--success-border)] bg-[var(--success-bg)] px-2 py-1 text-[var(--success-text)]"
            >
              <Icon icon={CheckCircle2} className="size-3.5" iconClassName="size-3.5" />
              已安排复查 {summary.scheduledCount} 道
            </span>
          )}
        </div>
      )}

      {hasHintFacets && (
        <p className="text-xs leading-relaxed text-[var(--secondary)]">
          提示辅助与提示状态是附加标记，不重复计题。
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {summary.firstWrongItemId ? (
          <Button
            type="button"
            variant="primary"
            data-testid="practice-summary-review-first"
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={() => onFocusItem(summary.firstWrongItemId!)}
          >
            复盘首道错题
            <Icon icon={ArrowRight} className="size-4" iconClassName="size-4" />
          </Button>
        ) : summary.firstUnjudgedItemId ? (
          <Button
            type="button"
            variant="primary"
            data-testid="practice-summary-check-reference"
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
            onClick={() => onFocusItem(summary.firstUnjudgedItemId!)}
          >
            <Icon icon={NotebookPen} className="h-4 w-4" />
            核对参考要点
            <Icon icon={ArrowRight} className="size-4" iconClassName="size-4" />
          </Button>
        ) : (
          <>
            {onOpenNote && (
              <Button
                type="button"
                variant="primary"
                data-testid="practice-summary-open-note"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                onClick={onOpenNote}
              >
                <Icon icon={StickyNote} className="h-4 w-4" />
                查看笔记
              </Button>
            )}
            {onContinueLearning && (
              <Button
                type="button"
                variant={onOpenNote ? 'secondary' : 'primary'}
                data-testid="practice-summary-continue"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                onClick={onContinueLearning}
              >
                继续学习
                <Icon icon={ArrowRight} className="size-4" iconClassName="size-4" />
              </Button>
            )}
          </>
        )}
        {onRegenerate && !modelBlocked && !modelPending && (
          <button
            type="button"
            data-testid="practice-summary-regenerate"
            disabled={generating || submitInFlight}
            onClick={() => {
              if (generating || submitInFlight) return
              onRegenerate()
            }}
            className="inline-flex items-center gap-1 whitespace-nowrap rounded-control px-2 py-1 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:cursor-default disabled:opacity-60"
          >
            <Icon icon={RefreshCw} className="h-5 w-5" />
            换一组练习继续
          </button>
        )}
      </div>
    </section>
  )
}
