import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, BookmarkCheck } from 'lucide-react'

import { getWrongQuestions } from '@/lib/api'
import { Button } from '@/components/ui/button'
import type { WrongQuestionListItemResponse } from '@/lib/api-types'

export function WrongQuestionsPage() {
  const [items, setItems] = useState<WrongQuestionListItemResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadItems() {
      try {
        const response = await getWrongQuestions()

        if (active) {
          setItems(response)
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

    void loadItems()

    return () => {
      active = false
    }
  }, [])

  if (loading) {
    return <p className="text-sm text-[var(--secondary)]">正在加载数据...</p>
  }

  if (error) {
    return <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
  }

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
          <p className="text-sm font-medium text-[var(--primary-dark)]">错题列表</p>
          {items.length > 0 ? (
            items.map((item) => (
              <article
                key={item.id}
                className="rounded-[24px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5"
              >
                <h2 className="text-xl font-semibold leading-9 text-[var(--ink)]">{item.question}</h2>
                <div className="mt-4 rounded-[18px] border border-[var(--border)] bg-white px-4 py-4 text-sm leading-7 text-[var(--secondary)]">
                  你上次选择了 {item.userAnswer}，正确答案是 {item.correctAnswer}。可进入复习页查看原理解析、复习建议与原文出处。
                </div>
                <div className="mt-5">
                  <Button asChild type="button" className="rounded-2xl px-6 py-3 text-base">
                    <Link to={`/wrong-questions/${item.id}`} className="inline-flex items-center gap-2">
                      <span>进入错题复习</span>
                      <ArrowRight className="h-4 w-4" />
                    </Link>
                  </Button>
                </div>
              </article>
            ))
          ) : (
            <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4 text-sm leading-7 text-[var(--secondary)]">
              当前还没有可展示的错题记录。
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
