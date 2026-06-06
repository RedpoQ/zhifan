import { useEffect, useState } from 'react'

import { getMockQA, getSources, mapQaToViewData } from '@/lib/api'
import { AnswerCard } from '@/components/workspace/AnswerCard'
import { QuestionInput } from '@/components/workspace/QuestionInput'
import { SourcePanel } from '@/components/source/SourcePanel'
import type { QAViewData, SourceResponse } from '@/lib/api-types'

export function WorkspaceQAPage() {
  const [qa, setQa] = useState<QAViewData | null>(null)
  const [sources, setSources] = useState<SourceResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true

    async function loadData() {
      try {
        const [qaResponse, sourcesResponse] = await Promise.all([getMockQA(), getSources()])

        if (active) {
          setQa(mapQaToViewData(qaResponse))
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

  if (error || !qa) {
    return <p className="text-sm text-[var(--error-text)]">数据加载失败，请确认后端服务已启动。</p>
  }

  const citedSources = qa.citations
    .map((citationId) => sources.find((source) => source.id === citationId))
    .filter((source): source is SourceResponse => source !== undefined)

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <section className="rounded-[28px] border border-[var(--border)] bg-[var(--question-bg)] px-6 py-6 shadow-[0_12px_28px_rgba(17,24,39,0.04)] sm:px-8">
          <p className="mb-3 text-sm font-semibold text-[var(--primary-dark)]">用户问题</p>
          <p className="text-[1.55rem] font-medium leading-10 text-[var(--ink)]">{qa.question}</p>
        </section>

        <AnswerCard answer={qa} />
        <QuestionInput />
      </div>
      <SourcePanel sources={citedSources} />
    </div>
  )
}
