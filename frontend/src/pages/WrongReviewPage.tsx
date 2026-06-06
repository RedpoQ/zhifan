import { useEffect, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { getSources, getWrongQuestion } from '@/lib/api'
import { AnswerFeedbackCard } from '@/components/wrong-questions/AnswerFeedbackCard'
import { ReviewSuggestionCard } from '@/components/wrong-questions/ReviewSuggestionCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import type { SourceResponse, WrongQuestionDetailResponse } from '@/lib/api-types'

export function WrongReviewPage() {
  const { id = '' } = useParams()
  const [review, setReview] = useState<WrongQuestionDetailResponse | null>(null)
  const [sources, setSources] = useState<SourceResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadData() {
      try {
        const [reviewResponse, sourcesResponse] = await Promise.all([getWrongQuestion(id), getSources()])

        if (active) {
          setReview(reviewResponse)
          setSources(sourcesResponse)
          setError(false)
        }
      } catch {
        if (active) {
          setError(true)
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    if (id) {
      void loadData()
      return () => {
        active = false
      }
    }

    setLoading(false)
    setError(true)

    return () => {
      active = false
    }
  }, [id])

  if (loading) {
    return <p className="text-sm text-[var(--secondary)]">正在加载数据...</p>
  }

  if (error || !review) {
    return <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
  }

  const citedSources = review.sourceIds
    .map((sourceId) => sources.find((source) => source.id === sourceId))
    .filter((source): source is SourceResponse => source !== undefined)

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

        <AnswerFeedbackCard review={review} />
        <ReviewSuggestionCard
          suggestion={review.reviewSuggestion}
          relatedPoints={review.relatedPoints}
        />
      </div>
      <SourcePanel sources={citedSources} />
    </div>
  )
}
