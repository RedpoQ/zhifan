import type { ConceptMapOverlayObjective, ConceptOverlay } from '@/lib/clients/study-threads'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import { overlayStateLabel } from './concept-map-labels'

const LEGEND_STATES = ['touched', 'learning', 'difficulty', 'untouched'] as const

export function ConceptOverlaySummary({
  objective,
  concepts,
  limitations,
  stamp,
}: {
  objective: ConceptMapOverlayObjective
  concepts: readonly ConceptOverlay[]
  limitations: readonly string[]
  stamp: string
}) {
  const counts = new Map<string, number>()
  for (const concept of concepts) {
    counts.set(concept.state, (counts.get(concept.state) ?? 0) + 1)
  }
  return (
    <section
      aria-label="学习覆盖层摘要"
      data-testid="concept-map-overlay-summary"
      className={`${SURFACE_BLOCK} space-y-2 px-4 py-3 text-xs text-[var(--secondary)]`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-medium text-[var(--ink)]">学习覆盖层（只读）</h2>
        <span data-testid="concept-map-overlay-stamp">
          覆盖层印章 {stamp}
        </span>
      </div>
      <div data-testid="concept-map-overlay-objective" className="space-y-1">
        <p
          data-testid="concept-map-overlay-objective-version"
          data-objective-version-id={objective.objectiveVersionId ?? ''}
          className="text-[var(--ink)]"
        >
          {objective.objectiveVersionId
            ? `当前 ObjectiveVersion ${objective.objectiveVersionId}`
            : '当前工作区尚未关联 ObjectiveVersion'}
        </p>
        {objective.actionText || objective.contentText ? (
          <p>
            {[objective.actionText, objective.contentText].filter(Boolean).join(' · ')}
          </p>
        ) : null}
        <p data-testid="concept-map-overlay-objective-basis">依据：{objective.basis}</p>
        {objective.available ? null : (
          <p
            data-testid="concept-map-overlay-objective-unavailable"
            data-objective-available="false"
            className="text-[var(--warning-text,var(--secondary))]"
          >
            Objective 关联不可用：当前投影没有可用的 ObjectiveVersion，不表示未对齐。
          </p>
        )}
      </div>
      <ul
        data-testid="concept-map-overlay-state-legend"
        className="flex flex-wrap items-center gap-2"
      >
        {LEGEND_STATES.map((state) => (
          <li
            key={state}
            data-testid="concept-map-overlay-state-legend-item"
            data-overlay-state={state}
            className="rounded-full border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1"
          >
            {overlayStateLabel(state)} {counts.get(state) ?? 0}
          </li>
        ))}
      </ul>
      {limitations.length > 0 ? (
        <p data-testid="concept-map-overlay-limitations">
          {limitations.join('；')}
        </p>
      ) : null}
    </section>
  )
}
