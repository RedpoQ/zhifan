import { Bot, Sparkles } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { CitationMarker } from '@/components/source/CitationMarker'
import type { QAViewData } from '@/lib/api-types'

type AnswerCardProps = {
  answer: Pick<QAViewData, 'answerTitle' | 'answerLead' | 'answerHighlight' | 'answerDetails' | 'citations'>
}

export function AnswerCard({ answer }: AnswerCardProps) {
  return (
    <section className="rounded-[32px] border border-[var(--border)] bg-white p-6 shadow-[0_16px_34px_rgba(17,24,39,0.05)] sm:p-8">
      <div className="flex items-center gap-3 text-[var(--primary-dark)]">
        <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[var(--surface-soft)]">
          <Bot className="h-5 w-5" />
        </div>
        <p className="text-lg font-semibold">{answer.answerTitle}</p>
      </div>

      <div className="mt-6 space-y-6 text-[var(--ink)]">
        <p className="text-[1.1rem] leading-9">{answer.answerLead}</p>

        <div className="rounded-[22px] border border-[var(--border-green)] bg-[var(--success-bg)] px-5 py-5">
          <p className="text-lg leading-9 text-[var(--primary-dark)]">{answer.answerHighlight}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {answer.citations.map((citationId, index) => (
              <CitationMarker key={citationId} index={index + 1} />
            ))}
          </div>
        </div>

        <div className="space-y-4">
          {answer.answerDetails.map((detail, index) => (
            <div key={detail} className="flex items-start gap-3">
              <span className="mt-2 h-2.5 w-2.5 shrink-0 rounded-full bg-[var(--primary)]" />
              <p className="leading-8 text-[var(--ink)]">
                {detail}{' '}
                {answer.citations[index + 1] ? <CitationMarker index={index + 2} inline /> : null}
              </p>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-8 flex items-center justify-between gap-4 border-t border-[var(--border)] pt-6">
        <div className="flex items-center gap-3 text-sm text-[var(--muted)]">
          <Sparkles className="h-4 w-4 text-[var(--primary)]" />
          <span>当前结果来自本地 mock API。</span>
        </div>
        <Button type="button" className="gap-2">
          <Sparkles className="h-4 w-4" />
          生成一道单选题
        </Button>
      </div>
    </section>
  )
}
