import {
  useCallback,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type WheelEvent,
} from 'react'
import { Maximize2, Minus, Plus, RotateCcw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Icon } from '@/components/ui/icon'

const MIN_ZOOM = 0.5
const MAX_ZOOM = 3
const ZOOM_STEP = 0.25

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

export interface ZoomLightboxProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: ReactNode
  children: ReactNode
  testId?: string
  description?: ReactNode
}

export function ZoomTriggerButton({
  onClick,
  label = '放大查看',
  ariaLabel,
  testId,
}: {
  onClick: () => void
  label?: string
  ariaLabel?: string
  testId?: string
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      aria-label={ariaLabel ?? label}
      data-testid={testId}
      onClick={onClick}
      className="h-8 min-h-0 shrink-0 gap-1 whitespace-nowrap px-2 text-xs font-medium text-[var(--secondary)] hover:text-[var(--ink)]"
    >
      <Icon icon={Maximize2} className="size-3.5" iconClassName="size-3.5" />
      <span>{label}</span>
    </Button>
  )
}

export function ZoomLightbox({
  open,
  onOpenChange,
  title,
  description,
  children,
  testId = 'zoom-lightbox',
}: ZoomLightboxProps) {
  const [view, setView] = useState({ scale: 1, x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    originX: number
    originY: number
  } | null>(null)

  const handleOpenChange = useCallback(
    (next: boolean) => {
      if (!next) {
        dragRef.current = null
        setDragging(false)
        setView({ scale: 1, x: 0, y: 0 })
      }
      onOpenChange(next)
    },
    [onOpenChange],
  )

  const zoomBy = useCallback((delta: number) => {
    setView((current) => ({
      ...current,
      scale: Math.round(clamp(current.scale + delta, MIN_ZOOM, MAX_ZOOM) * 100) / 100,
    }))
  }, [])

  const resetView = useCallback(() => {
    setView({ scale: 1, x: 0, y: 0 })
  }, [])

  const handleStageKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [contenteditable="true"]')) return
      if (event.key === '+' || event.key === '=') {
        event.preventDefault()
        zoomBy(ZOOM_STEP)
      } else if (event.key === '-') {
        event.preventDefault()
        zoomBy(-ZOOM_STEP)
      } else if (event.key === '0') {
        event.preventDefault()
        resetView()
      }
    },
    [resetView, zoomBy],
  )

  const handleWheel = useCallback((event: WheelEvent<HTMLDivElement>) => {
    if (!event.ctrlKey && !event.metaKey) return
    event.preventDefault()
    const factor = Math.exp(-Math.sign(event.deltaY) * 0.16)
    const rect = stageRef.current?.getBoundingClientRect()
    setView((current) => {
      const nextScale = Math.round(clamp(current.scale * factor, MIN_ZOOM, MAX_ZOOM) * 100) / 100
      if (!rect || rect.width <= 0 || rect.height <= 0) {
        return { ...current, scale: nextScale }
      }
      const anchorX = event.clientX - (rect.left + rect.width / 2)
      const anchorY = event.clientY - (rect.top + rect.height / 2)
      const ratio = nextScale / current.scale
      return {
        scale: nextScale,
        x: anchorX + (current.x - anchorX) * ratio,
        y: anchorY + (current.y - anchorY) * ratio,
      }
    })
  }, [])

  const handlePointerDown = useCallback(
    (event: PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return
      const target = event.target as HTMLElement | null
      if (target?.closest('button, input, textarea, select, a, iframe')) return
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        originX: view.x,
        originY: view.y,
      }
      setDragging(true)
      event.currentTarget.setPointerCapture?.(event.pointerId)
    },
    [view.x, view.y],
  )

  const handlePointerMove = useCallback((event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    setView((current) => ({
      ...current,
      x: drag.originX + (event.clientX - drag.startX),
      y: drag.originY + (event.clientY - drag.startY),
    }))
  }, [])

  const handlePointerEnd = useCallback((event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    dragRef.current = null
    setDragging(false)
    event.currentTarget.releasePointerCapture?.(event.pointerId)
  }, [])

  return (
    <Dialog
      open={open}
      onOpenChange={handleOpenChange}
      title={title}
      description={description}
      data-testid={testId}
      className="max-w-5xl"
    >
      <div className="flex flex-col gap-3">
        <div
          role="toolbar"
          aria-label="放大视图控制"
          className="flex flex-wrap items-center justify-end gap-2 rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-3 py-2"
        >
          <Button
            type="button"
            variant="secondary"
            aria-label="缩小"
            data-testid={`${testId}-out`}
            className="h-8 min-h-0 px-2 text-xs"
            disabled={view.scale <= MIN_ZOOM}
            onClick={() => zoomBy(-ZOOM_STEP)}
          >
            <Icon icon={Minus} className="size-3.5" iconClassName="size-3.5" />
          </Button>
          <span
            data-testid={`${testId}-level`}
            className="min-w-12 text-center text-xs font-medium tabular-nums text-[var(--secondary)]"
          >
            {Math.round(view.scale * 100)}%
          </span>
          <Button
            type="button"
            variant="secondary"
            aria-label="放大"
            data-testid={`${testId}-in`}
            className="h-8 min-h-0 px-2 text-xs"
            disabled={view.scale >= MAX_ZOOM}
            onClick={() => zoomBy(ZOOM_STEP)}
          >
            <Icon icon={Plus} className="size-3.5" iconClassName="size-3.5" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            aria-label="适应画布"
            data-testid={`${testId}-fit`}
            className="h-8 min-h-0 gap-1 px-3 text-xs"
            onClick={resetView}
          >
            <Icon icon={RotateCcw} className="size-3.5" iconClassName="size-3.5" />
            <span>适应画布</span>
          </Button>
        </div>

        <div
          ref={stageRef}
          tabIndex={0}
          role="group"
          aria-label="可缩放画布"
          data-testid={`${testId}-stage`}
          data-zoom={String(view.scale)}
          data-pan-x={String(Math.round(view.x))}
          data-pan-y={String(Math.round(view.y))}
          data-dragging={dragging ? 'true' : 'false'}
          onKeyDown={handleStageKeyDown}
          onWheel={handleWheel}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerEnd}
          onPointerCancel={handlePointerEnd}
          className={`flex min-h-[55vh] w-full items-center justify-center overflow-auto rounded-card border border-[var(--border-soft)] bg-[var(--paper)] p-4 focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${
            dragging ? 'cursor-grabbing' : 'cursor-grab'
          }`}
        >
          <div
            className="flex w-full items-center justify-center transition-transform duration-[var(--duration-micro)] ease-[var(--ease-desktop)]"
            style={{
              transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
              transformOrigin: 'center center',
              ...(dragging ? { transition: 'none' } : undefined),
            }}
          >
            {children}
          </div>
        </div>
      </div>
    </Dialog>
  )
}
