import { describe, expect, it } from 'vitest'

import {
  SEPARATOR_REFERENCE_EXTENT,
  clampToRange,
  dragRatio,
  dragStartRatio,
  ratioDelta,
  resolveSeparatorExtent,
  stepRatio,
} from '@/lib/chrome/separator-geometry'
import { SHELL_MIN_WIDTHS, SHELL_REFERENCE_WIDTH, ratioDelta as shellRatioDelta } from '@/lib/chrome/shell-layout'

/**
 * 分隔线换算只有一份（`.logs/AUDIT_UX_20261112.md` F11）。
 *
 * 外壳三栏与内容分屏的**刻度**不同（步长 0.01 / 0.05、区间由各自场景决定），但
 * 「指针位移怎么变成比例」「按键怎么夹取」必须同一条算术。这个文件钉住那条算术，
 * 并确认 `shell-layout` 的同名导出还指向同一份实现（既有导入路径不变）。
 */
describe('分隔线换算：指针位移 → 比例', () => {
  it('用这条比例覆盖的跨度换算，不拿整屏宽度近似', () => {
    expect(ratioDelta(144, 1440)).toBeCloseTo(0.1, 10)
    expect(ratioDelta(144, 2880)).toBeCloseTo(0.05, 10)
    // 跨度是负数 / 非有限值时退到参考跨度，除数永远有效。
    expect(ratioDelta(144, 0)).toBeCloseTo(144 / SEPARATOR_REFERENCE_EXTENT, 10)
    expect(ratioDelta(144, Number.NaN)).toBeCloseTo(144 / SEPARATOR_REFERENCE_EXTENT, 10)
    expect(resolveSeparatorExtent(-5)).toBe(SEPARATOR_REFERENCE_EXTENT)
  })

  it('与 shell-layout 的同名导出是同一份实现', () => {
    expect(SHELL_REFERENCE_WIDTH).toBe(SEPARATOR_REFERENCE_EXTENT)
    expect(shellRatioDelta).toBe(ratioDelta)
  })

  it('起点比例来自第一栏实际宽度，折叠时就是图标栏', () => {
    const extent = 1440 - 7
    // 展开：48px 图标栏 / 跨度 —— 从折叠状态拖回来立刻有反馈。
    expect(dragStartRatio({ extent, first: SHELL_MIN_WIDTHS.sidebar }, 0.12)).toBeCloseTo(
      SHELL_MIN_WIDTHS.sidebar / extent,
      10,
    )
    // 正常：第一栏宽度 ÷ 跨度（= 存下的比例）。
    expect(dragStartRatio({ extent, first: extent * 0.12 }, 0)).toBeCloseTo(0.12, 10)
    // 测不到宽度时退到调用方当前的比例。
    expect(dragStartRatio({ extent: 0, first: 0 }, 0.37)).toBe(0.37)
    expect(dragStartRatio({ extent: 800, first: 0 }, 0.37)).toBe(0.37)
  })

  it('拖动中的下一比例 = 起点 + 位移换算，再夹到调用方区间', () => {
    expect(dragRatio(0.5, 100, 400, 0.1, 0.9)).toBeCloseTo(0.75, 10)
    // 同一手势在两个不同跨度上得到不同比例（比例才是持久化的那个值）。
    expect(dragRatio(0.5, 100, 800, 0.1, 0.9)).toBeCloseTo(0.625, 10)
    expect(dragRatio(0.5, 5000, 400, 0.1, 0.9)).toBe(0.9)
    expect(dragRatio(0.5, -5000, 400, 0.1, 0.9)).toBe(0.1)
    // 外壳允许折叠到 0：下界由调用方给，不写死在换算里。
    expect(dragRatio(0.05, -5000, 400, 0, 0.6)).toBe(0)
  })
})

describe('分隔线换算：方向键步进', () => {
  it('方向只翻符号，步长与区间由调用方给', () => {
    expect(stepRatio(0.5, 1, 0.01, 0.03, 0.6)).toBeCloseTo(0.51, 10)
    expect(stepRatio(0.5, -1, 0.01, 0.03, 0.6)).toBeCloseTo(0.49, 10)
    // 内容分屏的步长是另一个值：不统一成一个常量。
    expect(stepRatio(0.5, 1, 0.05, 0.1, 0.9)).toBeCloseTo(0.55, 10)
  })

  it('夹取到调用方的区间，越界就停在边界', () => {
    expect(stepRatio(0.9, 1, 0.05, 0.1, 0.9)).toBe(0.9)
    expect(stepRatio(0.1, -1, 0.05, 0.1, 0.9)).toBe(0.1)
    expect(stepRatio(0, -1, 0.01, 0, 0.6)).toBe(0)
  })

  it('非有限值退到下界（手改存储值也不该算出 NaN）', () => {
    expect(clampToRange(Number.NaN, 0.1, 0.9)).toBe(0.1)
    expect(clampToRange(Number.POSITIVE_INFINITY, 0.1, 0.9)).toBe(0.1)
  })
})
