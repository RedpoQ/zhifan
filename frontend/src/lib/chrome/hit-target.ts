/**
 * 指针命中区：视觉宽度与可点宽度是两件事（`.logs/AUDIT_UX_20261112.md` F7）。
 *
 * 分隔线必须「看起来细、抓得住」：外壳分隔线视觉是 7px 细线，内容分屏是 8px
 * 圆角条。视觉宽度不改，指针目标一律外扩到至少 {@link POINTER_TARGET_MIN}。
 *
 * 这条规则只有一份，两套分隔线实现（`layout/PaneResizer` 与
 * `workspace-host/SplitContainer` 的 `SplitHandle`）都从这里算外扩量：
 * 两个元素各自渲染自己的透明命中块，但「多宽算够」不各写一遍。
 *
 * 取值说明（诚实版）：WCAG 2.5.8 的目标尺寸是 24×24。分隔线是**连续拖拽**型
 * 目标，规范允许「等价操作」替代尺寸要求——本仓的等价操作是完整的键盘路径
 * （方向键步进、Home 恢复默认、End 折叠/展开、双击恢复），所以下限取 12px
 * 而不是 24px：再宽就会把 7px 的细线变成两个栏位之间的粗缝。这是一次明确的
 * 取舍，不是遗漏。
 */
export const POINTER_TARGET_MIN = 12

/** 视觉宽度 → 实际可点宽度：只放大，不缩小。 */
export function hitTargetWidth(visualWidth: number): number {
  return Math.max(visualWidth, POINTER_TARGET_MIN)
}

/** 命中区在视觉宽度**左右各**外扩多少（px）。已经是够宽的视觉时返回 0。 */
export function hitTargetGutter(visualWidth: number): number {
  return (hitTargetWidth(visualWidth) - visualWidth) / 2
}

/**
 * 命中层的绘制层级。
 *
 * 外扩后的命中块必然有一部分落在邻居的盒子里：外壳右侧分隔线右侧的 2.5px 落在
 * `AgentDock` 的盒子内，而面板是 `md:sticky`（定位元素）。两边都是被定位的兄弟
 * 节点、`z-index` 都是 `auto` 时按 DOM 顺序绘制，排在后面的面板会盖住那 2.5px ——
 * 声明 12px、实际只剩 9.5px（UX 审查 D2）。命中层是拖拽目标，必须在相邻栏位之上，
 * 所以显式给一个正层级；视觉细线宽度不受影响（始终 7px / 8px）。
 *
 * 取值小于 40 是有意的：外壳分隔线在 `md` 以下本来就不渲染（`hidden md:block`），
 * 不需要越过移动导航抽屉的 `z-40`，也不该跟浮层抢层级。
 */
export const HIT_TARGET_Z_INDEX = 10
