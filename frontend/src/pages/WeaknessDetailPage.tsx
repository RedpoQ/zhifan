import { ArrowLeft } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { weaknessItems } from '@/mock/study'

export function WeaknessDetailPage() {
  const params = useParams()
  const item = weaknessItems.find((entry) => entry.id === params.id) ?? weaknessItems[0]

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <Button asChild variant="secondary" className="gap-2">
          <Link to="/weakness">
            <ArrowLeft className="h-4 w-4" />
            返回未掌握点
          </Link>
        </Button>
        <p className="mt-5 text-sm font-medium text-[var(--primary-dark)]">复习详情</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{item.unitTitle}</h1>
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{item.question}</p>
      </section>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="space-y-6">
          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">你的答案</p>
            <p className="mt-4 rounded-[22px] border border-[var(--error-border)] bg-[var(--error-bg)] px-5 py-5 text-sm leading-7 text-[var(--error-text)]">
              {item.userAnswer}
            </p>
          </article>

          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">标准要点</p>
            <ul className="mt-4 space-y-3 text-sm leading-7 text-[var(--secondary)]">
              {item.standardPoints.map((point) => (
                <li
                  key={point}
                  className="rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
                >
                  {point}
                </li>
              ))}
            </ul>
          </article>
        </section>

        <section className="space-y-6">
          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">错误原因</p>
            <p className="mt-4 text-sm leading-7 text-[var(--secondary)]">{item.errorReason}</p>
            <div className="mt-5 rounded-[18px] border border-[var(--border-green)] bg-[var(--success-bg)] px-4 py-4 text-sm leading-7 text-[var(--primary-dark)]">
              当前复习状态：{item.reviewStatus}
            </div>
          </article>

          <article className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
            <p className="text-base font-semibold text-[var(--ink)]">原文依据</p>
            <div className="mt-4 space-y-4">
              {item.sourceRefs.map((source) => (
                <div
                  key={source.id}
                  className="rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
                >
                  <p className="text-sm font-medium text-[var(--primary-dark)]">
                    第 {source.page} 页{source.section ? ` · ${source.section}` : ''}
                  </p>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{source.excerpt}</p>
                </div>
              ))}
            </div>
          </article>
        </section>
      </div>
    </div>
  )
}
