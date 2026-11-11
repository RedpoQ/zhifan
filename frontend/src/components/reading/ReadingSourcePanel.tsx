import { SourceCard } from '@/components/source/SourceCard'
import { SourcePanel } from '@/components/source/SourcePanel'
import { sourceLabel } from './source-utils'
import type { ReadingResponse } from '@/lib/api-types'

type ReadingSourcePanelProps = {
  reading: ReadingResponse
}

export function ReadingSourcePanel({ reading }: ReadingSourcePanelProps) {
  const allSources = reading.blocks.flatMap((block) =>
    block.sources.map((source, index) => ({
      key: `${block.id}-${index}`,
      index: index + 1,
      locationLabel: sourceLabel(source),
      source: {
        id: `${block.id}-${index}`,
        page: 0,
        documentTitle: reading.documentTitle,
        section: block.section ?? undefined,
        excerpt: source.quote,
      },
    }))
  )

  return (
    <SourcePanel title="原文依据与逻辑位置">
      <div className="mt-5 min-w-0 space-y-4 break-words break-all [overflow-wrap:anywhere]">
        {reading.status === 'PAGE_SCOPE' ? (
          <div className="min-w-0 rounded-xl border border-[var(--warning-border)] bg-[var(--warning-bg)]/70 p-4">
            <p className="break-words break-all [overflow-wrap:anywhere] text-sm text-[var(--warning-text)]">
              页级提取文本；不是精确字符引用，未验证原始字节定位。
            </p>
          </div>
        ) : allSources.length === 0 ? (
          <p className="text-sm text-muted-foreground">该单元修订暂无可验证的引用来源。</p>
        ) : (
          allSources.map(({ key, index, locationLabel, source }) => (
            <div key={key} className="min-w-0 break-words break-all [overflow-wrap:anywhere]">
              <SourceCard
                index={index}
                hideOpen
                locationLabel={locationLabel}
                source={source}
              />
            </div>
          ))
        )}
      </div>
    </SourcePanel>
  )
}
