import { SeparatorHandle } from '@/components/ui/separator-handle'
import { hitTargetGutter, hitTargetWidth } from '@/lib/chrome/hit-target'
import { RESIZE_STEP } from '@/lib/chrome/layout-preferences'
import { dragStartRatio } from '@/lib/chrome/separator-geometry'
import { SHELL_RESIZER_WIDTH, type DragGeometry } from '@/lib/chrome/shell-layout'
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
   * 方向键的比例下界；省略 = `min`。外壳把侧栏拖到 48px 图标轨是合法意图，
   * 但键盘停在 48–160px 的「半展开」没有意义，所以两套下界分开。
   */
  keyboardMin?: number
  /** 方向键的比例上界；省略 = `max`。 */
  keyboardMax?: number
  /**
   * @deprecated 无行为作用。
   *
   * 曾经以为它要把方向键语义翻过来（「右侧是右栏，所以 ArrowLeft 让右栏变宽」），
   * 但方向键本来就是「左/上 = 比例变小」，而比例始终是左侧份额——翻与不翻算出来
   * 是同一个数，这段分支从来没有改变过行为。现在方向键语义由
   * `components/ui/SeparatorHandle` 统一决定，这里保留 prop 只为不改 `AppShell`
   * 的调用点（删除它属于下一个切片）。
   */
  invert?: boolean
  /**
   * 拖动几何：这条比例覆盖的跨度（px）与起点实际宽度。由壳层用
   * `shellHandleGeometries` 算出，折叠时 `first` 就是图标栏宽度，所以从折叠状态
   * 拖回来会立即有反馈。
   */
  geometry: DragGeometry
  /** 指针拖动中的预览（不提交）。外壳用它直接改 CSS 变量。 */
  onDragPreview?: (ratio: number) => void
  /** 键盘调整（直接提交）。 */
  onChange: (ratio: number) => void
  /** 指针松手：调用方在这里决定「拖到最小 = 折叠」。 */
  onRelease?: () => void
  /** 指针取消：丢弃这次拖动的预览，不提交。 */
  onCancel?: () => void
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
 * 交互本身已经收进 `components/ui/SeparatorHandle`（与内容分屏的 `SplitHandle`
 * 共用一份），这里只提供**外壳这一侧的刻度与语义**：
 *
 * - 比例：`lib/chrome/layout-preferences.ts` 拥有，本组件不存任何状态；
 * - 拖动跨度：`shellHandleGeometries` 算出的 `geometry`，起点比例用「第一栏实际
 *   宽度 ÷ 跨度」（折叠时就是 48px 图标栏），所以拖回来立刻有反馈；
 * - 步长 `RESIZE_STEP`、区间 `[min, max]`（px 区间换算）、`Home` = 恢复默认、
 *   `End` = 折叠/展开（与「拖到最小松手」同一个回调）——都是 prop 传下去的，
 *   不写进原语里，因为内容分屏的这套语义不同。
 *
 * 命中区比视觉宽：视觉是 7px 细线（`SHELL_RESIZER_WIDTH`），指针目标外扩到
 * `POINTER_TARGET_MIN`（透明绝对定位块，不参与布局）。外扩出来的 2.5px 会落到相邻
 * 栏位的盒子里（右侧分隔线的右半边就压在 `AgentDock` 上），而相邻面板是定位元素，
 * 所以命中层带 `HIT_TARGET_Z_INDEX` 显式压住它——否则声明的宽度会被面板块盖掉一截
 * （UX 审查 D2）。规则与层级见 `lib/chrome/hit-target.ts`。
 */
export function PaneResizer({
  label,
  ratio,
  min = 0,
  max,
  keyboardMin,
  keyboardMax,
  geometry,
  onDragPreview,
  onChange,
  onRelease,
  onCancel,
  onReset,
  onCollapseToggle,
  className,
}: PaneResizerProps) {
  const hitWidth = hitTargetWidth(SHELL_RESIZER_WIDTH)
  const hitGutter = hitTargetGutter(SHELL_RESIZER_WIDTH)
  const description = onCollapseToggle
    ? `方向键微调，Home 恢复默认比例，End 折叠或展开。指针目标 ${hitWidth}px（视觉 ${SHELL_RESIZER_WIDTH}px，左右各外扩 ${hitGutter}px）。`
    : `方向键微调，Home 恢复默认比例。`

  return (
    <SeparatorHandle
      label={label}
      orientation="vertical"
      ratio={ratio}
      min={min}
      max={max}
      keyboardMin={keyboardMin}
      keyboardMax={keyboardMax}
      step={RESIZE_STEP}
      resolveDragGeometry={() => ({
        extent: geometry.extent,
        startRatio: dragStartRatio(geometry, ratio),
      })}
      onChange={onChange}
      onDragPreview={onDragPreview}
      onRelease={onRelease}
      onCancel={onCancel}
      onDoubleClick={onReset}
      onHome={onReset}
      onEnd={onCollapseToggle}
      visualWidth={SHELL_RESIZER_WIDTH}
      description={description}
      announcePercent
      title={
        onCollapseToggle
          ? `拖动${label}；双击或 Home 恢复默认；方向键微调；End 折叠/展开`
          : `拖动${label}；双击或 Home 恢复默认；方向键微调`
      }
      testId="pane-resizer"
      hitTestId="pane-resizer-hit"
      className={cn(
        'shell-resizer w-[7px]',
        'before:absolute before:inset-y-0 before:left-1/2 before:w-px before:-translate-x-1/2 before:bg-[var(--border)]',
        'hover:bg-[var(--state-hover)] hover:before:bg-[var(--primary)] focus-visible:bg-[var(--state-hover)] focus-visible:before:bg-[var(--primary)]',
        className,
      )}
    />
  )
}
