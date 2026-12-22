import type { KeyboardEvent } from 'react'

import type {
  ConceptCandidate,
  ConceptOverlay,
  ConceptRelationCandidate,
} from '@/lib/clients/study-threads'
import {
  overlayStateLabel,
  relationTypeLabel,
  relationTypeTone,
  uncertaintyStateLabel,
  uncertaintyTone,
} from './concept-map-labels'
import {
  CONCEPT_MAP_HEIGHT,
  CONCEPT_MAP_WIDTH,
  layoutConceptMap,
  type ConceptNodePosition,
} from './map-layout'
import './concept-map.css'

export type ConceptMapSelection =
  | { kind: 'concept'; id: string }
  | { kind: 'relation'; id: string }
  | null

type EdgeGeometry = {
  path: string
  labelX: number
  labelY: number
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

function edgeGeometry(
  from: ConceptNodePosition,
  to: ConceptNodePosition,
  offsetSign: number,
): EdgeGeometry {
  const middleX = (from.x + to.x) / 2
  const middleY = (from.y + to.y) / 2
  const deltaX = to.x - from.x
  const deltaY = to.y - from.y
  const length = Math.hypot(deltaX, deltaY) || 1
  const curve = Math.min(52, length * 0.16) * offsetSign
  const controlX = middleX + (-deltaY / length) * curve
  const controlY = middleY + (deltaX / length) * curve
  const labelX = (from.x + 2 * controlX + to.x) / 4
  const labelY = (from.y + 2 * controlY + to.y) / 4
  return {
    path: `M ${from.x} ${from.y} Q ${controlX} ${controlY} ${to.x} ${to.y}`,
    labelX: clamp(labelX, 120, CONCEPT_MAP_WIDTH - 120),
    labelY: clamp(labelY, 28, CONCEPT_MAP_HEIGHT - 28),
  }
}

function activateOnKeyboard(event: KeyboardEvent<SVGGElement>, action: () => void) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    action()
  }
}

export function ConceptMapCanvas({
  concepts,
  relations,
  selection,
  onSelect,
  overlayByConcept,
  focusConceptId = null,
}: {
  concepts: readonly ConceptCandidate[]
  relations: readonly ConceptRelationCandidate[]
  selection: ConceptMapSelection
  onSelect: (selection: ConceptMapSelection) => void
  overlayByConcept?: ReadonlyMap<string, ConceptOverlay>
  focusConceptId?: string | null
}) {
  const positions = layoutConceptMap(concepts, focusConceptId)

  return (
    <div
      className="concept-map-stage"
      role="group"
      aria-label="概念地图画布"
      data-testid="concept-map-canvas"
      data-focus-concept-id={focusConceptId ?? ''}
    >
      <svg
        className="concept-map-edges"
        viewBox={`0 0 ${CONCEPT_MAP_WIDTH} ${CONCEPT_MAP_HEIGHT}`}
        preserveAspectRatio="none"
        role="group"
        aria-label="概念关系边"
      >
        {relations.map((relation, index) => {
          const from = positions.get(relation.fromConceptId)
          const to = positions.get(relation.toConceptId)
          if (!from || !to) return null
          const geometry = edgeGeometry(from, to, index % 2 === 0 ? 1 : -1)
          const selected = selection?.kind === 'relation' && selection.id === relation.id
          const stateLabel = uncertaintyStateLabel(relation.uncertainty.state, relation.confirmed)
          const tone = uncertaintyTone(relation.uncertainty.state, relation.confirmed)
          const typeTone = relationTypeTone(relation.relationType)
          const relationLabel = relation.expression || relation.relationType
          const activate = () => onSelect({ kind: 'relation', id: relation.id })
          return (
            <g
              key={relation.id}
              role="button"
              tabIndex={0}
              aria-pressed={selected}
              aria-label={`关系：${relation.fromLabel} → ${relation.toLabel}，${relationLabel}，关系类型 ${relationTypeLabel(relation.relationType)}，${stateLabel}，${relation.sources.length} 个来源`}
              data-testid="concept-relation"
              data-relation-id={relation.id}
              data-relation-type={relation.relationType}
              data-relation-type-tone={typeTone}
              data-relation-state={relation.status}
              data-uncertainty-tone={tone}
              data-confirmed={String(relation.confirmed)}
              data-selected={selected ? 'true' : 'false'}
              className={`concept-map-relation concept-map-relation--${typeTone} ${
                relation.confirmed ? '' : 'concept-map-relation--unconfirmed'
              }`}
              onClick={activate}
              onKeyDown={(event) => activateOnKeyboard(event, activate)}
            >
              <path className="concept-map-relation-path" d={geometry.path} />
              <text
                className="concept-map-relation-label"
                data-testid="concept-relation-label"
                x={geometry.labelX}
                y={geometry.labelY}
                textAnchor="middle"
              >
                {relationLabel}
              </text>
              <text
                className="concept-map-relation-meta"
                data-testid="concept-relation-meta"
                x={geometry.labelX}
                y={geometry.labelY + 14}
                textAnchor="middle"
              >
                {relation.relationType} · {stateLabel} · {relation.sources.length} 个来源
              </text>
              {focusConceptId ? (
                <text
                  className="concept-map-relation-type"
                  data-testid="concept-relation-type"
                  data-relation-type={relation.relationType}
                  data-relation-type-tone={typeTone}
                  x={geometry.labelX}
                  y={geometry.labelY + 28}
                  textAnchor="middle"
                >
                  {relationTypeLabel(relation.relationType)}
                </text>
              ) : null}
            </g>
          )
        })}
      </svg>

      {concepts.map((concept) => {
        const position = positions.get(concept.id)
        if (!position) return null
        const selected = selection?.kind === 'concept' && selection.id === concept.id
        const stateLabel = uncertaintyStateLabel(concept.uncertainty.state, concept.confirmed)
        const tone = uncertaintyTone(concept.uncertainty.state, concept.confirmed)
        const focused = focusConceptId === concept.id
        const overlay = overlayByConcept?.get(concept.id)
        return (
          <button
            key={concept.id}
            type="button"
            data-testid="concept-node"
            data-concept-id={concept.id}
            data-concept-status={concept.status}
            data-confirmed={String(concept.confirmed)}
            data-selected={selected ? 'true' : 'false'}
            data-focused={focused ? 'true' : 'false'}
            data-uncertainty-tone={tone}
            data-source-count={concept.sources.length}
            data-overlay-state={overlay?.state ?? 'unavailable'}
            aria-pressed={selected}
            aria-label={`${concept.label}，${stateLabel}，${concept.sources.length} 个来源`}
            className="concept-map-node"
            style={{
              left: `${(position.x / CONCEPT_MAP_WIDTH) * 100}%`,
              top: `${(position.y / CONCEPT_MAP_HEIGHT) * 100}%`,
            }}
            onClick={() => onSelect({ kind: 'concept', id: concept.id })}
          >
            <span className="concept-map-node-label">{concept.label}</span>
            <span
              data-testid="concept-node-overlay-state"
              data-overlay-state={overlay?.state ?? 'unavailable'}
              className="concept-map-node-state"
            >
              {overlay ? overlayStateLabel(overlay.state, overlay.stateLabel) : '覆盖状态不可用'}
            </span>
            {tone === 'unknown' || tone === 'unavailable' ? (
              <span
                data-testid="concept-node-uncertainty"
                data-uncertainty-tone={tone}
                className="concept-map-node-uncertainty"
              >
                {stateLabel} · 不表示未掌握
              </span>
            ) : null}
            <span className="concept-map-node-meta">
              <span data-testid="concept-node-status">{stateLabel}</span>
              {' · '}
              <span data-testid="concept-node-sources">{concept.sources.length} 个来源</span>
            </span>
          </button>
        )
      })}
    </div>
  )
}
