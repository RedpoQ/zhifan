import { useEffect, useState } from 'react'

import { getMockQuiz, getSources } from '@/lib/api'
import { QuizCard } from '@/components/quiz/QuizCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import type { QuizResponse, SourceResponse } from '@/lib/api-types'

export function WorkspaceQuizPage() {
  const [quiz, setQuiz] = useState<QuizResponse | null>(null)
  const [sources, setSources] = useState<SourceResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadData() {
      try {
        const [quizResponse, sourcesResponse] = await Promise.all([getMockQuiz(), getSources()])

        if (active) {
          setQuiz(quizResponse)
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

    void loadData()

    return () => {
      active = false
    }
  }, [])

  if (loading) {
    return <p className="text-sm text-[var(--secondary)]">正在加载数据...</p>
  }

  if (error || !quiz) {
    return <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
  }

  const citedSources = quiz.sourceIds
    .map((sourceId) => sources.find((source) => source.id === sourceId))
    .filter((source): source is SourceResponse => source !== undefined)

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1">
        <QuizCard quiz={quiz} />
      </div>
      <SourcePanel sources={citedSources} showRelatedDocument />
    </div>
  )
}
