import { Link } from 'react-router-dom'
import { ArrowRight, BookmarkCheck } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { mockWrongReview } from '@/mock/quiz'

export function WrongQuestionsPage() {
  return (
    <div className="mx-auto max-w-[980px] space-y-6">
      <section className="rounded-[30px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)] sm:p-8">
        <div className="flex items-start gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary-dark)]">
            <BookmarkCheck className="h-6 w-6" />
          </div>
          <div className="space-y-2">
            <h1 className="text-[1.85rem] font-semibold text-[var(--ink)]">错题本</h1>
            <p className="max-w-2xl text-sm leading-7 text-[var(--secondary)]">
              当前保留轻量入口，用于进入单条错题复习页并回看原文出处。
            </p>
          </div>
        </div>
      </section>

      <section className="rounded-[30px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)] sm:p-8">
        <div className="space-y-4">
          <p className="text-sm font-medium text-[var(--primary-dark)]">最近一条错题</p>
          <h2 className="text-xl font-semibold leading-9 text-[var(--ink)]">
            {mockWrongReview.question}
          </h2>
          <div className="flex flex-wrap gap-3">
            {mockWrongReview.relatedPoints.map((point) => (
              <span
                key={point}
                className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1 text-sm text-[var(--secondary)]"
              >
                {point}
              </span>
            ))}
          </div>
          <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4 text-sm leading-7 text-[var(--secondary)]">
            你上次选择了 {mockWrongReview.userAnswer}，正确答案是 {mockWrongReview.correctAnswer}。
            可进入复习页查看原理解析、复习建议与原文出处。
          </div>
        </div>

        <div className="mt-6">
          <Button asChild type="button" className="rounded-2xl px-6 py-3 text-base">
            <Link to={`/wrong-questions/${mockWrongReview.id}`} className="inline-flex items-center gap-2">
              <span>进入错题复习</span>
              <ArrowRight className="h-4 w-4" />
            </Link>
          </Button>
        </div>
      </section>
    </div>
  )
}
