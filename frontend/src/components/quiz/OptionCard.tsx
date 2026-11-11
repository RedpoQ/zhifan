import { cn } from '@/lib/utils'
import type { QuizOption } from '@/lib/api-types'

type OptionCardProps = {
  option: QuizOption
  selected?: boolean
}

export function OptionCard({ option, selected = false }: OptionCardProps) {
  return (
    <button
      type="button"
      className={cn(
        'flex w-full items-start gap-4 rounded-card border bg-[var(--panel-bg)] px-4 py-4 text-left transition-colors',
        selected
          ? 'border-[var(--border-green)] bg-[var(--success-bg)]'
          : 'border-[var(--border)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-soft)]/55',
      )}
    >
      <span
        className={cn(
          'mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-sm font-semibold',
          selected
            ? 'border-[var(--primary)] bg-[var(--panel-bg)] text-[var(--primary-dark)]'
            : 'border-[var(--border-strong)] bg-[var(--panel-bg)] text-[var(--secondary)]',
        )}
      >
        {option.key}
      </span>
      <span className="text-base leading-8 text-[var(--ink)]">{option.text}</span>
    </button>
  )
}
