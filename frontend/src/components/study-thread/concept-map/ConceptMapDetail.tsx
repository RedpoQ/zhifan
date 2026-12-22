import type {
  ConceptCandidate,
  ConceptCandidateSource,
  ConceptOverlay,
  ConceptRelationCandidate,
} from '@/lib/clients/study-threads'
import { ConceptOverlayDetail } from './ConceptOverlayDetail'
import {
  formatLocator,
  formatRevision,
  groupSources,
  originLabel,
  relationTypeLabel,
  uncertaintyBasisLabel,
  uncertaintyStateLabel,
} from './concept-map-labels'

function SourceList({ sources }: { sources: readonly ConceptCandidateSource[] }) {
  if (sources.length === 0) {
    return (
      <p className="text-xs leading-relaxed text-[var(--secondary)]">
        没有资料来源；无来源候选仍然合法，并保持未确认。
      </p>
    )
  }
  const groups = groupSources(sources)
  return (
    <div className="space-y-2">
      <p data-testid="concept-map-source-summary" className="text-xs font-medium text-[var(--secondary)]">
        跨 {groups.length} 类来源 · 共 {sources.length} 条
      </p>
      {groups.map((group) => (
        <div
          key={group.sourceType}
          data-testid="concept-map-source-group"
          data-source-type={group.sourceType}
          className="rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] p-2"
        >
          <p className="flex flex-wrap items-center gap-2 text-xs font-medium text-[var(--ink)]">
            <span>{group.label}</span>
            <code className="text-xs text-[var(--secondary)]">{group.sourceType}</code>
            <span className="text-[var(--secondary)]">· {group.items.length} 条</span>
          </p>
          <ul className="mt-1 space-y-1">
            {group.items.map((source, index) => (
              <li
                key={`${group.sourceType}-${index}-${String(source.revision)}`}
                className="break-all text-xs leading-relaxed text-[var(--secondary)]"
              >
                {formatRevision(source.revision)} · {formatLocator(source.locator)}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  )
}

function UncertaintyBlock({
  state,
  basis,
  confirmed,
}: {
  state: string
  basis: string
  confirmed: boolean
}) {
  return (
    <p data-testid="concept-map-detail-uncertainty" className="text-xs text-[var(--secondary)]">
      不确定性：{uncertaintyStateLabel(state, confirmed)}（{uncertaintyBasisLabel(basis)}）
    </p>
  )
}

export function ConceptMapDetail({
  concept,
  relation,
  overlay,
  threadId,
}: {
  concept: ConceptCandidate | null
  relation: ConceptRelationCandidate | null
  overlay?: ConceptOverlay | null
  threadId?: string
}) {
  if (concept) {
    const stateLabel = uncertaintyStateLabel(concept.uncertainty.state, concept.confirmed)
    return (
      <section
        aria-label="概念节点详情"
        data-testid="concept-map-detail"
        className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="space-y-1">
          <p className="text-xs font-medium uppercase tracking-wide text-[var(--secondary)]">
            Concept 候选
          </p>
          <h3 className="text-base font-semibold text-[var(--ink)]">{concept.label}</h3>
          {concept.description ? (
            <p className="text-xs leading-relaxed text-[var(--secondary)]">{concept.description}</p>
          ) : null}
        </header>
        <div className="flex flex-wrap gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            className="rounded-full border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)]"
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(concept.origin)}
          </span>
          {concept.proposedBy.length > 0 ? (
            <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
              提议方：{concept.proposedBy.join('、')}
            </span>
          ) : null}
        </div>
        <UncertaintyBlock
          state={concept.uncertainty.state}
          basis={concept.uncertainty.basis}
          confirmed={concept.confirmed}
        />
        {overlay && threadId ? (
          <ConceptOverlayDetail overlay={overlay} threadId={threadId} />
        ) : (
          <p
            data-testid="concept-map-overlay-unavailable"
            data-overlay-state="unavailable"
            className="rounded-control border border-dotted border-[var(--border)] px-2 py-1 text-xs leading-relaxed text-[var(--secondary)]"
          >
            覆盖状态不可用：当前投影没有该 Concept 的活动与观察事实，不表示未掌握。
          </p>
        )}
        <div className="space-y-1">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={concept.sources} />
        </div>
      </section>
    )
  }

  if (relation) {
    const stateLabel = uncertaintyStateLabel(relation.uncertainty.state, relation.confirmed)
    return (
      <section
        aria-label="关系边详情"
        data-testid="concept-map-detail"
        className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4"
      >
        <header className="space-y-1">
          <p className="text-xs font-medium uppercase tracking-wide text-[var(--secondary)]">
            Relation 候选
          </p>
          <h3 className="text-base font-semibold text-[var(--ink)]">
            {relation.fromLabel} → {relation.toLabel}
          </h3>
          <p className="text-xs leading-relaxed text-[var(--secondary)]">{relation.expression}</p>
        </header>
        <div className="flex flex-wrap gap-2 text-xs">
          <span
            data-testid="concept-map-detail-status"
            className="rounded-full border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)]"
          >
            {stateLabel}
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            关系类型：{relationTypeLabel(relation.relationType)}（{relation.relationType}）
          </span>
          <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
            {originLabel(relation.origin)}
          </span>
          {relation.proposedBy.length > 0 ? (
            <span className="rounded-full bg-[var(--surface-soft)] px-2 py-1 text-[var(--secondary)]">
              提议方：{relation.proposedBy.join('、')}
            </span>
          ) : null}
        </div>
        <UncertaintyBlock
          state={relation.uncertainty.state}
          basis={relation.uncertainty.basis}
          confirmed={relation.confirmed}
        />
        <div className="space-y-1">
          <h4 className="text-xs font-medium text-[var(--ink)]">来源</h4>
          <SourceList sources={relation.sources} />
        </div>
      </section>
    )
  }

  return (
    <section
      aria-label="概念地图详情"
      data-testid="concept-map-detail"
      className="rounded-card border border-[var(--border-soft)] bg-[var(--surface-soft)] p-4"
    >
      <p className="text-xs leading-relaxed text-[var(--secondary)]">
        选择一个 Concept 节点或 Relation 边，查看跨来源、来源数量与不确定性。
      </p>
    </section>
  )
}
