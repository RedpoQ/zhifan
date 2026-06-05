import { QuizPlaceholder } from '@/components/quiz/QuizPlaceholder'
import { SourcePanel } from '@/components/source/SourcePanel'
import { mockQuiz } from '@/mock/quiz'

export function WorkspaceQuizPage() {
  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1">
        <QuizPlaceholder title={mockQuiz.title} question={mockQuiz.question} />
      </div>
      <SourcePanel description="测验页右侧原文出处区域已预留，用于后续接入关联文档与阅读器跳转。" />
    </div>
  )
}
