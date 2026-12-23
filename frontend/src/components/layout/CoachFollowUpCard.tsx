import { useEffect, useRef, useState } from 'react'
import { Check, ChevronLeft, ChevronRight, HelpCircle, Send } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import {
  formatFollowUpBatchReply,
  type CoachFollowUpAnswer,
  type CoachFollowUpQuestion,
} from '@/lib/agent/follow-up-options'

const EMPTY_ANSWER: CoachFollowUpAnswer = { selectedKeys: [], text: '', skipped: false }

function isAnswerFilled(question: CoachFollowUpQuestion, answer?: CoachFollowUpAnswer): boolean {
  if (!answer || answer.skipped) return false
  if (question.kind === 'text') return Boolean(answer.text.trim())
  return answer.selectedKeys.length > 0
}

/**
 * grill-me 式结构化教练提问卡：固定渲染在教练输入区上方。
 *
 * - 支持 `single`（单选）/ `multi`（多选）/ `text`（自由补充）
 * - 支持一轮多题分步卡片（`1 / N` 进度、上/下一题、跳过本题）
 * - 保留既有 `coach-followup-*` data-testid 与「不确定，给我提示」一级入口
 */
export function CoachFollowUpCard({
  questions,
  disabled,
  onSend,
  onFillDraft,
}: {
  questions: CoachFollowUpQuestion[]
  disabled: boolean
  onSend: (text: string) => void
  onFillDraft: (text: string) => void
}) {
  const [stepIndex, setStepIndex] = useState(0)
  const [answers, setAnswers] = useState<Record<string, CoachFollowUpAnswer>>({})
  const reasonInputRef = useRef<HTMLInputElement | null>(null)
  const textInputRef = useRef<HTMLTextAreaElement | null>(null)

  const total = questions.length
  const safeIndex = Math.min(Math.max(0, stepIndex), Math.max(0, total - 1))
  const current = questions[safeIndex]
  const currentAnswer = current ? (answers[current.id] ?? EMPTY_ANSWER) : EMPTY_ANSWER
  const isMultiStep = total > 1
  const isLastStep = safeIndex >= total - 1
  const answeredCount = questions.filter((q) => isAnswerFilled(q, answers[q.id])).length
  const canSubmit = !disabled && answeredCount > 0

  useEffect(() => {
    if (!current) return
    if (current.kind === 'text') {
      textInputRef.current?.focus({ preventScroll: true })
    }
  }, [current])

  if (!current) return null

  function updateAnswer(questionId: string, next: CoachFollowUpAnswer) {
    setAnswers((prev) => ({ ...prev, [questionId]: next }))
  }

  function toggleOption(key: string) {
    if (!current || disabled) return
    if (current.kind === 'single') {
      const selected = currentAnswer.selectedKeys[0] === key
      const nextKeys = selected ? [] : [key]
      updateAnswer(current.id, { ...currentAnswer, selectedKeys: nextKeys, skipped: false })
      if (!selected && current.allowReason !== false) {
        window.requestAnimationFrame(() => {
          reasonInputRef.current?.focus({ preventScroll: true })
        })
      }
      return
    }
    const exists = currentAnswer.selectedKeys.includes(key)
    const nextKeys = exists
      ? currentAnswer.selectedKeys.filter((item) => item !== key)
      : [...currentAnswer.selectedKeys, key]
    updateAnswer(current.id, { ...currentAnswer, selectedKeys: nextKeys, skipped: false })
  }

  function handleSendAll(nextAnswers: Record<string, CoachFollowUpAnswer> = answers) {
    if (disabled) return
    const payload = formatFollowUpBatchReply(questions, nextAnswers)
    if (!payload) return
    setAnswers({})
    setStepIndex(0)
    onSend(payload)
  }

  function handleFillAll() {
    const payload = formatFollowUpBatchReply(questions, answers)
    if (!payload) return
    setAnswers({})
    setStepIndex(0)
    onFillDraft(payload)
  }

  function handleSkip() {
    if (!current) return
    const updated = { ...answers, [current.id]: { selectedKeys: [], text: '', skipped: true } }
    setAnswers(updated)
    if (!isLastStep) {
      setStepIndex(safeIndex + 1)
    } else if (questions.some((q) => isAnswerFilled(q, updated[q.id]))) {
      handleSendAll(updated)
    }
  }

  const singleSelectedKey = current.kind === 'single' ? (currentAnswer.selectedKeys[0] ?? null) : null
  const showReasonBar =
    current.kind !== 'text' && current.allowReason !== false && currentAnswer.selectedKeys.length > 0
  const showSingleFooter = !isMultiStep && (showReasonBar || (current.kind === 'text' && Boolean(currentAnswer.text.trim())))

  return (
    <div
      data-testid="coach-followup-options"
      data-question-kind={current.kind}
      data-step-index={safeIndex}
      className="shrink-0 space-y-2 border-t border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-xs font-medium text-[var(--secondary)]">
            {isMultiStep ? '追问确认' : '快捷作答'}
          </span>
          {isMultiStep ? (
            <span
              data-testid="coach-followup-progress"
              className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs font-medium text-[var(--secondary)]"
            >
              {safeIndex + 1} / {total}
            </span>
          ) : null}
          {current.kind === 'multi' ? (
            <span className="text-xs text-[var(--muted)]">可多选</span>
          ) : null}
        </div>
        <button
          type="button"
          disabled={disabled}
          data-testid="coach-followup-hint"
          onClick={() => onSend('我不确定，请给我一点提示，不要直接给答案。')}
          className="inline-flex shrink-0 items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs font-normal text-[var(--secondary)] transition-colors duration-[var(--duration-micro)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50"
        >
          <Icon icon={HelpCircle} className="size-3.5" iconClassName="size-3.5" />
          不确定，给我提示
        </button>
      </div>

      {current.prompt ? (
        <p data-testid="coach-followup-prompt" className="text-xs font-medium leading-5 text-[var(--ink)]">
          {current.prompt}
        </p>
      ) : null}

      {current.kind === 'text' ? (
        <textarea
          ref={textInputRef}
          rows={2}
          disabled={disabled}
          data-testid="coach-followup-text-input"
          aria-label={current.prompt || '输入你的想法'}
          placeholder={current.placeholder ?? '用自己的话简单说说…'}
          value={currentAnswer.text}
          onChange={(event) => {
            updateAnswer(current.id, { selectedKeys: [], text: event.target.value, skipped: false })
          }}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation()
              updateAnswer(current.id, EMPTY_ANSWER)
            }
          }}
          className="w-full resize-none rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs leading-5 text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {current.options.map((option) => {
            const active = currentAnswer.selectedKeys.includes(option.key)
            return (
              <button
                key={option.key}
                type="button"
                disabled={disabled}
                title={option.text}
                aria-pressed={active}
                data-testid={`coach-followup-option-${option.key}`}
                onClick={() => toggleOption(option.key)}
                className={
                  active
                    ? 'inline-flex max-w-full items-center gap-1 rounded-control border border-[var(--primary)] bg-[var(--brand-blue-soft)] px-2 py-1 text-left text-xs font-medium text-[var(--primary)] transition-colors duration-[var(--duration-micro)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50'
                    : 'inline-flex max-w-full items-center gap-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-left text-xs font-medium text-[var(--ink)] transition-colors duration-[var(--duration-micro)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] disabled:opacity-50'
                }
              >
                {current.kind === 'multi' && active ? (
                  <Icon icon={Check} className="size-3.5 shrink-0" iconClassName="size-3.5" />
                ) : null}
                <span className="shrink-0 font-semibold">选 {option.key}</span>
                <span className="truncate font-normal text-[var(--secondary)]">{option.shortLabel}</span>
              </button>
            )
          })}
        </div>
      )}

      {showReasonBar ? (
        <div
          data-testid="coach-followup-reason-bar"
          className="space-y-2 border-t border-[var(--border-soft)] pt-2"
        >
          <input
            ref={reasonInputRef}
            type="text"
            value={currentAnswer.text}
            disabled={disabled}
            aria-label={
              singleSelectedKey
                ? `补充选择 ${singleSelectedKey} 的理由`
                : '补充选择的理由'
            }
            placeholder={
              singleSelectedKey
                ? `已选 ${singleSelectedKey}，可补充理由（选填）…`
                : `已选 ${currentAnswer.selectedKeys.join('、')}，可补充理由（选填）…`
            }
            onChange={(event) => {
              updateAnswer(current.id, {
                ...currentAnswer,
                text: event.target.value,
                skipped: false,
              })
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing && !isMultiStep) {
                event.preventDefault()
                handleSendAll()
              } else if (event.key === 'Escape') {
                event.stopPropagation()
                updateAnswer(current.id, EMPTY_ANSWER)
              }
            }}
            className="w-full rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-xs text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          />
        </div>
      ) : null}

      {showSingleFooter ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="primary"
            data-testid="coach-followup-submit"
            disabled={!canSubmit}
            className="h-7 min-h-0 px-3 text-xs"
            onClick={() => handleSendAll()}
          >
            <Icon icon={Send} className="size-3.5" iconClassName="size-3.5" />
            <span>{singleSelectedKey ? `发送「选 ${singleSelectedKey}」` : '发送回答'}</span>
          </Button>
          <Button
            type="button"
            variant="secondary"
            data-testid="coach-followup-fill"
            className="h-7 min-h-0 px-3 text-xs"
            onClick={handleFillAll}
          >
            填入输入框
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="h-7 min-h-0 px-2 text-xs"
            onClick={() => updateAnswer(current.id, EMPTY_ANSWER)}
          >
            取消
          </Button>
        </div>
      ) : null}

      {isMultiStep ? (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-soft)] pt-2">
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              data-testid="coach-followup-prev"
              disabled={safeIndex === 0}
              className="h-7 min-h-0 px-2 text-xs"
              onClick={() => setStepIndex(Math.max(0, safeIndex - 1))}
            >
              <Icon icon={ChevronLeft} className="size-3.5" iconClassName="size-3.5" />
              上一题
            </Button>
            <Button
              type="button"
              variant="ghost"
              data-testid="coach-followup-skip"
              disabled={disabled}
              className="h-7 min-h-0 px-2 text-xs text-[var(--secondary)]"
              onClick={handleSkip}
            >
              跳过本题
            </Button>
          </div>
          <div className="flex items-center gap-2">
            {isLastStep ? (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  data-testid="coach-followup-fill"
                  disabled={answeredCount === 0}
                  className="h-8 min-h-0 px-2 text-xs"
                  onClick={handleFillAll}
                >
                  填入输入框
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  data-testid="coach-followup-submit"
                  disabled={!canSubmit}
                  className="h-7 min-h-0 px-3 text-xs"
                  onClick={() => handleSendAll()}
                >
                  <Icon icon={Send} className="size-3.5" iconClassName="size-3.5" />
                  发送全部回答（{answeredCount}/{total}）
                </Button>
              </>
            ) : (
              <Button
                type="button"
                variant="primary"
                data-testid="coach-followup-next"
                className="h-7 min-h-0 px-3 text-xs"
                onClick={() => setStepIndex(Math.min(total - 1, safeIndex + 1))}
              >
                下一题
                <Icon icon={ChevronRight} className="size-3.5" iconClassName="size-3.5" />
              </Button>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
