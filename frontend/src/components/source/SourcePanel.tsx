import type { MockSource } from '@/mock/sources'
import { SourceCard } from '@/components/source/SourceCard'

type SourcePanelProps = {
  title?: string
  description?: string
  empty?: boolean
  sources?: MockSource[]
}

export function SourcePanel({
  title = '原文出处',
  description,
  empty = false,
  sources = [],
}: SourcePanelProps) {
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
        </div>
      ) : (
        <p className="mt-3 text-sm leading-7 text-[var(--secondary)]">{description}</p>
      )}
    </aside>
  )
}
