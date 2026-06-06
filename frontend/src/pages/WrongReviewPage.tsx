import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { AnswerFeedbackCard } from '@/components/wrong-questions/AnswerFeedbackCard'
import { ReviewSuggestionCard } from '@/components/wrong-questions/ReviewSuggestionCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import { mockWrongReview } from '@/mock/quiz'
import { mockSources, mockWrongReviewSource } from '@/mock/sources'

export function WrongReviewPage() {
  const citedSources = mockWrongReview.sourceIds
    .map((sourceId) => {
      if (sourceId === mockWrongReviewSource.id) {
        return mockWrongReviewSource
      }

      return mockSources.find((source) => source.id === sourceId)
    })
    .filter((source): source is typeof mockWrongReviewSource => source !== undefined)

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <div className="flex flex-wrap items-center gap-3 text-[var(--secondary)]">
          <Link
            to="/wrong-questions"
            className="inline-flex items-center gap-2 text-base font-medium text-[var(--secondary)] hover:text-[var(--ink)]"
          >
            <ArrowLeft className="h-5 w-5" />
            返回错题本
          </Link>
          <span className="text-[var(--border-strong)]">|</span>
          <span className="rounded-lg bg-[var(--error-bg)] px-3 py-1 text-sm text-[var(--error-text)]">
            错题复习
          </span>
        </div>

        <AnswerFeedbackCard review={mockWrongReview} />
        <ReviewSuggestionCard
          suggestion={mockWrongReview.reviewSuggestion}
          relatedPoints={mockWrongReview.relatedPoints}
        />
      </div>
      <SourcePanel sources={citedSources} />
    </div>
  )
}
