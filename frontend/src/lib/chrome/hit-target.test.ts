import { describe, expect, it } from 'vitest'

import {
  HIT_TARGET_Z_INDEX,
  POINTER_TARGET_MIN,
  hitTargetGutter,
  hitTargetWidth,
} from '@/lib/chrome/hit-target'
import { SHELL_RESIZER_WIDTH } from '@/lib/chrome/shell-layout'

/**
 * 命中外扩只有一份规则（`.logs/AUDIT_UX_20261112.md` F7）。
 *
 * 视觉宽度不能变（外壳分隔线是 7px 细线、内容分屏是 8px 圆角条），但指针目标
 * 必须 ≥12px。两套分隔线实现（`PaneResizer` 与 `SplitContainer` 的 `SplitHandle`）
 * 各自渲染自己的元素，外扩量都从这里算。
 */
describe('pointer hit target rule', () => {
  it('never renders a pointer target narrower than 12px', () => {
    expect(POINTER_TARGET_MIN).toBeGreaterThanOrEqual(12)
    // 外壳分隔线：7px 视觉宽度 → 命中区 12px，左右各外扩 2.5px。
    expect(hitTargetWidth(SHELL_RESIZER_WIDTH)).toBe(POINTER_TARGET_MIN)
    expect(hitTargetGutter(SHELL_RESIZER_WIDTH)).toBeCloseTo(2.5, 6)
    // 内容分屏的分隔条：8px 视觉宽度，同一份规则。
    expect(hitTargetWidth(8)).toBe(POINTER_TARGET_MIN)
    expect(hitTargetGutter(8)).toBeCloseTo(2, 6)
  })

  it('never shrinks a visual that is already wide enough', () => {
    expect(hitTargetWidth(24)).toBe(24)
    expect(hitTargetGutter(24)).toBe(0)
  })

  it('keeps the hit layer above the neighbouring panes it expands into', () => {
    // 命中块一定有一部分落在邻居的盒子里（外壳右侧分隔线右侧 2.5px 在 `AgentDock`
    // 里，而面板是 `md:sticky` 定位元素）。层级必须为正，否则声明的 12px 会被
    // 后绘制的面板盖掉一部分 —— 这不是样式口味，是命中宽度是否成立。
    expect(HIT_TARGET_Z_INDEX).toBeGreaterThan(0)
    // 外壳分隔线在 md 以下本来就不渲染（`hidden md:block`），不需要越过移动端
    // 导航抽屉的 z-40；取小值是为了不与浮层抢层级。
    expect(HIT_TARGET_Z_INDEX).toBeLessThan(40)
  })
})
