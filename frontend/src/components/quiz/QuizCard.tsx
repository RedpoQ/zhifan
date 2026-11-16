import { PencilLine } from 'lucide-react'

import { OptionCard } from '@/components/quiz/OptionCard'
import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import type { QuizResponse } from '@/lib/api-types'

type QuizCardProps = {
  quiz: QuizResponse
}

export function QuizCard({ quiz }: QuizCardProps) {
  return (
    <section className={`${SURFACE_SECTION} p-6`}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-3xl font-semibold text-[var(--ink)]">{quiz.title}</p>
          <p className="mt-2 text-base text-[var(--secondary)]">{quiz.description}</p>
        </div>
      </div>

      <div className={`${SURFACE_BLOCK} mt-8 p-6`}>
        <div className="flex items-start justify-between gap-4">
          <p className="max-w-3xl text-3xl font-semibold text-[var(--ink)]">
            {quiz.question}
          </p>
          <span className="shrink-0 rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] px-4 py-2 text-sm text-[var(--secondary)]">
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
            <Button variant="primary" type="button" className="px-6 py-3 text-base">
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
