import { WrongQuestionPlaceholder } from '@/components/wrong-questions/WrongQuestionPlaceholder'
import { mockWrongReview } from '@/mock/quiz'

export function WrongQuestionsPage() {
  return (
    <WrongQuestionPlaceholder
      title="错题本"
      description={`当前已接入错题本导航高亮和统一卡片布局。示例题目：${mockWrongReview.question}`}
    />
  )
}
