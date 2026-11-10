import { ArrowRight, NotebookPen, Sparkles } from 'lucide-react'

import { Button } from '@/components/ui/button'

type ReviewSuggestionCardProps = {
  suggestion: string
  relatedPoints: string[]
}

export function ReviewSuggestionCard({
  suggestion,
  relatedPoints,
}: ReviewSuggestionCardProps) {
  return (
    <section className="rounded-card border border-[var(--border)] bg-white p-6 shadow-card">
      <div className="flex items-center gap-3 text-[var(--error-text)]">
        <NotebookPen className="h-5 w-5" />
        <p className="text-lg font-semibold">复习建议</p>
      </div>

      <div className="mt-5 rounded-card border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5">
        <p className="text-base leading-8 text-[var(--ink)]">{suggestion}</p>
      </div>

      <div className="mt-6">
        <div className="flex items-center gap-3 text-[var(--primary-dark)]">
          <Sparkles className="h-5 w-5" />
          <p className="text-lg font-semibold">相关考点</p>
        </div>
        <div className="mt-4 flex flex-wrap gap-3">
          {relatedPoints.map((point) => (
            <span
              key={point}
              className="rounded-xl bg-[var(--citation-bg)] px-3 py-2 text-sm font-medium text-[var(--citation-text)]"
            >
              {point}
            </span>
          ))}
        </div>
      </div>

      <div className="mt-8 flex justify-center">
        <Button type="button" className="gap-2 px-6 py-3 text-base">
          下一题
          <ArrowRight className="h-4 w-4" />
        </Button>
      </div>
    </section>
  )
}
