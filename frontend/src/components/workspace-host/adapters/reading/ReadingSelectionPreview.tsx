/**
 * Preview of one reading selection before anything is sent (V4 A02-1).
 *
 * The user sees exactly the quote and provenance that will travel with the
 * question; cancel closes the preview without calling the Agent, and confirm
 * asks the Agent with this descriptor as the controlled selection context.
 */

import { Button } from '@/components/ui/button'
import {
  describeSelectionOrigin,
  type ReadingSelectionPreview as ReadingSelection,
} from '@/lib/workspace/reading-selection'

export type ReadingSelectionPreviewProps = {
  selection: ReadingSelection
  question: string
  onQuestionChange: (value: string) => void
  sending: boolean
  error: string | null
  onConfirm: () => void
  onCancel: () => void
  /** 「摘录到笔记」：显式动作，不自动写库（#1186）。 */
  onExcerpt: () => void
  excerpting: boolean
  excerptError: string | null
}

export function ReadingSelectionPreview({
  selection,
  question,
  onQuestionChange,
  sending,
  error,
  onConfirm,
  onCancel,
  onExcerpt,
  excerpting,
  excerptError,
}: ReadingSelectionPreviewProps) {
  const origin = describeSelectionOrigin(selection)
  return (
    <section
      data-testid="reading-selection-preview"
      data-reading-selection-preview=""
      aria-label="选区预览"
      className="shrink-0 space-y-2 border-t border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-xs"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-[var(--ink)]">选区预览（确认后才会发送）</h2>
        <p data-testid="reading-selection-origin" className="text-[var(--secondary)]">
          {origin.join(' · ')}
        </p>
      </div>
      <blockquote
        data-testid="reading-selection-quote"
        className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-[var(--border)] bg-[var(--surface-soft)] p-2 leading-5 text-[var(--ink)]"
      >
        {selection.quote}
      </blockquote>
      <label className="flex flex-col gap-1 text-[var(--secondary)]">
        要问教练的话
        <input
          type="text"
          data-testid="reading-selection-question"
          value={question}
          onChange={(event) => onQuestionChange(event.target.value)}
          disabled={sending}
          className="w-full rounded-control border border-[var(--field-border)] bg-[var(--paper)] px-2 py-1.5 text-sm text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
        />
      </label>
      {error ? (
        <p role="alert" data-testid="reading-selection-error" className="text-[var(--error-text)]">
          {error}
        </p>
      ) : null}
      {excerptError ? (
        <p role="alert" data-testid="reading-excerpt-error" className="text-[var(--error-text)]">
          {excerptError}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="primary"
          className="min-h-8 px-3 text-xs"
          data-testid="reading-selection-excerpt"
          disabled={sending || excerpting}
          onMouseDown={(event) => event.preventDefault()}
          onClick={onExcerpt}
        >
          {excerpting ? '摘录中…' : '摘录到笔记'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          className="min-h-8 px-3 text-xs"
          disabled={sending || excerpting || !question.trim()}
          onMouseDown={(event) => event.preventDefault()}
          onClick={onConfirm}
        >
          {sending ? '发送中…' : '确认并问教练'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          className="min-h-8 px-3 text-xs"
          disabled={sending || excerpting}
          onMouseDown={(event) => event.preventDefault()}
          onClick={onCancel}
        >
          取消
        </Button>
      </div>
    </section>
  )
}
