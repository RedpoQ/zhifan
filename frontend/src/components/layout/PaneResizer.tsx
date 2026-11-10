import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'

import { RESIZE_STEP } from '@/lib/chrome/layout-preferences'
import { clampToRange, ratioDelta } from '@/lib/chrome/shell-layout'
import { cn } from '@/lib/utils'

type PaneResizerProps = {
  /** 可访问名称，例如“调整导航宽度”。 */
  label: string
  /** 当前比例（0–1，= first 子树份额）。折叠时是 0，同时是分隔线的 `aria-valuenow`（百分比）。 */
  ratio: number
  /** 拖动时允许的比例下界（由最小宽度算出）。 */
  min?: number
  /** 拖动时允许的比例上界（由最小宽度算出）。 */
  max: number
  /**
   * 这块分隔线的右侧是「右栏」：指针方向不变（比例始终是左侧份额），只把方向键
   * 的语义翻过来——ArrowLeft 让右栏变宽，ArrowRight 让它变窄。
   */
  invert?: boolean
  /**
   * 折叠状态：折叠后节点比例是 0（或 1），若直接按它起算，用户得先把指针拖出图标栏/
   * 最小宽度才看得见变化。这里从 `restoreRatio` 起算，拖回来立刻有反馈。
   */
  collapsed?: boolean
  /** 折叠状态下拖动时的起始比例。 */
  restoreRatio?: number
  /** 换算指针位移用的容器宽度（px），由壳层测量后传入。 */
  shellWidth: number
  onChange: (ratio: number) => void
  /** 指针松手：调用方在这里决定「拖到最小 = 折叠」。 */
  onRelease?: () => void
  /** 双击 / Home 恢复默认比例。 */
  onReset: () => void
  className?: string
}

/**
 * 左右栏之间的真实分隔线：指针拖动改比例、双击恢复默认、方向键微调。
 *
 * 拖拽用 pointerdown/move/up + 比例增量（`ratioDelta`），不做 px 累加：比例来自
 * 起点的比例加上「指针位移 ÷ 外壳宽度」，所以窗口换尺寸后拖拽手感仍然一致。
 * 折叠不在拖动过程中发生（那会卸载分隔线），而是松手时由调用方决定：拖到最小
 * 宽度松手 = 折叠，拖回来再松手 = 展开。
 *
 * 只负责交互与可访问语义，比例存哪里由调用方决定（外壳用
 * `lib/chrome/layout-preferences.ts`，内容状态不受影响）。
 */
export function PaneResizer({
  label,
  ratio,
  min = 0,
  max,
  invert = false,
  collapsed = false,
  restoreRatio,
  shellWidth,
  onChange,
  onRelease,
  onReset,
  className,
}: PaneResizerProps) {
  const drag = useRef<{ startX: number; startRatio: number } | null>(null)
  // 拖动期间才有 window 监听：`dragging` 只是开关，起点放在 ref 里，避免每次
  // pointermove 都触发一次“因为整份 props 变了”的重订阅。
  const [dragging, setDragging] = useState(false)

  // 手势 → 比例：指针事件挂在 window 上而不是元素自己身上，拖动中组件可能被重渲染
  // 或换位，用 window 监听就不依赖 pointer capture 是否还落在这个节点上。
  useEffect(() => {
    if (!dragging) return
    function handleMove(event: globalThis.PointerEvent) {
      const start = drag.current
      if (!start) return
      const next = start.startRatio + ratioDelta(event.clientX - start.startX, shellWidth)
      onChange(clampToRange(next, min, max))
    }
    function handleUp() {
      if (!drag.current) return
      drag.current = null
      setDragging(false)
      // 由调用方决定「拖到最小 = 折叠」；它可能因此卸载本组件，所以放在最后。
      onRelease?.()
    }
    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', handleUp)
    window.addEventListener('pointercancel', handleUp)
    return () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', handleUp)
      window.removeEventListener('pointercancel', handleUp)
    }
  }, [dragging, max, min, onChange, onRelease, shellWidth])

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    event.preventDefault()
    // 折叠时比例是 0，直接按它起算会让用户白拖一个图标栏的宽度，所以从
    // `restoreRatio`（最小可读宽度）起算，拖回来立刻有反馈。
    const startRatio = collapsed ? (restoreRatio ?? ratio) : ratio
    drag.current = { startX: event.clientX, startRatio }
    setDragging(true)
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const grow = invert ? 'ArrowLeft' : 'ArrowRight'
    const shrink = invert ? 'ArrowRight' : 'ArrowLeft'
    const step = invert ? -RESIZE_STEP : RESIZE_STEP
    if (event.key === grow) {
      event.preventDefault()
      onChange(clampToRange(ratio + step, min, max))
    } else if (event.key === shrink) {
      event.preventDefault()
      onChange(clampToRange(ratio - step, min, max))
    } else if (event.key === 'Home') {
      event.preventDefault()
      onReset()
    }
  }

  const percent = Math.round(ratio * 100)
  const minPercent = Math.round(min * 100)
  const maxPercent = Math.round(max * 100)

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={percent}
      aria-valuemin={minPercent}
      aria-valuemax={maxPercent}
      aria-valuetext={`${percent}%`}
      tabIndex={0}
      data-testid="pane-resizer"
      title={`拖动${label}；双击恢复默认；方向键微调`}
      onPointerDown={onPointerDown}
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
