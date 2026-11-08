import { useRef, type KeyboardEvent, type PointerEvent } from 'react'

import { RESIZE_STEP } from '@/lib/chrome/layout-preferences'
import { cn } from '@/lib/utils'

type PaneResizerProps = {
  /** 可访问名称，例如“调整导航宽度”。 */
  label: string
  /** 当前宽度（px），同时是分隔线的 `aria-valuenow`。 */
  value: number
  min: number
  max: number
  /** 右侧面板：指针向左移动时变宽，方向键方向也随之翻转。 */
  invert?: boolean
  onChange: (value: number) => void
  /** 双击 / Home 恢复默认宽度。 */
  onReset: () => void
  className?: string
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(Math.round(value), min), max)
}

/**
 * 左右窗格之间的真实分隔线：指针拖动改宽、双击恢复默认、方向键微调。
 *
 * 只负责交互与可访问语义，宽度存哪里由调用方决定（外壳用
 * `lib/chrome/layout-preferences.ts`，内容状态不受影响）。
 */
export function PaneResizer({ label, value, min, max, invert = false, onChange, onReset, className }: PaneResizerProps) {
  const drag = useRef<{ startX: number; startValue: number } | null>(null)

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    event.preventDefault()
    drag.current = { startX: event.clientX, startValue: value }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const start = drag.current
    if (!start) return
    const delta = (event.clientX - start.startX) * (invert ? -1 : 1)
    onChange(clamp(start.startValue + delta, min, max))
  }

  function endDrag(event: PointerEvent<HTMLDivElement>) {
    if (!drag.current) return
    drag.current = null
    event.currentTarget.releasePointerCapture?.(event.pointerId)
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const grow = invert ? 'ArrowLeft' : 'ArrowRight'
    const shrink = invert ? 'ArrowRight' : 'ArrowLeft'
    if (event.key === grow) {
      event.preventDefault()
      onChange(clamp(value + RESIZE_STEP, min, max))
    } else if (event.key === shrink) {
      event.preventDefault()
      onChange(clamp(value - RESIZE_STEP, min, max))
    } else if (event.key === 'Home') {
      event.preventDefault()
      onReset()
    }
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={Math.round(value)}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuetext={`${Math.round(value)} 像素`}
      tabIndex={0}
      data-testid="pane-resizer"
      title={`拖动${label}；双击恢复默认；方向键微调`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      className={cn(
        'shell-resizer relative w-[7px] shrink-0 cursor-col-resize touch-none select-none',
        'before:absolute before:inset-y-0 before:left-1/2 before:w-px before:-translate-x-1/2 before:bg-[var(--border)]',
        'hover:bg-[var(--state-hover)] hover:before:bg-[var(--primary)] focus-visible:bg-[var(--state-hover)] focus-visible:before:bg-[var(--primary)]',
        className,
      )}
    />
  )
}
