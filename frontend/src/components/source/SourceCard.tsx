import { ArrowUpRight } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import type { SourceResponse } from '@/lib/api-types'

type SourceCardProps = {
  index: number
  source: SourceResponse
  locationLabel?: string
  hideOpen?: boolean
}

export function SourceCard({ index, source, locationLabel, hideOpen = false }: SourceCardProps) {
  return (
    <article className={`${SURFACE_BLOCK} p-5`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <span className="inline-flex h-8 min-w-8 items-center justify-center rounded-lg bg-[var(--primary)] px-2 text-sm font-semibold text-[var(--on-primary)]">
            {index}
          </span>
          <p className="text-sm font-semibold text-[var(--ink)]">出处 {index}</p>
        </div>
        <p className="text-sm text-[var(--secondary)]" data-source-location-status="present">
          {locationLabel ?? `第 ${source.page} 页`}
        </p>
      </div>

      <div className="mt-4 space-y-3">
        <p className="text-base font-semibold leading-7 text-[var(--ink)]">{source.documentTitle}</p>
        {source.section ? (
          <p className="text-sm text-[var(--secondary)]">{source.section}</p>
        ) : null}
        <p className="text-sm font-medium text-[var(--primary-dark)]">原文片段</p>
        <p className="whitespace-pre-wrap break-words rounded-card bg-[var(--surface-soft)] px-4 py-4 text-sm leading-7 text-[var(--secondary)]">
          {source.excerpt}
        </p>
      </div>

      {!hideOpen && <Button type="button" variant="secondary" className="mt-4 w-full justify-between rounded-2xl">
        <span>在阅读器中打开</span>
        <ArrowUpRight className="h-4 w-4" />
      </Button>}
    </article>
  )
}
