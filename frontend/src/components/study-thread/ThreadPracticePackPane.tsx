import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, HelpCircle, Lightbulb, RefreshCw, Sparkles, StickyNote, XCircle } from 'lucide-react'

import { ModelGuidance } from '@/components/model/ModelGuidance'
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
import { paneContentStore, usePaneContent } from '@/lib/study-thread/pane-content-state'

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
  // 题包内容、作答判定与内容相位只有一份，归 `paneContentStore`（#189）。
  // 本组件只剩纯 UI 状态（提示是否展开、哪道题正在提交）。
  const pane = usePaneContent(threadId).practice
  const pack = pane.pack
  const results = pane.submissions
  const loading = pane.phase === 'loading'
  const generating = pane.phase === 'generating'
  const failure = pane.failure
  const submitFailure = pane.submitFailure
  const [hintShown, setHintShown] = useState(false)
  const [submittingItemId, setSubmittingItemId] = useState<string | null>(null)

  const resolveCached = useCallback(
    (
      nextPack: PracticePack | null,
      submissions: Record<string, SubmitPracticePackItemResult>,
    ) => {
      paneContentStore.resolvePracticeRead(threadId, nextPack, submissions)
    },
    [threadId],
  )

  useEffect(() => {
    const controller = new AbortController()
    paneContentStore.beginPracticeRead(threadId)
    async function readCached() {
      try {
        const res = await getPracticePack(threadId, controller.signal)
        resolveCached(res?.status === 'ready' ? res.pack : null, res?.submissions ?? {})
      } catch {
        // 读不到（含主动取消）不是「生成失败」：没有题包就是「未生成」。
        if (controller.signal.aborted) return
        resolveCached(null, {})
      }
    }
    const timer = window.setTimeout(() => {
      void readCached()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [threadId, resolveCached])

  async function handleGenerate() {
    if (paneContentStore.read(threadId).practice.phase === 'generating') return
    const current = paneContentStore.read(threadId).practice.pack
    paneContentStore.beginPracticeGeneration(threadId)
    try {
      // 已经有题包时，「换一组 / 重试」要真的出一组新题：后端把
      // `regenerate=true` + 幂等键当作追加一个新版本（失败不覆盖旧题包）。
      // 首次出题仍走内容寻址，已有同内容题包时免费回放。
      const res = await generatePracticePack(
        threadId,
        current
          ? { regenerate: true, idempotencyKey: nextIdempotencyKey('practice-pack') }
          : {},
      )
      paneContentStore.resolvePracticeGeneration(threadId, res.pack)
      setHintShown(false)
    } catch (reason: unknown) {
      // 失败保留上一组题；重试按钮再发起一次同样的出题。
      paneContentStore.failPractice(threadId, reason, 'generate')
    }
  }

  async function handleSelectOption(item: PracticePackItem, optionKey: string) {
    if (submittingItemId || results[item.itemId]) return
    setSubmittingItemId(item.itemId)
    paneContentStore.clearPracticeSubmissionFailure(threadId)
    try {
      const res = await submitPracticePackItem(threadId, item.itemId, {
        idempotencyKey: nextIdempotencyKey(`pack-${item.itemId}`),
        selectedKey: optionKey,
        hintUsed: hintShown,
      })
      paneContentStore.recordPracticeSubmission(threadId, item.itemId, res)
      onSubmitted?.()
    } catch (reason: unknown) {
      paneContentStore.failPracticeSubmission(threadId, reason)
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

      {failure && (
        <div
          role="alert"
          data-testid="practice-failure"
          data-failure-kind={failure.kind}
          className="space-y-2 rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {failure.kind === 'model' ? (
            <ModelGuidance reason={failure.reason} />
          ) : (
            <p>{failure.message}</p>
          )}
          {/* 没有可保留的旧题包时，下面的空状态主按钮就是重试入口，不重复给第二个。 */}
          {failure.retry && pack && (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
                disabled={generating}
                onClick={() => void handleGenerate()}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                重试出题
              </Button>
            </div>
          )}
        </div>
      )}

      {submitFailure && (
        <div
          role="alert"
          data-testid="practice-submit-failure"
          className="rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {submitFailure.kind === 'model' ? (
            <ModelGuidance reason={submitFailure.reason} />
          ) : (
            <p>{submitFailure.message}</p>
          )}
        </div>
      )}

      {hintShown && pack?.hint && (
        <div className="rounded-card border border-[var(--warning-border)] bg-[var(--warning-bg)] px-3.5 py-2.5 text-xs text-[var(--warning-text)]">
          提示：{pack.hint}
        </div>
      )}

      {loading && !pack ? (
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
        <div className="space-y-4">
          {generating && (
            <p
              role="status"
              data-testid="practice-regenerating"
              className="rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-2.5 py-1.5 text-xs leading-relaxed text-[var(--secondary)]"
            >
              正在生成新的题组，当前题目保留到新题组返回。
            </p>
          )}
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
        </div>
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
