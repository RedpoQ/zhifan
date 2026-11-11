import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'

import { HIT_TARGET_Z_INDEX, hitTargetGutter, hitTargetWidth } from '@/lib/chrome/hit-target'
import { RESIZE_STEP } from '@/lib/chrome/layout-preferences'
import { SHELL_RESIZER_WIDTH, clampToRange, ratioDelta, type DragGeometry } from '@/lib/chrome/shell-layout'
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
   * 拖动几何：这条比例覆盖的跨度（px）与起点实际宽度。由壳层用
   * `shellHandleGeometries` 算出，折叠时 `first` 就是图标栏宽度，所以从折叠状态
   * 拖回来会立即有反馈。
   */
  geometry: DragGeometry
  onChange: (ratio: number) => void
  /** 指针松手：调用方在这里决定「拖到最小 = 折叠」。 */
  onRelease?: () => void
  /** 双击 / Home 恢复默认比例。 */
  onReset: () => void
  /**
   * 键盘 `End`：折叠/展开切换。传进来的是**调用方那一个**折叠函数本身，而不是
   * 在这里再判一次比例——「拖到最小松手」也调同一个函数，所以两条路径的手势
   * 语义永远一致（折叠不改写用户比例，展开回到上次的值）。
   */
  onCollapseToggle?: () => void
  className?: string
}

/**
 * 左右栏之间的真实分隔线：指针拖动改比例、双击恢复默认、方向键微调、End 折叠。
 *
 * 拖拽用 pointerdown/move/up + 比例增量（`ratioDelta`），不做 px 累加：比例来自
 * 起点的比例加上「指针位移 ÷ 这条比例覆盖的跨度」，所以分隔线始终跟着指针，窗口换
 * 尺寸后同样的手势也仍然落在同一比例上。折叠不在拖动过程中发生（那会卸载分隔线），
 * 而是松手时由调用方决定：拖到最小宽度松手 = 折叠，拖回来再松手 = 展开。
 *
 * 键盘与指针同权：方向键步进、`Home` 恢复默认、`End` 折叠/展开（与松手时同一个
 * 回调），所以不用鼠标也能拿到「折叠」这个状态，而不是只能拖到 48px 图标栏。
 *
 * 命中区比视觉宽：视觉是 7px 细线（`SHELL_RESIZER_WIDTH`），指针目标外扩到
 * `POINTER_TARGET_MIN`（透明绝对定位块，不参与布局）。外扩出来的 2.5px 会落到相邻
 * 栏位的盒子里（右侧分隔线的右半边就压在 `AgentDock` 上），而相邻面板是定位元素，
 * 所以命中层带 `HIT_TARGET_Z_INDEX` 显式压住它——否则声明的宽度会被面板块盖掉一截
 * （UX 审查 D2）。规则与层级见 `lib/chrome/hit-target.ts`。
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
  geometry,
  onChange,
  onRelease,
  onReset,
  onCollapseToggle,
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
      const next = start.startRatio + ratioDelta(event.clientX - start.startX, geometry.extent)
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
  }, [dragging, geometry.extent, max, min, onChange, onRelease])

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    // `preventDefault()` 挡住拖动时选中相邻文本，但它同时取消了浏览器「按下即聚焦」
    // 的默认行为：鼠标用户点完分隔线，焦点仍在 body，接着按 End/方向键毫无反应
    // （Windows 真机验收 §9 偏差 3：只能 Tab 6 次才到得了这条线）。
    // 所以保留 preventDefault，并显式把焦点给自己——与 Tab 到达时完全同一条路径，
    // 不改键盘语义、也不用 `tabIndex=-1` 绕开。
    event.preventDefault()
    event.currentTarget.focus()
    // 起点用实际渲染宽度：折叠时它就是图标栏（48px），拖回来立刻有反馈；最小宽度
    // 夹住某一栏时也从真实宽度起算，不会出现“先白拖一段才开始动”。
    const startRatio = geometry.extent > 0 && geometry.first > 0 ? geometry.first / geometry.extent : ratio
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
    } else if (event.key === 'End') {
      event.preventDefault()
      onCollapseToggle?.()
    }
  }

  const percent = Math.round(ratio * 100)
  const minPercent = Math.round(min * 100)
  const maxPercent = Math.round(max * 100)
  const hitWidth = hitTargetWidth(SHELL_RESIZER_WIDTH)
  const hitGutter = hitTargetGutter(SHELL_RESIZER_WIDTH)
  const description = onCollapseToggle
    ? `方向键微调，Home 恢复默认比例，End 折叠或展开。指针目标 ${hitWidth}px（视觉 ${SHELL_RESIZER_WIDTH}px，左右各外扩 ${hitGutter}px）。`
    : `方向键微调，Home 恢复默认比例。`

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={percent}
      aria-valuemin={minPercent}
      aria-valuemax={maxPercent}
      aria-valuetext={`${percent}%`}
      aria-description={description}
      aria-keyshortcuts={onCollapseToggle ? 'ArrowLeft ArrowRight Home End' : 'ArrowLeft ArrowRight Home'}
      tabIndex={0}
      data-testid="pane-resizer"
      title={
        onCollapseToggle
          ? `拖动${label}；双击或 Home 恢复默认；方向键微调；End 折叠/展开`
          : `拖动${label}；双击或 Home 恢复默认；方向键微调`
      }
      onPointerDown={onPointerDown}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
      className={cn(
        'shell-resizer relative w-[7px] shrink-0 cursor-col-resize touch-none select-none',
        'before:absolute before:inset-y-0 before:left-1/2 before:w-px before:-translate-x-1/2 before:bg-[var(--border)]',
        'hover:bg-[var(--state-hover)] hover:before:bg-[var(--primary)] focus-visible:bg-[var(--state-hover)] focus-visible:before:bg-[var(--primary)]',
        className,
      )}
    >
      {/*
        命中区：视觉宽度仍是 7px 细线，这里放一块透明绝对定位块左右外扩，
        让指针目标达到 POINTER_TARGET_MIN。它不参与布局、不改变细线宽度；
        指针事件冒泡到本元素，所以拖动逻辑只有一份。
        层级不能省：右侧分隔线的命中块有 2.5px 落在 `AgentDock` 的盒子里，
        而面板是 `md:sticky`（定位元素）；同 `z-index: auto` 时它按 DOM 顺序
        画在命中层之上，实际只有 9.5px 可点（UX 审查 D2）。
      */}
      <span
        aria-hidden="true"
        data-testid="pane-resizer-hit"
        className="absolute inset-y-0 left-1/2 -translate-x-1/2"
        style={{ width: hitWidth, zIndex: HIT_TARGET_Z_INDEX }}
      />
    </div>
  )
}
