import { useId, useState, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

type StepCardProps = {
  count: number
  initialIndex?: number
  children: (index: number) => ReactNode
}

export function StepCard({ count, initialIndex = 0, children }: StepCardProps) {
  const [index, setIndex] = useState(initialIndex)
  const step = Math.min(index, count - 1)
  if (step < 0) return null

  return (
    <div className="min-w-0 space-y-3">
      {children(step)}
      {count > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p aria-live="polite" className="text-xs tabular-nums text-[var(--secondary)]">
            第 {step + 1} / {count} 步
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              className="min-h-8 px-3 py-1 text-xs"
              disabled={step === 0}
              onClick={() => setIndex(step - 1)}
            >
              上一步
            </Button>
            <Button
              type="button"
              className="min-h-8 px-3 py-1 text-xs"
              disabled={step === count - 1}
              onClick={() => setIndex(step + 1)}
            >
              下一步
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

const feedbackText = {
  correct: '答对了',
  wrong: '答案不匹配，可对照本段后再试。',
  empty: '再想想，填一个答案试试。',
}

type MicroBlankProps = { prompt: string; answers: readonly string[] }

function normalizeAnswer(answer: string) {
  return answer.normalize('NFKC').trim()
}

export function MicroBlank({ prompt, answers }: MicroBlankProps) {
  const inputId = useId()
  const [answer, setAnswer] = useState('')
  const [feedback, setFeedback] = useState<keyof typeof feedbackText | null>(null)

  return (
    <form
      className="mt-3 min-w-0 space-y-2 border-t border-[var(--border)] pt-3 text-sm"
      onSubmit={(event) => {
        event.preventDefault()
        const submitted = normalizeAnswer(answer)
        const matches = answers.some((value) => normalizeAnswer(value) === submitted)
        setFeedback(!submitted ? 'empty' : matches ? 'correct' : 'wrong')
      }}
    >
      <label htmlFor={inputId} className="block break-words text-[var(--ink)]">{prompt}</label>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          id={inputId}
          className="min-w-0 flex-1 basis-36"
          value={answer}
          maxLength={80}
          autoComplete="off"
          onChange={(event) => {
            setAnswer(event.target.value)
            setFeedback(null)
          }}
        />
        <Button type="submit" className="min-h-8 px-3 py-1 text-xs">核对答案</Button>
      </div>
      <p role="status" className="text-xs text-[var(--secondary)]">
        {feedback && feedbackText[feedback]}
      </p>
    </form>
  )
}
