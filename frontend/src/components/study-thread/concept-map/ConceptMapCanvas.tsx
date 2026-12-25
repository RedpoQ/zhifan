import {
  useCallback,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type WheelEvent,
} from 'react'

import { Button } from '@/components/ui/button'
import type {
  ConceptCandidate,
  ConceptOverlay,
  ConceptRelationCandidate,
} from '@/lib/clients/study-threads'
import {
  formatShortRelationLabel,
  overlayStateLabel,
  overlayStateMarker,
  overlayStateTone,
  relationTypeLabel,
  relationTypeTone,
  uncertaintyStateLabel,
  uncertaintyTone,
  UNKNOWN_STATE_SUFFIX,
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

const MIN_ZOOM = 0.5
const MAX_ZOOM = 2.5
const ZOOM_STEP = 0.2
const LOCAL_FOCUS_AUTO_LABEL_LIMIT = 6
const NODE_HALF_WIDTH = 96
const NODE_HALF_HEIGHT = 48
const FIT_PADDING = 40

function fitViewport(
  positions: ReadonlyMap<string, ConceptNodePosition>,
  stageWidth: number,
  stageHeight: number,
): { zoom: number; pan: { x: number; y: number } } {
  if (positions.size === 0 || stageWidth <= 0 || stageHeight <= 0) {
    return { zoom: 1, pan: { x: 0, y: 0 } }
  }
  const frameScale = Math.min(stageWidth / CONCEPT_MAP_WIDTH, stageHeight / CONCEPT_MAP_HEIGHT)
  const frameWidth = CONCEPT_MAP_WIDTH * frameScale
  const frameHeight = CONCEPT_MAP_HEIGHT * frameScale
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const pos of positions.values()) {
    minX = Math.min(minX, (pos.x / CONCEPT_MAP_WIDTH) * frameWidth - NODE_HALF_WIDTH)
    maxX = Math.max(maxX, (pos.x / CONCEPT_MAP_WIDTH) * frameWidth + NODE_HALF_WIDTH)
    minY = Math.min(minY, (pos.y / CONCEPT_MAP_HEIGHT) * frameHeight - NODE_HALF_HEIGHT)
    maxY = Math.max(maxY, (pos.y / CONCEPT_MAP_HEIGHT) * frameHeight + NODE_HALF_HEIGHT)
  }
  const contentWidth = Math.max(1, maxX - minX)
  const contentHeight = Math.max(1, maxY - minY)
  const targetZoom = Math.min(
    (stageWidth - FIT_PADDING * 2) / contentWidth,
    (stageHeight - FIT_PADDING * 2) / contentHeight,
    1.25,
  )
  const nextZoom = Math.round(clamp(targetZoom, MIN_ZOOM, MAX_ZOOM) * 100) / 100
  const centerX = (minX + maxX) / 2
  const centerY = (minY + maxY) / 2
  return {
    zoom: nextZoom,
    pan: {
      x: Math.round((frameWidth / 2 - centerX) * nextZoom),
      y: Math.round((frameHeight / 2 - centerY) * nextZoom),
    },
  }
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
    labelX: clamp(labelX, 110, CONCEPT_MAP_WIDTH - 110),
    labelY: clamp(labelY, 32, CONCEPT_MAP_HEIGHT - 32),
  }
}

function activateOnKeyboard(event: KeyboardEvent<SVGGElement>, action: () => void) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    action()
  }
}

function hopStateForConcept(
  conceptId: string,
  activeConceptId: string | null,
  neighbourIds: ReadonlySet<string>,
): 'none' | 'focus' | 'neighbor' | 'dimmed' {
  if (!activeConceptId) return 'none'
  if (conceptId === activeConceptId) return 'focus'
  if (neighbourIds.has(conceptId)) return 'neighbor'
  return 'dimmed'
}

function hopStateForRelation(
  relation: ConceptRelationCandidate,
  activeConceptId: string | null,
  selectedRelationId: string | null,
): 'none' | 'incident' | 'selected' | 'dimmed' {
  if (selectedRelationId === relation.id) return 'selected'
  if (!activeConceptId) return 'none'
  if (relation.fromConceptId === activeConceptId || relation.toConceptId === activeConceptId) {
    return 'incident'
  }
  return 'dimmed'
}

function shortLabelText(relation: ConceptRelationCandidate): string {
  const base = relation.expression.trim() || relationTypeLabel(relation.relationType)
  return formatShortRelationLabel(base, 12)
}

function estimatePillWidth(text: string): number {
  let width = 20
  for (const ch of text) {
    width += ch.charCodeAt(0) > 127 ? 13 : 7.5
  }
  return clamp(Math.round(width), 56, 200)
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
  onSelect: (selection: ConceptMapSelection, trigger?: HTMLElement | null) => void
  overlayByConcept?: ReadonlyMap<string, ConceptOverlay>
  focusConceptId?: string | null
}) {
  const positions = useMemo(
    () => layoutConceptMap(concepts, focusConceptId),
    [concepts, focusConceptId],
  )
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)
  const [hoveredRelationId, setHoveredRelationId] = useState<string | null>(null)
  const [focusedRelationId, setFocusedRelationId] = useState<string | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ pointerId: number; startX: number; startY: number; originX: number; originY: number } | null>(null)

  const selectedConceptId = selection?.kind === 'concept' ? selection.id : null
  const selectedRelationId = selection?.kind === 'relation' ? selection.id : null
  const activeConceptId = focusConceptId ?? selectedConceptId

  const neighbourIds = new Set<string>()
  if (activeConceptId) {
    for (const relation of relations) {
      if (relation.fromConceptId === activeConceptId) neighbourIds.add(relation.toConceptId)
      if (relation.toConceptId === activeConceptId) neighbourIds.add(relation.fromConceptId)
    }
  }

  const edgeGeometries = new Map<string, EdgeGeometry>()
  relations.forEach((relation, index) => {
    const from = positions.get(relation.fromConceptId)
    const to = positions.get(relation.toConceptId)
    if (!from || !to) return
    edgeGeometries.set(relation.id, edgeGeometry(from, to, index % 2 === 0 ? 1 : -1))
  })

  const previewRelationId = focusedRelationId ?? hoveredRelationId ?? selectedRelationId
  const showAutoLocalLabels = Boolean(focusConceptId && relations.length <= LOCAL_FOCUS_AUTO_LABEL_LIMIT)

  const handleZoomIn = useCallback(() => {
    setZoom((current) => Math.round(clamp(current + ZOOM_STEP, MIN_ZOOM, MAX_ZOOM) * 100) / 100)
  }, [])

  const handleZoomOut = useCallback(() => {
    setZoom((current) => Math.round(clamp(current - ZOOM_STEP, MIN_ZOOM, MAX_ZOOM) * 100) / 100)
  }, [])

  const handleFitCanvas = useCallback(() => {
    const rect = stageRef.current?.getBoundingClientRect()
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      setZoom(1)
      setPan({ x: 0, y: 0 })
      return
    }
    const next = fitViewport(positions, rect.width, rect.height)
    setZoom(next.zoom)
    setPan(next.pan)
  }, [positions])

  const handleStageKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [contenteditable="true"]')) return
      if (event.key === '+' || event.key === '=') {
        event.preventDefault()
        handleZoomIn()
      } else if (event.key === '-') {
        event.preventDefault()
        handleZoomOut()
      } else if (event.key === '0') {
        event.preventDefault()
        handleFitCanvas()
      }
    },
    [handleFitCanvas, handleZoomIn, handleZoomOut],
  )

  const handlePointerDown = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return
      const target = event.target as HTMLElement | null
      if (target?.closest('[data-testid="concept-node"], [data-testid="concept-relation"], [data-testid="concept-map-viewport-controls"]')) {
        return
      }
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        originX: pan.x,
        originY: pan.y,
      }
      setDragging(true)
      event.currentTarget.setPointerCapture?.(event.pointerId)
    },
    [pan.x, pan.y],
  )

  const handlePointerMove = useCallback((event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    setPan({
      x: drag.originX + (event.clientX - drag.startX),
      y: drag.originY + (event.clientY - drag.startY),
    })
  }, [])

  const handlePointerEnd = useCallback((event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    dragRef.current = null
    setDragging(false)
    event.currentTarget.releasePointerCapture?.(event.pointerId)
  }, [])

  const handleWheel = useCallback((event: WheelEvent<HTMLDivElement>) => {
    if (!event.ctrlKey && !event.metaKey) return
    event.preventDefault()
    const direction = event.deltaY < 0 ? 1 : -1
    setZoom((current) =>
      Math.round(clamp(current + direction * ZOOM_STEP, MIN_ZOOM, MAX_ZOOM) * 100) / 100,
    )
  }, [])

  const relationPillList = relations.filter((relation) => {
    if (!edgeGeometries.has(relation.id)) return false
    if (relation.id === previewRelationId) return true
    if (showAutoLocalLabels && relation.id !== previewRelationId) return true
    return false
  })

  return (
    <div className="concept-map-shell">
      <div
        ref={stageRef}
        className="concept-map-stage"
        role="group"
        tabIndex={0}
        aria-label="学习地图画布"
        data-testid="concept-map-canvas"
        data-focus-concept-id={focusConceptId ?? ''}
        data-highlight-concept-id={activeConceptId ?? ''}
        data-zoom={String(zoom)}
        data-pan-x={String(Math.round(pan.x))}
        data-pan-y={String(Math.round(pan.y))}
        data-dragging={dragging ? 'true' : 'false'}
        onKeyDown={handleStageKeyDown}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerEnd}
        onPointerCancel={handlePointerEnd}
        onWheel={handleWheel}
      >
      <div
        className="concept-map-viewport"
        style={{
          transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
        }}
      >
        <div className="concept-map-frame">
          <svg
            className="concept-map-edges"
            viewBox={`0 0 ${CONCEPT_MAP_WIDTH} ${CONCEPT_MAP_HEIGHT}`}
            preserveAspectRatio="xMidYMid meet"
            role="group"
            aria-label="概念关系连线"
          >
            {relations.map((relation) => {
              const geometry = edgeGeometries.get(relation.id)
              if (!geometry) return null
              const selected = selectedRelationId === relation.id
              const hop = hopStateForRelation(relation, focusConceptId ? null : activeConceptId, selectedRelationId)
              const stateLabel = uncertaintyStateLabel(relation.uncertainty.state, relation.confirmed)
              const tone = uncertaintyTone(relation.uncertainty.state, relation.confirmed)
              const typeTone = relationTypeTone(relation.relationType)
              const shortText = shortLabelText(relation)
              const activate = (element: SVGGElement | null) =>
                onSelect({ kind: 'relation', id: relation.id }, element as unknown as HTMLElement | null)
              return (
                <g
                  key={relation.id}
                  role="button"
                  tabIndex={0}
                  aria-pressed={selected}
                  aria-label={`关系：${relation.fromLabel} 到 ${relation.toLabel}，${relationTypeLabel(relation.relationType)}，${shortText}，${stateLabel}，${relation.sources.length} 个来源`}
                  data-testid="concept-relation"
                  data-relation-id={relation.id}
                  data-relation-type={relation.relationType}
                  data-relation-type-tone={typeTone}
                  data-relation-state={relation.status}
                  data-uncertainty-tone={tone}
                  data-confirmed={String(relation.confirmed)}
                  data-selected={selected ? 'true' : 'false'}
                  data-hop={hop}
                  className={`concept-map-relation concept-map-relation--${typeTone} ${
                    relation.confirmed ? '' : 'concept-map-relation--unconfirmed'
                  }`}
                  onClick={(event) => activate(event.currentTarget)}
                  onKeyDown={(event) => activateOnKeyboard(event, () => activate(event.currentTarget))}
                  onPointerEnter={() => setHoveredRelationId(relation.id)}
                  onPointerLeave={() =>
                    setHoveredRelationId((current) => (current === relation.id ? null : current))
                  }
                  onFocus={() => setFocusedRelationId(relation.id)}
                  onBlur={() =>
                    setFocusedRelationId((current) => (current === relation.id ? null : current))
                  }
                >
                  <path className="concept-map-relation-hit" d={geometry.path} />
                  <path className="concept-map-relation-path" d={geometry.path} />
                </g>
              )
            })}

            {relationPillList.map((relation) => {
              const geometry = edgeGeometries.get(relation.id)
              if (!geometry) return null
              const isPreview = relation.id === previewRelationId
              const typeTone = relationTypeTone(relation.relationType)
              const label = isPreview
                ? `${relationTypeLabel(relation.relationType)} · ${shortLabelText(relation)}`
                : relationTypeLabel(relation.relationType)
              const pillWidth = estimatePillWidth(label)
              return (
                <g
                  key={`label-${relation.id}`}
                  className="concept-map-relation-pill"
                  data-testid={isPreview ? 'concept-relation-label-preview' : 'concept-relation-type'}
                  data-relation-id={relation.id}
                  data-relation-type={relation.relationType}
                  data-relation-type-tone={typeTone}
                  aria-hidden="true"
                >
                  <rect
                    x={geometry.labelX - pillWidth / 2}
                    y={geometry.labelY - 12}
                    width={pillWidth}
                    height={24}
                    rx={12}
                    className="concept-map-relation-pill-bg"
                  />
                  <text
                    x={geometry.labelX}
                    y={geometry.labelY + 4}
                    textAnchor="middle"
                    className={`concept-map-relation-pill-text concept-map-relation-pill-text--${typeTone}`}
                  >
                    {label}
                  </text>
                </g>
              )
            })}
          </svg>

          {concepts.map((concept) => {
            const position = positions.get(concept.id)
            if (!position) return null
            const selected = selectedConceptId === concept.id
            const stateLabel = uncertaintyStateLabel(concept.uncertainty.state, concept.confirmed)
            const tone = uncertaintyTone(concept.uncertainty.state, concept.confirmed)
            const focused = focusConceptId === concept.id
            const hop = focusConceptId
              ? focused
                ? 'focus'
                : 'neighbor'
              : hopStateForConcept(concept.id, activeConceptId, neighbourIds)
            const overlay = overlayByConcept?.get(concept.id)
            const overlayTone = overlayStateTone(overlay?.state)
            const overlayText = overlay
              ? overlayStateLabel(overlay.state, overlay.stateLabel)
              : overlayStateLabel('unavailable')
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
                data-hop={hop}
                data-uncertainty-tone={tone}
                data-source-count={concept.sources.length}
                data-overlay-state={overlayTone}
                aria-pressed={selected}
                aria-label={`${concept.label}，${overlayText}，${stateLabel}，${concept.sources.length} 个来源`}
                className="concept-map-node"
                style={{
                  left: `${(position.x / CONCEPT_MAP_WIDTH) * 100}%`,
                  top: `${(position.y / CONCEPT_MAP_HEIGHT) * 100}%`,
                }}
                onClick={(event) => onSelect({ kind: 'concept', id: concept.id }, event.currentTarget)}
              >
                <span className="concept-map-node-label" title={concept.label}>
                  {concept.label}
                </span>
                <span
                  data-testid="concept-node-overlay-state"
                  data-overlay-state={overlayTone}
                  className={`concept-map-state-pill concept-map-state-pill--${overlayTone}`}
                >
                  <span aria-hidden="true">{overlayStateMarker(overlayTone)}</span>
                  <span>{overlayText}</span>
                </span>
                {tone === 'unknown' || tone === 'unavailable' ? (
                  <span
                    data-testid="concept-node-uncertainty"
                    data-uncertainty-tone={tone}
                    className="concept-map-node-uncertainty"
                  >
                    {stateLabel} · {UNKNOWN_STATE_SUFFIX}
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
      </div>

      </div>

      <div
        data-testid="concept-map-viewport-controls"
        role="toolbar"
        aria-label="画布视图控制"
        className="concept-map-controls"
      >
        <Button
          type="button"
          variant="secondary"
          aria-label="缩小"
          data-testid="concept-map-zoom-out"
          className="min-h-8 px-2 text-xs"
          disabled={zoom <= MIN_ZOOM}
          onClick={handleZoomOut}
        >
          －
        </Button>
        <span
          data-testid="concept-map-zoom-level"
          className="min-w-[44px] text-center text-xs tabular-nums text-[var(--secondary)]"
        >
          {Math.round(zoom * 100)}%
        </span>
        <Button
          type="button"
          variant="secondary"
          aria-label="放大"
          data-testid="concept-map-zoom-in"
          className="min-h-8 px-2 text-xs"
          disabled={zoom >= MAX_ZOOM}
          onClick={handleZoomIn}
        >
          ＋
        </Button>
        <Button
          type="button"
          variant="ghost"
          aria-label="适应画布"
          data-testid="concept-map-fit-canvas"
          className="min-h-8 px-3 text-xs"
          onClick={handleFitCanvas}
        >
          适应画布
        </Button>
      </div>
    </div>
  )
}
