import { ArrowRight, BookOpenText, FileStack, ScanText } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getCurrentDocumentFromStorage } from '@/lib/document-session'
import { fallbackDocument, learningUnits } from '@/mock/study'

const outlineItems = [
  '第一章 学习材料的复杂性',
  '第二章 教学设计原则',
  '第三章 迁移与复习闭环',
]

export function AnalysisPage() {
  const params = useParams()
  const storedDocument = getCurrentDocumentFromStorage()
  const document = storedDocument && storedDocument.id === params.documentId ? storedDocument : fallbackDocument

  return (
    <div className="space-y-6">
      <section className="rounded-[32px] border border-[var(--border)] bg-white px-6 py-7 shadow-[0_18px_38px_rgba(17,24,39,0.05)] sm:px-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-[var(--primary-dark)]">资料分析结果</p>
            <h1 className="mt-2 text-[1.8rem] font-semibold text-[var(--ink)]">{document.title}</h1>
            <p className="mt-3 max-w-3xl text-sm leading-7 text-[var(--secondary)]">
              当前页面先展示文档结构、学习单元概览、重点与难点，再进入学习工作台。自由问答不会作为默认主路径。
            </p>
          </div>
          <Button asChild className="gap-2">
            <Link to={`/study/${document.id}`}>
              进入学习工作台
              <ArrowRight className="h-4 w-4" />
            </Link>
          </Button>
        </div>
      </section>

      <section className="grid gap-4 lg:grid-cols-3">
        {[
          { icon: ScanText, title: '文档结构', value: `${outlineItems.length} 个主章节`, note: `${document.totalPages} 页` },
          { icon: BookOpenText, title: '学习单元', value: `${learningUnits.length} 个学习单元`, note: '均附原文依据' },
          { icon: FileStack, title: '引用片段', value: `${document.chunkCount} 个片段`, note: '用于判定和复习' },
        ].map((item) => {
          const Icon = item.icon
          return (
            <article
              key={item.title}
              className="rounded-[24px] border border-[var(--border)] bg-white px-5 py-5 shadow-[0_14px_32px_rgba(17,24,39,0.04)]"
            >
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--surface-soft)] text-[var(--primary)]">
                <Icon className="h-5 w-5" />
              </div>
              <p className="mt-4 text-base font-semibold text-[var(--ink)]">{item.title}</p>
              <p className="mt-2 text-sm font-medium text-[var(--primary-dark)]">{item.value}</p>
              <p className="mt-1 text-sm text-[var(--secondary)]">{item.note}</p>
            </article>
          )
        })}
      </section>

      <div className="grid gap-6 xl:grid-cols-[0.9fr_1.1fr]">
        <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
          <p className="text-lg font-semibold text-[var(--ink)]">文档结构概览</p>
          <div className="mt-5 space-y-3">
            {outlineItems.map((item, index) => (
              <div
                key={item}
                className="flex items-start gap-3 rounded-[20px] border border-[var(--border)] bg-[var(--surface-soft)] px-4 py-4"
              >
                <span className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-white text-sm font-semibold text-[var(--primary-dark)]">
                  {index + 1}
                </span>
                <div>
                  <p className="text-sm font-medium text-[var(--ink)]">{item}</p>
                  <p className="mt-1 text-sm text-[var(--secondary)]">已提炼关联学习单元与引用片段。</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)]">
          <div className="flex items-center justify-between gap-3">
            <p className="text-lg font-semibold text-[var(--ink)]">学习单元概览</p>
            <span className="rounded-full border border-[var(--border-green)] bg-[var(--success-bg)] px-3 py-1 text-xs text-[var(--primary-dark)]">
              准备进入训练
            </span>
          </div>
          <div className="mt-5 space-y-4">
            {learningUnits.map((unit) => (
              <article
                key={unit.id}
                className="rounded-[22px] border border-[var(--border)] bg-[var(--surface-soft)] px-5 py-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-base font-semibold text-[var(--ink)]">{unit.title}</p>
                  <span className="rounded-full border border-[var(--border)] bg-white px-3 py-1 text-xs text-[var(--secondary)]">
                    {unit.question.type}
                  </span>
                </div>
                <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{unit.summary}</p>
                <div className="mt-4 grid gap-4 lg:grid-cols-2">
                  <div>
                    <p className="text-sm font-medium text-[var(--ink)]">重点</p>
                    <ul className="mt-2 space-y-2 text-sm text-[var(--secondary)]">
                      {unit.keyPoints.slice(0, 2).map((point) => (
                        <li key={point}>• {point}</li>
                      ))}
                    </ul>
                  </div>
                  <div>
                    <p className="text-sm font-medium text-[var(--ink)]">难点</p>
                    <ul className="mt-2 space-y-2 text-sm text-[var(--secondary)]">
                      {unit.difficulties.map((point) => (
                        <li key={point}>• {point}</li>
                      ))}
                    </ul>
                  </div>
                </div>
                <div className="mt-4 rounded-[18px] border border-[var(--border)] bg-white px-4 py-4">
                  <p className="text-sm font-medium text-[var(--primary-dark)]">原文引用摘要</p>
                  <p className="mt-2 text-sm leading-7 text-[var(--secondary)]">{unit.sourceRefs[0]?.excerpt}</p>
                </div>
              </article>
            ))}
          </div>
        </section>
      </div>
    </div>
  )
}
