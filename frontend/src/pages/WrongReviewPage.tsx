import { SourcePanel } from '@/components/source/SourcePanel'
import { WrongQuestionPlaceholder } from '@/components/wrong-questions/WrongQuestionPlaceholder'
import { mockWrongReview } from '@/mock/quiz'

export function WrongReviewPage() {
  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1">
        <WrongQuestionPlaceholder
          title="错题复习"
          description={`当前示例错误选项：${mockWrongReview.userAnswer}；正确答案：${mockWrongReview.correctAnswer}。`}
        />
      </div>
      <SourcePanel description="错题反馈页右侧原文出处区域已预留，用于后续展示相关考点和原文片段。" />
    </div>
  )
}
