import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent } from 'react'

import { Button } from '@/components/ui/button'
import type { LearningUnitResponse } from '@/lib/api-types'
import type { ReleaseState, UnitRelease } from '@/lib/clients/release'
import { RELEASE_STATE_LABEL } from '@/lib/study-thread/release-badge'
import type { MapNode, MapPage } from './map-layout'
import './knowledge-map.css'

export const RELEASE_UNAVAILABLE = '释放状态不可用'
const RELEASE_SYMBOL: Record<ReleaseState, string> = {
  not_started: '○', learning: '◐', consolidating: '◐', released: '●',
}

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

function MapNodeButton({ node, releases, busy, onOpen, onFocus }: {
  node: MapNode
  releases: Releases
  busy: boolean
  onOpen: (unit: LearningUnitResponse) => void
  onFocus: (node: MapNode) => void
}) {
  const release = releases.get(node.unit.id)
  let status = ''
  if (node.kind === 'unit') {
    status = release
      ? `${RELEASE_SYMBOL[release.state]} ${RELEASE_STATE_LABEL[release.state]}${release.isBlindSpot ? ' · 盲区' : ''}`
      : releases.has(node.unit.id) ? RELEASE_UNAVAILABLE : '正在读取释放状态…'
  }
  const activate = () => { if (!busy) onOpen(node.unit) }
  return (
    <g
      className="knowledge-map-node"
      role="button"
      tabIndex={0}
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
      <rect width={node.width} height={node.height} rx={8} vectorEffect="non-scaling-stroke" />
      <text x={16} y={22} aria-hidden="true">
        {node.lines.map((line, index) => <tspan key={index} x={16} dy={index ? 20 : 0}>{line}</tspan>)}
      </text>
      {status && <text className="knowledge-map-status" x={16} y={node.height - 12} aria-hidden="true">{status}</text>}
    </g>
  )
}

const MapBranches = memo(function MapBranches({ page, releases, busy, onOpen, onFocus }: {
  page: MapPage
  releases: Releases
  busy: boolean
  onOpen: (unit: LearningUnitResponse) => void
  onFocus: (node: MapNode) => void
}) {
  return page.branches.map(({ parent, children }) => (
    <g key={parent.id}>
      {children.map((child) => {
        const startY = parent.y + parent.height / 2
        const endY = child.y + child.height / 2
        return <path key={child.id} d={`M ${parent.width} ${startY} H ${parent.width + 32} V ${endY} H ${child.x}`} />
      })}
      <MapNodeButton node={parent} {...{ releases, busy, onOpen, onFocus }} />
      {children.map((child) => <MapNodeButton key={child.id} node={child} {...{ releases, busy, onOpen, onFocus }} />)}
    </g>
  ))
})

export function KnowledgeMapCanvas({ page, releases, busy, onOpen }: {
  page: MapPage
  releases: Releases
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
      <div className="flex flex-wrap gap-2 px-4 py-2">
        <Button variant="ghost" aria-label="放大导图" onClick={() => changeZoom(1.25)}>＋</Button>
        <Button variant="ghost" aria-label="缩小导图" onClick={() => changeZoom(1 / 1.25)}>－</Button>
        <Button variant="ghost" onClick={() => setCamera(null)}>居中并重置</Button>
      </div>
      <svg
        ref={svg}
        role="group"
        aria-label="知识导图画布"
        className="knowledge-map-canvas"
        onPointerDown={startDrag}
        onPointerMove={moveDrag}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onLostPointerCapture={endDrag}
      >
        <g transform={`translate(${view.x} ${view.y}) scale(${view.scale})`}>
          <MapBranches page={page} releases={releases} busy={busy} onOpen={onOpen} onFocus={revealNode} />
        </g>
      </svg>
    </>
  )
}
