import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react'

import { HIT_TARGET_Z_INDEX, hitTargetWidth } from '@/lib/chrome/hit-target'
import { dragRatio, stepRatio } from '@/lib/chrome/separator-geometry'
import { cn } from '@/lib/utils'

/**
 * 分隔线交互原语：外壳三栏的 `PaneResizer` 与内容分屏的 `SplitHandle` 共用这一份
 * 实现（`.logs/AUDIT_UX_20261112.md` F11：同一交互规则复制两份）。
 *
 * 它只拥有**交互与可访问语义**：`role="separator"`、`aria-value*`、指针拖动、
 * 双击、方向键步进、`Home`/`End`/`Enter` 的**按键→动作**映射，以及比视觉宽出一截
 * 的命中层。它**不**拥有：
 *
 * - 比例存在哪（外壳 → `lib/chrome/layout-preferences.ts`，内容分屏 → `workspaceStore`）；
 * - 刻度：步长、上下界、`Home`/`End`/`Enter` 的语义、双击的复位值，全部由调用方
 *   以 prop 传入。两个场景的交互语法本来就不同（外壳 `End` 折叠栏位，内容分屏
 *   `End` 放到最大），强行合并刻度才是行为变更；
 * - 拖动几何：按下时调用 `resolveDragGeometry` 采样一次（外壳用
 *   `shellHandleGeometries` 算出的跨度，内容分屏量父容器的 `clientWidth`），
 *   返回 `null` 表示这次按下不开始拖动。
 *
 * 换算本身只有一份：`lib/chrome/separator-geometry.ts` 的 `dragRatio` /
 * `stepRatio`。两者都用「比例增量」而不是 px 累加，所以窗口换尺寸后同样的手势
 * 仍然落在同一比例上。
 *
 * 拖动用 window 上的 pointer 监听而不是 pointer capture：拖动中组件可能重渲染或
 * 换位，window 监听不依赖 capture 是否还落在这个节点上，指针拖到栏位外也照样跟随。
 */

export type SeparatorOrientation = 'vertical' | 'horizontal'

/** 按下时分隔线跨度的采样结果。`startRatio` 由调用方决定口径。 */
export type SeparatorDragStart = {
  /** 这条比例覆盖的跨度（px）：拖动 dx 像素 = 比例变化 dx ÷ extent。 */
  extent: number
  /**
   * 拖动起点的比例。外壳用「第一栏实际宽度 ÷ 跨度」（折叠时从图标栏起算），
   * 内容分屏用当前比例——两者都通过 `lib/chrome/separator-geometry.ts` 算。
   */
  startRatio: number
}

export type SeparatorHandleProps = {
  /** 可访问名称，例如「调整导航宽度」。 */
  label: string
  /**
   * 分隔线方向：`vertical` 是竖线（左右分栏，`ArrowLeft`/`ArrowRight`），
   * `horizontal` 是横线（上下分屏，`ArrowUp`/`ArrowDown`）。
   */
  orientation: SeparatorOrientation
  /** 当前比例（0–1，= first 子树的份额）。 `aria-valuenow` 是它的百分比。 */
  ratio: number
  /** 拖动与方向键的下界（由调用方按场景决定）。 */
  min: number
  /** 拖动与方向键的上界。 */
  max: number
  /**
   * 方向键的下界；省略 = `min`。外壳允许把侧栏拖到折叠阈值以下（48px 图标轨），
   * 但键盘不应该停在「展开态但只有图标」的半合法宽度上，所以两套下界分开。
   */
  keyboardMin?: number
  /** 方向键的上界；省略 = `max`。 */
  keyboardMax?: number
  /** 方向键每步的比例增量（外壳 0.01、内容分屏 0.05，不统一）。 */
  step: number
  /** 指针按下时采样拖动几何；返回 `null` 表示本次按下不开始拖动。 */
  resolveDragGeometry: (element: HTMLDivElement) => SeparatorDragStart | null
  /** 拖动与方向键产生的新比例。夹取已经做过，调用方直接落到自己的状态里。 */
  onChange: (ratio: number) => void
  /**
   * 拖动中的预览；提供它时指针移动**不再**调用 `onChange`。外壳用它直接改
   * CSS 变量（拖动期间不写 React 持久状态），键盘仍然走 `onChange`（提交）。
   * 内容分屏不传，保持「拖动即写 store」的既有语义。
   */
  onDragPreview?: (ratio: number) => void
  /** 指针松手（`pointerup`）：调用方在这里决定「拖到最小 = 折叠」。 */
  onRelease?: () => void
  /** 指针取消（`pointercancel`）；省略时退化为 `onRelease`。 */
  onCancel?: () => void
  /** 双击。外壳恢复默认比例，内容分屏回到 50%。 */
  onDoubleClick?: () => void
  /** `Home`；不传则该键不响应，也不出现在 `aria-keyshortcuts` 里。 */
  onHome?: () => void
  /** `End`；同上。 */
  onEnd?: () => void
  /** `Enter` / `Space`；同上。 */
  onEnter?: () => void
  /** 视觉宽度（px）。命中区按 `lib/chrome/hit-target.ts` 的同一份规则外扩。 */
  visualWidth: number
  /** 完整可访问描述（按键语义由调用方拥有，命中区文案也由调用方用同一份常数组装）。 */
  description: string
  /** 额外声明 `aria-valuetext`（`43%`）。外壳有，内容分屏没有。 */
  announcePercent?: boolean
  title?: string
  testId?: string
  hitTestId?: string
  className?: string
}

export function SeparatorHandle({
  label,
  orientation,
  ratio,
  min,
  max,
  keyboardMin,
  keyboardMax,
  step,
  resolveDragGeometry,
  onChange,
  onDragPreview,
  onRelease,
  onCancel,
  onDoubleClick,
  onHome,
  onEnd,
  onEnter,
  visualWidth,
  description,
  announcePercent = false,
  title,
  testId,
  hitTestId,
  className,
}: SeparatorHandleProps) {
  const vertical = orientation === 'vertical'
  // 拖动期间才有 window 监听：`dragging` 只是开关，起点放在 ref 里，避免每次
  // pointermove 都因为「整份 props 变了」重新订阅。
  const drag = useRef<(SeparatorDragStart & { startPointer: number }) | null>(null)
  const [dragging, setDragging] = useState(false)

  useEffect(() => {
    if (!dragging) return
    function handleMove(event: globalThis.PointerEvent) {
      const start = drag.current
      if (!start) return
      const pointer = vertical ? event.clientX : event.clientY
      const next = dragRatio(start.startRatio, pointer - start.startPointer, start.extent, min, max)
      if (onDragPreview) onDragPreview(next)
      else onChange(next)
    }
    function finish() {
      if (!drag.current) return
      drag.current = null
      setDragging(false)
    }
    function handleUp() {
      finish()
      // 由调用方决定「拖到最小 = 折叠」；它可能因此卸载本组件，所以放在最后。
      onRelease?.()
    }
    function handleCancel() {
      finish()
      // 取消 = 丢弃这次拖动的预览，不提交；调用方负责把 CSS 变量复位。
      ;(onCancel ?? onRelease)?.()
    }
    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', handleUp)
    window.addEventListener('pointercancel', handleCancel)
    return () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', handleUp)
      window.removeEventListener('pointercancel', handleCancel)
    }
  }, [dragging, max, min, onChange, onDragPreview, onRelease, onCancel, vertical])

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    const start = resolveDragGeometry(event.currentTarget)
    if (!start) return
    // `preventDefault()` 挡住拖动时选中相邻文本，但它同时取消了浏览器「按下即聚焦」
    // 的默认行为：鼠标用户点完分隔线，焦点仍在 body，接着按 End/方向键毫无反应
    // （Windows 真机验收 §9 偏差 3：只能 Tab 6 次才到得了这条线）。
    // 所以保留 preventDefault，并显式把焦点给自己——与 Tab 到达时完全同一条路径，
    // 不改键盘语义、也不用 `tabIndex=-1` 绕开。
    event.preventDefault()
    event.currentTarget.focus()
    drag.current = { ...start, startPointer: vertical ? event.clientX : event.clientY }
    setDragging(true)
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // 方向键只响应与本条分隔线同轴的那一对：竖线是左右，横线是上下。
    // 左/上 = 比例变小（左侧/上方那一栏变窄），右/下 = 比例变大。
    const keyMin = keyboardMin ?? min
    const keyMax = keyboardMax ?? max
    const shrinkKey = vertical ? 'ArrowLeft' : 'ArrowUp'
    const growKey = vertical ? 'ArrowRight' : 'ArrowDown'
    if (event.key === shrinkKey) {
      event.preventDefault()
      onChange(stepRatio(ratio, -1, step, keyMin, keyMax))
      return
    }
    if (event.key === growKey) {
      event.preventDefault()
      onChange(stepRatio(ratio, 1, step, keyMin, keyMax))
      return
    }
    if (event.key === 'Home' && onHome) {
      event.preventDefault()
      onHome()
      return
    }
    if (event.key === 'End' && onEnd) {
      event.preventDefault()
      onEnd()
      return
    }
    if ((event.key === 'Enter' || event.key === ' ') && onEnter) {
      event.preventDefault()
      onEnter()
    }
  }

  const percent = Math.round(ratio * 100)
  // `aria-keyshortcuts` 从**实际响应的键**生成，避免文案与实现漂移。
  const shortcuts = [vertical ? 'ArrowLeft' : 'ArrowUp', vertical ? 'ArrowRight' : 'ArrowDown']
  if (onHome) shortcuts.push('Home')
  if (onEnd) shortcuts.push('End')
  if (onEnter) shortcuts.push('Enter')

  const hitWidth = hitTargetWidth(visualWidth)

  return (
    <div
      role="separator"
      aria-orientation={orientation}
      aria-label={label}
      aria-valuenow={percent}
      aria-valuemin={Math.round(min * 100)}
      aria-valuemax={Math.round(max * 100)}
      aria-valuetext={announcePercent ? `${percent}%` : undefined}
      aria-description={description}
      aria-keyshortcuts={shortcuts.join(' ')}
      tabIndex={0}
      data-testid={testId}
      title={title}
      onPointerDown={onPointerDown}
      onDoubleClick={onDoubleClick}
      onKeyDown={onKeyDown}
      className={cn(
        'relative shrink-0 touch-none select-none',
        vertical ? 'cursor-col-resize' : 'cursor-row-resize',
        className,
      )}
    >
      {/*
        命中区：视觉宽度不变，这里放一块透明绝对定位块居中，
        让指针目标达到 `POINTER_TARGET_MIN`。它不参与布局、不改变视觉宽度；
        指针事件冒泡到本元素，所以拖动逻辑只有一份。
        层级不能省：外壳右侧分隔线的命中块有 2.5px 落在 `AgentDock` 的盒子里，
        而面板是 `md:sticky`（定位元素）；同 `z-index: auto` 时它按 DOM 顺序
        画在命中层之上，实际只有 9.5px 可点（UX 审查 D2）。
      */}
      <span
        aria-hidden="true"
        data-testid={hitTestId}
        className="absolute"
        style={
          vertical
            ? {
                top: 0,
                bottom: 0,
                left: '50%',
                width: hitWidth,
                transform: 'translateX(-50%)',
                zIndex: HIT_TARGET_Z_INDEX,
              }
            : {
                left: 0,
                right: 0,
                top: '50%',
                height: hitWidth,
                transform: 'translateY(-50%)',
                zIndex: HIT_TARGET_Z_INDEX,
              }
        }
      />
    </div>
  )
}
