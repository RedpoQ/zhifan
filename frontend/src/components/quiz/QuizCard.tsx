import { PencilLine } from 'lucide-react'

import { OptionCard } from '@/components/quiz/OptionCard'
import { Button } from '@/components/ui/button'
import type { QuizResponse } from '@/lib/api-types'

type QuizCardProps = {
  quiz: QuizResponse
}

export function QuizCard({ quiz }: QuizCardProps) {
  return (
    <section className="rounded-[32px] border border-[var(--border)] bg-white p-6 shadow-[0_16px_34px_rgba(17,24,39,0.05)] sm:p-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-[2rem] font-semibold text-[var(--ink)]">{quiz.title}</p>
          <p className="mt-2 text-base text-[var(--secondary)]">{quiz.description}</p>
        </div>
      </div>

      <div className="mt-8 rounded-[28px] border border-[var(--border)] bg-[var(--surface-soft)]/55 p-6">
        <div className="flex items-start justify-between gap-4">
          <p className="max-w-3xl text-[1.9rem] font-semibold leading-[1.45] text-[var(--ink)]">
            {quiz.question}
          </p>
          <span className="shrink-0 rounded-2xl border border-[var(--border)] bg-white px-4 py-2 text-sm text-[var(--secondary)]">
            {quiz.progressText}
          </span>
        </div>

        <div className="mt-8 space-y-3">
          {quiz.options.map((option) => (
            <OptionCard
              key={option.key}
              option={option}
              selected={quiz.selectedOption === option.key}
            />
          ))}
        </div>

        <div className="mt-8 border-t border-[var(--border)] pt-6">
          <div className="flex justify-end">
            <Button type="button" className="rounded-2xl px-8 py-3 text-base">
              提交答案
            </Button>
          </div>
        </div>
      </div>

      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        <Button type="button" variant="secondary" className="rounded-2xl py-3 text-base">
          跳过此题
        </Button>
        <Button type="button" variant="secondary" className="gap-2 rounded-2xl py-3 text-base">
          <PencilLine className="h-4 w-4" />
          编辑题目
        </Button>
      </div>
    </section>
  )
}
