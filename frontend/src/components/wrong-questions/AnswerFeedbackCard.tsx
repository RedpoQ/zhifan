import { CircleCheckBig, CircleX, HelpCircle } from 'lucide-react'

import type { QuizOption } from '@/lib/api-types'

type WrongReviewData = {
  question: string
  options: QuizOption[]
  userAnswer: QuizOption['key']
  correctAnswer: QuizOption['key']
  explanation: string
}

type AnswerFeedbackCardProps = {
  review: WrongReviewData
}

function getOptionText(options: QuizOption[], key: QuizOption['key']) {
  return options.find((option) => option.key === key)?.text ?? ''
}

export function AnswerFeedbackCard({ review }: AnswerFeedbackCardProps) {
  const userAnswerText = getOptionText(review.options, review.userAnswer)
  const correctAnswerText = getOptionText(review.options, review.correctAnswer)

  return (
    <section className="rounded-[32px] border border-[var(--border)] bg-white p-6 shadow-[0_16px_34px_rgba(17,24,39,0.05)] sm:p-8">
      <div className="flex items-center gap-3 text-[var(--error-text)]">
        <CircleX className="h-6 w-6" />
        <p className="text-lg font-semibold">回答错误</p>
      </div>

      <div className="mt-6 space-y-6">
        <div className="rounded-[24px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5">
          <div className="flex items-start gap-4">
            <span className="text-[2rem] font-semibold text-[var(--primary)]">Q.</span>
            <p className="text-[1.8rem] font-semibold leading-[1.45] text-[var(--ink)]">
              {review.question}
            </p>
          </div>
        </div>

        <div className="space-y-4">
          <article className="rounded-[22px] border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5">
            <div className="flex items-start gap-4">
              <CircleX className="mt-1 h-7 w-7 shrink-0 text-[var(--error-text)]" />
              <div className="min-w-0">
                <p className="text-xl leading-9 text-[var(--error-text)]">
                  {review.userAnswer}. {userAnswerText}
                </p>
                <span className="mt-3 inline-flex rounded-lg bg-[var(--error-chip-bg)] px-3 py-1 text-sm text-[var(--error-text)]">
                  你的选择
                </span>
              </div>
            </div>
          </article>

          <article className="rounded-[22px] border border-[var(--success-border)] bg-[var(--success-bg)] px-5 py-5">
            <div className="flex items-start gap-4">
              <CircleCheckBig className="mt-1 h-7 w-7 shrink-0 text-[var(--success-text)]" />
              <div className="min-w-0">
                <p className="text-xl leading-9 text-[var(--success-text)]">
                  {review.correctAnswer}. {correctAnswerText}
                </p>
                <span className="mt-3 inline-flex rounded-lg bg-[var(--success-chip-bg)] px-3 py-1 text-sm text-[var(--success-text)]">
                  正确答案
                </span>
              </div>
            </div>
          </article>
        </div>
      </div>

      <div className="mt-8 rounded-[24px] border border-[var(--border-green)] bg-[var(--success-bg)]/75 px-6 py-6">
        <div className="flex items-center gap-3 text-[var(--primary-dark)]">
          <HelpCircle className="h-5 w-5" />
          <p className="text-lg font-semibold">原理解析</p>
        </div>
        <p className="mt-4 text-base leading-8 text-[var(--ink)]">{review.explanation}</p>
      </div>
    </section>
  )
}
