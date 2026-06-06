import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { WrongQuestionPlaceholder } from '@/components/wrong-questions/WrongQuestionPlaceholder'
import { mockWrongReview } from '@/mock/quiz'

export function WrongQuestionsPage() {
  return (
    <div className="space-y-6">
      <WrongQuestionPlaceholder
        title="错题本"
        description={`当前可进入单条错题复习页。示例题目：${mockWrongReview.question}`}
      />
      <div>
        <Button asChild type="button" className="rounded-2xl px-6 py-3 text-base">
          <Link to={`/wrong-questions/${mockWrongReview.id}`}>进入错题复习</Link>
        </Button>
      </div>
    </div>
  )
}
