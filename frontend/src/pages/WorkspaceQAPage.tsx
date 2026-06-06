import { AnswerCard } from '@/components/workspace/AnswerCard'
import { QuestionInput } from '@/components/workspace/QuestionInput'
import { SourcePanel } from '@/components/source/SourcePanel'
import { mockQA } from '@/mock/qa'
import { mockSources } from '@/mock/sources'

export function WorkspaceQAPage() {
  const citedSources = mockQA.citations
    .map((citationId) => mockSources.find((source) => source.id === citationId))
    .filter((source): source is (typeof mockSources)[number] => source !== undefined)

  return (
    <div className="space-y-6 xl:flex xl:items-start xl:gap-6 xl:space-y-0">
      <div className="min-w-0 flex-1 space-y-6">
        <section className="rounded-[28px] border border-[var(--border)] bg-[var(--question-bg)] px-6 py-6 shadow-[0_12px_28px_rgba(17,24,39,0.04)] sm:px-8">
          <p className="mb-3 text-sm font-semibold text-[var(--primary-dark)]">用户问题</p>
          <p className="text-[1.55rem] font-medium leading-10 text-[var(--ink)]">{mockQA.question}</p>
        </section>

        <AnswerCard answer={mockQA} />
        <QuestionInput />
      </div>
      <SourcePanel sources={citedSources} />
    </div>
  )
}
