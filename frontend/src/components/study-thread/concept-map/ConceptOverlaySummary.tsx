import type { ConceptMapOverlayObjective, ConceptOverlay } from '@/lib/clients/study-threads'
import { Disclosure } from '@/components/ui/collapse'
import { SURFACE_FLAT } from '@/components/ui/surface'
import { overlayStateLabel, overlayStateMarker } from './concept-map-labels'

const LEGEND_STATES = ['untouched', 'touched', 'learning', 'difficulty', 'unavailable'] as const

export function ConceptOverlaySummary({
  objective,
  concepts,
  totalConceptCount,
  limitations,
  stamp,
}: {
  objective: ConceptMapOverlayObjective
  concepts: readonly ConceptOverlay[]
  totalConceptCount?: number
  limitations: readonly string[]
  stamp: string
}) {
  const counts = new Map<string, number>()
  for (const concept of concepts) {
    counts.set(concept.state, (counts.get(concept.state) ?? 0) + 1)
  }
  const unavailableCount =
    totalConceptCount !== undefined ? Math.max(0, totalConceptCount - concepts.length) : 0
  counts.set('unavailable', (counts.get('unavailable') ?? 0) + unavailableCount)

  return (
    <section
      aria-label="学习状态图例"
      data-testid="concept-map-overlay-summary"
      className={`${SURFACE_FLAT} space-y-2 px-4 py-3 text-xs text-[var(--secondary)]`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-medium text-[var(--ink)]">学习状态（只读，不判定掌握）</h2>
          {objective.actionText || objective.contentText ? (
            <p
              data-testid="concept-map-overlay-objective"
              className="mt-1 truncate text-xs text-[var(--secondary)]"
            >
              关联目标：{[objective.actionText, objective.contentText].filter(Boolean).join(' · ')}
            </p>
          ) : objective.available ? null : (
            <p
              data-testid="concept-map-overlay-objective-unavailable"
              data-objective-available="false"
              className="mt-1 text-xs text-[var(--secondary)]"
            >
              学习目标暂不可用：当前没有可关联的学习目标，不表示未对齐。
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
              className={`concept-map-state-pill concept-map-state-pill--${state}`}
            >
              <span aria-hidden="true">{overlayStateMarker(state)}</span>
              <span>
                {overlayStateLabel(state)} {counts.get(state) ?? 0}
              </span>
            </li>
          ))}
        </ul>
      </div>

      <Disclosure
        title="查看技术详情"
        data-testid="concept-map-overlay-tech-details"
        summaryClassName="text-xs text-[var(--secondary)]"
        contentClassName="pt-2 space-y-1 text-xs text-[var(--secondary)]"
      >
        <p data-testid="concept-map-overlay-stamp">状态投影印章：{stamp}</p>
        <p
          data-testid="concept-map-overlay-objective-version"
          data-objective-version-id={objective.objectiveVersionId ?? ''}
        >
          目标版本：{objective.objectiveVersionId ?? '无'}
        </p>
        <p data-testid="concept-map-overlay-objective-basis">关联依据：{objective.basis}</p>
        {limitations.length > 0 ? (
          <p data-testid="concept-map-overlay-limitations">限制说明：{limitations.join('；')}</p>
        ) : null}
      </Disclosure>
    </section>
  )
}
