import { SourceCard } from '@/components/source/SourceCard'
import { Button } from '@/components/ui/button'
import { ArrowUpRight, FileText } from 'lucide-react'
import type { SourceResponse } from '@/lib/api-types'

type SourcePanelProps = {
  title?: string
  description?: string
  empty?: boolean
  sources?: SourceResponse[]
  showRelatedDocument?: boolean
}

export function SourcePanel({
  title = '原文出处',
  description,
  empty = false,
  sources = [],
  showRelatedDocument = false,
}: SourcePanelProps) {
  const relatedSource = sources[0]

  return (
    <aside className="rounded-[28px] border border-[var(--border)] bg-white p-6 shadow-[0_14px_32px_rgba(17,24,39,0.05)] xl:sticky xl:top-24 xl:w-[22rem]">
      <div className="flex items-center justify-between border-b border-[var(--border)] pb-4">
        <p className="text-base font-semibold text-[var(--ink)]">{title}</p>
      </div>

      {empty ? (
        <div className="pt-6">
          <div className="space-y-4">
            <div className="h-4 w-3/4 rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-full rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-5/6 rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-full rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-2/3 rounded-full bg-[var(--surface-soft)]" />
          </div>

          <div className="mt-8 border-l-4 border-[var(--primary)] bg-[var(--success-bg)]/70 px-4 py-5">
            <p className="text-base leading-8 text-[var(--primary-dark)]">{description}</p>
          </div>

          <div className="mt-8 space-y-4">
            <div className="h-4 w-4/5 rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-full rounded-full bg-[var(--surface-soft)]" />
            <div className="h-4 w-3/4 rounded-full bg-[var(--surface-soft)]" />
          </div>
        </div>
      ) : sources.length > 0 ? (
        <div className="mt-5 space-y-4">
          {sources.map((source, index) => (
            <SourceCard key={source.id} index={index + 1} source={source} />
          ))}

          {showRelatedDocument && relatedSource ? (
            <div className="pt-3">
              <p className="mb-3 text-sm font-semibold text-[var(--secondary)]">关联文档</p>
              <div className="rounded-[20px] border border-[var(--border)] bg-white p-4 shadow-[0_10px_24px_rgba(17,24,39,0.04)]">
                <div className="flex items-start gap-3">
                  <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-[var(--border)] bg-[var(--surface-soft)] text-[var(--primary-dark)]">
                    <FileText className="h-5 w-5" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-[var(--ink)]">
                      {relatedSource.documentTitle}
                    </p>
                    <p className="mt-2 text-sm text-[var(--secondary)]">
                      第 {relatedSource.page} 页
                      {relatedSource.section ? ` · ${relatedSource.section}` : ''}
                    </p>
                  </div>
                </div>
              </div>

              <Button
                type="button"
                variant="secondary"
                className="mt-4 w-full justify-center gap-2 rounded-2xl py-3 text-base text-[var(--primary-dark)]"
              >
                <ArrowUpRight className="h-4 w-4" />
                在阅读器中打开
              </Button>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{description}</p>
      )}
    </aside>
  )
}
