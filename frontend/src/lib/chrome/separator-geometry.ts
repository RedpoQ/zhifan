/**
 * 分隔线交互的纯函数层：一条分隔线如何把「指针位移 / 按键」换成比例。
 *
 * 外壳三栏（`components/layout/PaneResizer`）与内容分屏
 * （`components/workspace-host/SplitContainer` 的 `SplitHandle`）以前各写了一遍
 * 这套换算，步长、钳制区间、起点比例的口径都不一样（`.logs/AUDIT_UX_20261112.md`
 * F11「同一交互规则复制两份」）。现在两边都渲染
 * `components/ui/SeparatorHandle`，换算只经过这里：
 *
 * - {@link ratioDelta}：指针位移 → 比例位移（用**这条比例覆盖的跨度**，不是整屏宽度）；
 * - {@link dragStartRatio}：拖动起点比例（从第一栏实际渲染宽度起算）；
 * - {@link dragRatio}：拖动中的下一比例（起点 + 位移换算，再夹到调用方的区间）；
 * - {@link stepRatio}：方向键步进（同样夹到调用方的区间）。
 *
 * 这里**不**决定比例存在哪：外壳归 `lib/chrome/layout-preferences.ts`，内容分屏
 * 归 `lib/workspace/workspace-store.ts`。刻度（步长、上下界、复位值、Home/End
 * 语义）也由调用方传——两个场景的语义本来就不同，这套函数只保证**换算方式**只有
 * 一份，而不是把两处的交互语法强行统一。
 *
 * 模块不读 DOM、不读窗口尺寸：所有输入都是参数，只有跨度测不到时才退到参考值，
 * 所以拖动永远有一个确定的除数。
 */

/** 测不到真实跨度时的兜底（jsdom、首帧、隐私模式下 `clientWidth === 0`）。 */
export const SEPARATOR_REFERENCE_EXTENT = 1440

/** 分隔线拖动需要的几何：比例覆盖的跨度，以及拖动起点对应的像素宽度。 */
export type DragGeometry = {
  /** 这条比例覆盖的跨度（px）。拖动 x 像素 = 比例变化 x ÷ extent。 */
  extent: number
  /** 起点时第一栏的实际宽度（px）；起点比例 = first ÷ extent。 */
  first: number
}

/** 夹到 [min, max]；非有限值退到下界（手改存储值也不该把布局算成 NaN）。 */
export function clampToRange(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(Math.max(value, min), max)
}

/** 跨度测不到时的兜底：保证 `ratioDelta` 的除数永远有效。 */
export function resolveSeparatorExtent(extent: number): number {
  return Number.isFinite(extent) && extent > 0 ? extent : SEPARATOR_REFERENCE_EXTENT
}

/**
 * 指针位移（px）换成比例位移。拖拽用比例累加（起点比例 + 位移 ÷ 跨度），
 * 不做 px 累加，所以窗口换尺寸后同样的手势仍然落在同一比例上。
 *
 * `extent` 是**这条比例覆盖的像素跨度**，不是整屏宽度：第二层（中央 | Agent）
 * 只覆盖侧栏右边那一段，拿整壳宽度去除会让分隔线跟不上指针。
 */
export function ratioDelta(deltaPx: number, extent: number): number {
  return deltaPx / resolveSeparatorExtent(extent)
}

/**
 * 拖动起点比例 = 第一栏**实际渲染宽度** ÷ 跨度。
 *
 * 折叠时第一栏就是图标栏（48px），拖回来会立刻有反馈；从被夹住的最小宽度起算
 * 也不会出现「先白拖一段才开始动」。宽度测不到时退到调用方当前的比例。
 */
export function dragStartRatio(geometry: DragGeometry, fallbackRatio: number): number {
  return geometry.extent > 0 && geometry.first > 0 ? geometry.first / geometry.extent : fallbackRatio
}

/** 拖动中的下一比例：起点 + 位移换算，再夹到调用方给的区间。 */
export function dragRatio(
  startRatio: number,
  deltaPx: number,
  extent: number,
  min: number,
  max: number,
): number {
  return clampToRange(startRatio + ratioDelta(deltaPx, extent), min, max)
}

/**
 * 方向键步进：`direction` 是**比例**的变化方向（+1 变大，-1 变小），步长由调用方
 * 给（外壳 0.01、内容分屏 0.05，不统一成一个值）。
 */
export function stepRatio(
  ratio: number,
  direction: -1 | 1,
  step: number,
  min: number,
  max: number,
): number {
  return clampToRange(ratio + direction * step, min, max)
}
