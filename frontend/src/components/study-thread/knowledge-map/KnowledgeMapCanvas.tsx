import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { Crosshair, Minus, Plus, RotateCcw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import type { LearningUnitResponse } from '@/lib/api-types'
import type { UnitRelease } from '@/lib/clients/release'
import { releaseStatePresentation } from '@/lib/study-thread/release-badge'
import type { MapNode, MapPage } from './map-layout'
import './knowledge-map.css'

export const RELEASE_UNAVAILABLE = '释放状态不可用'

type Point = { x: number; y: number }
type Camera = Point & { scale: number }
type Size = { width: number; height: number }
type Releases = ReadonlyMap<string, UnitRelease | null>

function fit(size: Size, page: MapPage): Camera {
  const scale = Math.min(1, size.width / (page.width + 48), size.height / (page.height + 48)) || 1
  return {
    scale,
    x: (size.width - page.width * scale) / 2,
    y: (size.height - page.height * scale) / 2,
  }
}

function zoom(camera: Camera, anchor: Point, factor: number, minimum: number): Camera {
  const scale = Math.max(minimum, Math.min(2.5, camera.scale * factor))
  const ratio = scale / camera.scale
  return { scale, x: anchor.x + (camera.x - anchor.x) * ratio, y: anchor.y + (camera.y - anchor.y) * ratio }
}

function accentToneOf(node: MapNode, release: UnitRelease | null | undefined): string | null {
  if (node.kind === 'difficulty') return 'difficulty'
  if (node.kind !== 'unit') return null
  if (release?.isBlindSpot) return 'blind_spot'
  if (release?.state === 'released') return 'released'
  if (release?.state === 'learning' || release?.state === 'consolidating') return 'active'
  return 'not_started'
}

function MapNodeButton({ node, releases, currentUnitId, busy, onOpen, onFocus }: {
  node: MapNode
  releases: Releases
  currentUnitId?: string | null
  busy: boolean
  onOpen: (unit: LearningUnitResponse) => void
  onFocus: (node: MapNode) => void
}) {
  const release = releases.get(node.unit.id)
  const isCurrent = node.kind === 'unit' && Boolean(currentUnitId) && node.unit.id === currentUnitId
  const isBlindSpot = node.kind === 'unit' && Boolean(release?.isBlindSpot)
  const accentTone = accentToneOf(node, release)
  let status = ''
  if (node.kind === 'unit') {
    status = release
      ? `${releaseStatePresentation(release.state).symbol} ${releaseStatePresentation(release.state).label}${release.isBlindSpot ? ' · 盲区' : ''}`
      : releases.has(node.unit.id) ? RELEASE_UNAVAILABLE : '正在读取释放状态…'
  }
  const activate = () => { if (!busy) onOpen(node.unit) }
  return (
    <g
      className="knowledge-map-node"
      data-kind={node.kind}
      data-current={isCurrent ? 'true' : undefined}
      data-blind-spot={isBlindSpot ? 'true' : undefined}
      role="button"
      tabIndex={0}
      aria-current={isCurrent ? 'location' : undefined}
      aria-disabled={busy || undefined}
      aria-label={status ? `${node.label}，${status}` : `${node.label}，打开${node.unit.title}工作台`}
      transform={`translate(${node.x} ${node.y})`}
      onClick={activate}
      onKeyDown={(event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return
        event.preventDefault()
        if (!event.repeat && !event.nativeEvent.isComposing) activate()
      }}
      onFocus={(event) => { if (event.currentTarget.matches(':focus-visible')) onFocus(node) }}
    >
      <rect className="knowledge-map-card" width={node.width} height={node.height} rx={8} vectorEffect="non-scaling-stroke" />
      {accentTone && (
        <rect
          className="knowledge-map-accent"
          data-tone={accentTone}
          x={1}
          y={6}
          width={4}
          height={Math.max(12, node.height - 12)}
          rx={2}
        />
      )}
      <text className="knowledge-map-title" x={16} y={22} aria-hidden="true">
        {node.lines.map((line, index) => <tspan key={index} x={16} dy={index ? 20 : 0}>{line}</tspan>)}
      </text>
      {status && <text className="knowledge-map-status" x={16} y={node.height - 12} aria-hidden="true">{status}</text>}
      {isCurrent && (
        <text className="knowledge-map-current-tag" x={node.width - 12} y={node.height - 12} textAnchor="end" aria-hidden="true">
          当前
        </text>
      )}
    </g>
  )
}

const MapBranches = memo(function MapBranches({ page, releases, currentUnitId, onlyBlindSpots, busy, onOpen, onFocus }: {
  page: MapPage
  releases: Releases
  currentUnitId?: string | null
  onlyBlindSpots?: boolean
  busy: boolean
  onOpen: (unit: LearningUnitResponse) => void
  onFocus: (node: MapNode) => void
}) {
  return page.branches.map(({ parent, children }) => {
    const release = releases.get(parent.unit.id)
    const isCurrentBranch = Boolean(currentUnitId) && parent.unit.id === currentUnitId
    const dimmed = Boolean(onlyBlindSpots && !release?.isBlindSpot)
    return (
      <g
        key={parent.id}
        className="knowledge-map-branch"
        data-current-branch={isCurrentBranch ? 'true' : undefined}
        data-dimmed={dimmed ? 'true' : undefined}
      >
        {children.map((child) => {
          const startY = parent.y + parent.height / 2
          const endY = child.y + child.height / 2
          return <path key={child.id} d={`M ${parent.width} ${startY} H ${parent.width + 32} V ${endY} H ${child.x}`} />
        })}
        <MapNodeButton node={parent} {...{ releases, currentUnitId, busy, onOpen, onFocus }} />
        {children.map((child) => (
          <MapNodeButton key={child.id} node={child} {...{ releases, currentUnitId, busy, onOpen, onFocus }} />
        ))}
      </g>
    )
  })
})

export function KnowledgeMapCanvas({ page, releases, currentUnitId, onlyBlindSpots, busy, onOpen }: {
  page: MapPage
  releases: Releases
  currentUnitId?: string | null
  onlyBlindSpots?: boolean
  busy: boolean
  onOpen: (unit: LearningUnitResponse) => void
}) {
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<(Point & { id: number }) | null>(null)
  const [size, setSize] = useState<Size>({ width: 688, height: 480 })
  const [camera, setCamera] = useState<Camera | null>(null)
  const initial = fit(size, page)
  const view = camera ?? initial
  const minimum = initial.scale
  const zoomPercent = Math.round(view.scale * 100)

  const currentNode = useMemo(
    () => (currentUnitId ? page.branches.find(({ parent }) => parent.unit.id === currentUnitId)?.parent ?? null : null),
    [currentUnitId, page.branches],
  )

  useLayoutEffect(() => {
    const element = svg.current
    if (!element) return
    const measure = () => {
      const { width, height } = element.getBoundingClientRect()
      if (width && height) setSize({ width, height })
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const element = svg.current
    if (!element) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const { left, top } = element.getBoundingClientRect()
      const factor = Math.exp(-Math.sign(event.deltaY) * 0.16)
      setCamera((current) => zoom(current ?? fit(size, page), {
        x: event.clientX - left, y: event.clientY - top,
      }, factor, minimum))
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [minimum, page, size])

  function startDrag(event: PointerEvent<SVGSVGElement>) {
    if (event.button !== 0 || drag.current || (event.target as Element).closest('[role="button"]')) return
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY }
  }

  function moveDrag(event: PointerEvent<SVGSVGElement>) {
    const previous = drag.current
    if (previous?.id !== event.pointerId) return
    const x = event.clientX - previous.x
    const y = event.clientY - previous.y
    drag.current = { id: previous.id, x: event.clientX, y: event.clientY }
    setCamera((current) => {
      const start = current ?? fit(size, page)
      return { scale: start.scale, x: start.x + x, y: start.y + y }
    })
  }

  function endDrag(event: PointerEvent<SVGSVGElement>) {
    if (drag.current?.id === event.pointerId) drag.current = null
  }

  function changeZoom(factor: number) {
    setCamera((current) => zoom(current ?? fit(size, page), {
      x: size.width / 2, y: size.height / 2,
    }, factor, minimum))
  }

  const revealNode = useCallback((node: MapNode) => {
    setCamera((current) => {
      const start = current ?? fit(size, page)
      const scale = Math.max(start.scale, Math.min(1, (size.width - 32) / node.width))
      const x = start.x + node.x * start.scale
      const y = start.y + node.y * start.scale
      if (scale === start.scale && x >= 4 && y >= 4 &&
          x + node.width * scale <= size.width - 4 && y + node.height * scale <= size.height - 4) return current
      return { scale, x: (size.width - node.width * scale) / 2 - node.x * scale,
        y: Math.max(8, (size.height - node.height * scale) / 2) - node.y * scale }
    })
  }, [size, page])

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] bg-[var(--surface)] px-4 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            type="button"
            variant="secondary"
            className="min-h-8 px-2.5 text-xs"
            aria-label="放大导图"
            onClick={() => changeZoom(1.25)}
          >
            <Icon icon={Plus} className="size-3.5" iconClassName="size-3.5" />
          </Button>
          <span
            data-testid="knowledge-map-zoom-level"
            className="min-w-12 text-center text-xs font-medium tabular-nums text-[var(--secondary)]"
          >
            {zoomPercent}%
          </span>
          <Button
            type="button"
            variant="secondary"
            className="min-h-8 px-2.5 text-xs"
            aria-label="缩小导图"
            onClick={() => changeZoom(1 / 1.25)}
          >
            <Icon icon={Minus} className="size-3.5" iconClassName="size-3.5" />
          </Button>
          <Button
            type="button"
            variant="secondary"
            className="min-h-8 px-2.5 text-xs"
            onClick={() => setCamera(null)}
          >
            <Icon icon={RotateCcw} className="size-3.5" iconClassName="size-3.5" />
            居中并重置
          </Button>
          {currentNode && (
            <Button
              type="button"
              variant="secondary"
              className="min-h-8 px-2.5 text-xs"
              onClick={() => revealNode(currentNode)}
            >
              <Icon icon={Crosshair} className="size-3.5" iconClassName="size-3.5" />
              定位当前单元
            </Button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--secondary)]" aria-label="状态图例">
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />
            当前/学习中
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-[var(--success-text)]" aria-hidden="true" />
            已释放
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2.5 rounded-full bg-[var(--warning-text)]" aria-hidden="true" />
            盲区/难点
          </span>
        </div>
      </div>
      <svg
        ref={svg}
        role="group"
        aria-label="知识导图画布"
        className="knowledge-map-canvas"
        onKeyDown={(event) => {
          if (event.key === '+' || event.key === '=') {
            event.preventDefault()
            changeZoom(1.25)
          } else if (event.key === '-') {
            event.preventDefault()
            changeZoom(1 / 1.25)
          } else if (event.key === '0') {
            event.preventDefault()
            setCamera(null)
          }
        }}
        onPointerDown={startDrag}
        onPointerMove={moveDrag}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onLostPointerCapture={endDrag}
      >
        <g transform={`translate(${view.x} ${view.y}) scale(${view.scale})`}>
          <MapBranches
            page={page}
            releases={releases}
            currentUnitId={currentUnitId}
            onlyBlindSpots={onlyBlindSpots}
            busy={busy}
            onOpen={onOpen}
            onFocus={revealNode}
          />
        </g>
      </svg>
    </>
  )
}
