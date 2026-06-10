import { ArrowRight, NotebookPen } from 'lucide-react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { weaknessItems } from '@/mock/study'

export function WeaknessPage() {
  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <p className="text-sm font-medium text-[var(--primary-dark)]">未掌握点</p>
        <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">把错误沉淀成后续复习入口</h1>
        <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
          这里不是简单的错题列表，而是把学习单元、题目、你的答案、标准要点、错误原因和原文依据绑定在一起，方便下一轮复习。
        </p>
      </section>

      <section className="grid gap-4 lg:grid-cols-3">
        {[
          ['待复习', `${weaknessItems.length} 条`, '需要重新回看原文并补足遗漏点'],
          ['来源单元', `${new Set(weaknessItems.map((item) => item.unitId)).size} 个`, '错题与学习单元保持关联'],
          ['原文依据', '全部保留', '复习时可直接回看出处'],
        ].map(([title, value, description]) => (
          <article
            key={title}
            className="rounded-[24px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
          >
            <p className="text-sm font-medium text-[var(--primary-dark)]">{title}</p>
            <p className="mt-3 text-[1.35rem] font-semibold text-[var(--ink)]">{value}</p>
            <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{description}</p>
          </article>
        ))}
      </section>

      <section className="space-y-4">
        {weaknessItems.map((item) => (
          <article
            key={item.id}
            className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]"
          >
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="flex items-center gap-3">
                  <NotebookPen className="h-5 w-5 text-[var(--error-text)]" />
                  <p className="text-base font-semibold text-[var(--ink)]">{item.unitTitle}</p>
                </div>
                <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{item.question}</p>
              </div>
              <span className="rounded-full border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-1 text-xs text-[var(--error-text)]">
                {item.reviewStatus}
              </span>
            </div>

            <div className="mt-5 grid gap-4 lg:grid-cols-2">
              <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
                <p className="text-sm font-medium text-[var(--ink)]">用户答案</p>
                <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{item.userAnswer}</p>
              </div>
              <div className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4">
                <p className="text-sm font-medium text-[var(--ink)]">错误原因</p>
                <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{item.errorReason}</p>
              </div>
            </div>

            <div className="mt-5 flex justify-end">
              <Button asChild className="gap-2">
                <Link to={`/weakness/${item.id}`}>
                  查看复习详情
                  <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
            </div>
          </article>
        ))}
      </section>
    </div>
  )
}
