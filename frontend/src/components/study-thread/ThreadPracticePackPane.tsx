import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, HelpCircle, Lightbulb, RefreshCw, Sparkles, StickyNote, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  generatePracticePack,
  getPracticePack,
  nextIdempotencyKey,
  submitPracticePackItem,
  type PracticePack,
  type PracticePackItem,
  type StudyThreadCheckpoint,
  type SubmitPracticePackItemResult,
} from '@/lib/clients/study-threads'

interface ThreadPracticePackPaneProps {
  threadId: string
  checkpoints: StudyThreadCheckpoint[]
  onAppendToNote: (text: string) => void
  onSubmitted?: () => void
}

const LEARNING_RECORD_LABELS: Record<string, string> = {
  learning_record: '学习记录',
  open_question: '待解决问题',
  correction: '修正',
  next_action: '下一步',
  challenge_result: '挑战结果',
}

export function ThreadPracticePackPane({
  threadId,
  checkpoints,
  onAppendToNote,
  onSubmitted,
}: ThreadPracticePackPaneProps) {
  const [pack, setPack] = useState<PracticePack | null>(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [hintShown, setHintShown] = useState(false)
  const [submittingItemId, setSubmittingItemId] = useState<string | null>(null)
  const [results, setResults] = useState<Record<string, SubmitPracticePackItemResult>>({})

  const loadPack = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    setError(null)
    try {
      const res = await getPracticePack(threadId, signal)
      setPack(res.status === 'ready' ? res.pack : null)
      setResults(res.submissions)
    } catch {
      setPack(null)
      setResults({})
    } finally {
      setLoading(false)
    }
  }, [threadId])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void loadPack(controller.signal)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [loadPack])

  async function handleGenerate() {
    if (generating) return
    setGenerating(true)
    setError(null)
    try {
      const res = await generatePracticePack(threadId)
      setPack(res.pack)
      setResults((current) => res.pack?.packId === pack?.packId ? current : {})
      setHintShown(false)
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '生成练习失败，请稍后重试')
    } finally {
      setGenerating(false)
    }
  }

  async function handleSelectOption(item: PracticePackItem, optionKey: string) {
    if (submittingItemId || results[item.itemId]) return
    setSubmittingItemId(item.itemId)
    setError(null)
    try {
      const res = await submitPracticePackItem(threadId, item.itemId, {
        idempotencyKey: nextIdempotencyKey(`pack-${item.itemId}`),
        selectedKey: optionKey,
        hintUsed: hintShown,
      })
      setResults((prev) => ({ ...prev, [item.itemId]: res }))
      onSubmitted?.()
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '提交作答失败，请重试')
    } finally {
      setSubmittingItemId(null)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2.5">
        <div className="flex items-center gap-2">
          <HelpCircle className="h-4 w-4 text-[var(--primary)]" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-[var(--ink)]">巩固练习</h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {pack?.hint && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
              onClick={() => setHintShown((v) => !v)}
            >
              <Lightbulb className="h-3.5 w-3.5" aria-hidden="true" />
              {hintShown ? '收起提示' : '查看提示'}
            </Button>
          )}
          {pack && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
              disabled={generating}
              onClick={() => void handleGenerate()}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              换一组练习
            </Button>
          )}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {error}
        </div>
      )}

      {hintShown && pack?.hint && (
        <div className="rounded-card border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3.5 py-2.5 text-xs text-[var(--warning-text)]">
          提示：{pack.hint}
        </div>
      )}

      {loading ? (
        <p className="py-6 text-sm text-[var(--secondary)]">正在读取本节练习…</p>
      ) : !pack || pack.items.length === 0 ? (
        <div className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--surface)] p-5">
          <p className="text-sm font-medium text-[var(--ink)]">
            通过 2–3 道轻量判断与选择题，快速检验本节掌握情况
          </p>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            做错的题目会自动记入你的盲区与复查计划，无需手动整理。
          </p>
          <Button
            type="button"
            variant="primary"
            className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3.5 text-xs"
            disabled={generating}
            onClick={() => void handleGenerate()}
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            {generating ? '正在出题…' : '生成本节练习'}
          </Button>
        </div>
      ) : (
        <ol className="space-y-4">
          {pack.items.map((item, idx) => {
            const verdict = results[item.itemId]
            const isCorrect = verdict?.result === 'correct'
            const isSubmitting = submittingItemId === item.itemId
            return (
              <li
                key={item.itemId}
                className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
              >
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-medium text-[var(--ink)]">
                    <span className="mr-1.5 text-xs font-semibold text-[var(--primary)]">
                      {idx + 1}.
                    </span>
                    {item.prompt}
                  </p>
                  <span className="shrink-0 whitespace-nowrap rounded-control bg-[var(--surface-soft)] px-2 py-0.5 text-xs text-[var(--secondary)]">
                    {item.kind === 'true_false' ? '判断' : '单选'}
                  </span>
                </div>

                <div className="grid gap-2 sm:grid-cols-2">
                  {item.options.map((opt) => {
                    const chosen = verdict?.selectedKey === opt.key
                    const correctOpt = verdict?.correctKey === opt.key
                    let pillClass =
                      'border-[var(--field-border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--state-hover)]'
                    if (verdict) {
                      if (correctOpt) {
                        pillClass =
                          'border-[var(--success-border)] bg-[var(--success-bg)] font-semibold text-[var(--success-text)]'
                      } else if (chosen && !isCorrect) {
                        pillClass =
                          'border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]'
                      } else {
                        pillClass = 'border-[var(--border)] bg-[var(--panel-bg)] text-[var(--secondary)] opacity-75'
                      }
                    }
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        disabled={Boolean(verdict) || isSubmitting}
                        onClick={() => void handleSelectOption(item, opt.key)}
                        className={`flex items-center justify-between gap-2 rounded-control border px-3 py-2 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${pillClass}`}
                      >
                        <span>
                          {item.kind === 'single_choice' && (
                            <span className="mr-1.5 font-semibold">{opt.key}.</span>
                          )}
                          {opt.label}
                        </span>
                      </button>
                    )
                  })}
                </div>

                {verdict && (
                  <div
                    className={`space-y-2 rounded-control border p-3 text-xs ${
                      isCorrect
                        ? 'border-[var(--success-border)] bg-[var(--success-bg)] text-[var(--success-text)]'
                        : 'border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 font-semibold">
                        {isCorrect ? (
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        {isCorrect ? '回答正确' : `参考答案：${verdict.correctLabel}`}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          onAppendToNote(
                            `【练习复盘】${item.prompt}\n要点：${verdict.noteTakeaway || verdict.correctExplanation}`,
                          )
                        }
                        className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)]"
                      >
                        <StickyNote className="h-3 w-3" aria-hidden="true" />
                        记入笔记
                      </button>
                    </div>
                    <p className="leading-relaxed">{verdict.correctExplanation}</p>
                  </div>
                )}
              </li>
            )
          })}
        </ol>
      )}
      {checkpoints.length > 0 && (
        <section aria-label="学习记录" className="space-y-2 border-t border-[var(--border-soft)] pt-3">
          <h3 className="text-sm font-semibold text-[var(--ink)]">学习记录</h3>
          <ol className="space-y-2">
            {checkpoints.map((checkpoint) => (
              <li key={checkpoint.id} className="rounded-control bg-[var(--surface-soft)] px-3 py-2 text-xs">
                <span className="font-medium text-[var(--secondary)]">
                  {LEARNING_RECORD_LABELS[checkpoint.entryKind] ?? checkpoint.entryKind}
                </span>
                <p className="mt-1 whitespace-pre-wrap leading-relaxed text-[var(--ink)]">
                  {checkpoint.checkpointSummary || checkpoint.learnerQuote || checkpoint.evidenceQuote || checkpoint.nextAction}
                </p>
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  )
}
