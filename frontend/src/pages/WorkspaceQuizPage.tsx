import { QuizCard } from '@/components/quiz/QuizCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import { mockQuiz } from '@/mock/quiz'
import { mockQuizSource, mockSources } from '@/mock/sources'

export function WorkspaceQuizPage() {
  const citedSources = mockQuiz.sourceIds
    .map((sourceId) => {
      if (sourceId === mockQuizSource.id) {
        return mockQuizSource
      }

      return mockSources.find((source) => source.id === sourceId)
    })
    .filter((source): source is typeof mockQuizSource => source !== undefined)

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1">
        <QuizCard quiz={mockQuiz} />
      </div>
      <SourcePanel sources={citedSources} showRelatedDocument />
    </div>
  )
}
