import { cn } from '@/lib/utils'

type CitationMarkerProps = {
  index: number
  inline?: boolean
}

export function CitationMarker({ index, inline = false }: CitationMarkerProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-lg bg-[var(--citation-bg)] px-2.5 py-1 text-sm font-medium text-[var(--citation-text)]',
        inline ? 'align-middle' : '',
      )}
    >
      [出处 {index}]
    </span>
  )
}
