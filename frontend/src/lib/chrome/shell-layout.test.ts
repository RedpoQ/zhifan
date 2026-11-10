import { describe, expect, it } from 'vitest'

import {
  AGENT_DEFAULT_RATIO,
  DEFAULT_CHROME_LAYOUT,
  SIDEBAR_DEFAULT_RATIO,
  sanitizeChromeLayout,
} from '@/lib/chrome/layout-preferences'
import {
  SHELL_AGENT_LEAF,
  SHELL_CENTER_LEAF,
  SHELL_MIN_WIDTHS,
  SHELL_RATIO_LIMITS,
  SHELL_REFERENCE_WIDTH,
  SHELL_RESIZER_WIDTH,
  SHELL_ROOT_SPLIT,
  SHELL_SIDEBAR_LEAF,
  buildShellTree,
  clampMainRatio,
  clampSidebarRatio,
  effectiveShellRatios,
  mainRatioBounds,
  pxFromRatio,
  ratioDelta,
  resolveShellWidth,
  shellHandleGeometries,
  shellLeafShares,
  sidebarMaxRatio,
  sidebarMinRatio,
} from '@/lib/chrome/shell-layout'

/**
 * 外壳 split tree 的纯函数层。
 *
 * 这里只测「树 / 比例 / 上界」的算术，不测 DOM：交互侧（拖拽、键盘、折叠触发）
 * 由 `components/layout/ChromeLayout.test.tsx` 覆盖。
 */
describe('shell split tree shape', () => {
  it('is split(sidebar | split(center | agent)) with all three columns as leaves', () => {
    const tree = buildShellTree({ sidebar: 0.2, main: 0.7 }, { sidebarCollapsed: false, agentOpen: true })

    expect(tree.kind).toBe('split')
    if (tree.kind !== 'split') throw new Error('根节点必须是 split')
    expect(tree.splitId).toBe(SHELL_ROOT_SPLIT)
    expect(tree.axis).toBe('horizontal')
    expect(tree.ratio).toBe(0.2)
    expect(tree.first).toEqual({ kind: 'pane', paneId: SHELL_SIDEBAR_LEAF })

    const main = tree.second
    if (main.kind !== 'split') throw new Error('第二层必须是 split')
    expect(main.axis).toBe('horizontal')
    expect(main.ratio).toBe(0.7)
    // 中央仍然是 leaf：它内部的 workspace tree 属于内容层，外壳不重写它。
    expect(main.first).toEqual({ kind: 'pane', paneId: SHELL_CENTER_LEAF })
    expect(main.second).toEqual({ kind: 'pane', paneId: SHELL_AGENT_LEAF })
  })

  it('expresses collapse and closed panel as ratio 0 without dropping nodes', () => {
    const tree = buildShellTree({ sidebar: 0.2, main: 0.7 }, { sidebarCollapsed: true, agentOpen: false })
    if (tree.kind !== 'split' || tree.second.kind !== 'split') throw new Error('形状不对')
    expect(tree.ratio).toBe(0)
    expect(tree.second.ratio).toBe(1)
    // 折叠/关闭不销毁节点：三个 leaf 仍然在树里。
    expect(tree.first).toEqual({ kind: 'pane', paneId: SHELL_SIDEBAR_LEAF })
    expect(tree.second.second).toEqual({ kind: 'pane', paneId: SHELL_AGENT_LEAF })
  })

  it('keeps the stored ratio untouched when collapsing, and re-applies it when expanded', () => {
    const ratios = { sidebar: 0.22, main: 0.64 }
    expect(effectiveShellRatios(ratios, { sidebarCollapsed: true, agentOpen: true })).toEqual({
      sidebar: 0,
      main: 0.64,
    })
    expect(effectiveShellRatios(ratios, { sidebarCollapsed: false, agentOpen: true })).toEqual(ratios)
  })
})

describe('shell leaf shares', () => {
  it('distributes the whole shell exactly (shares sum to 1, no px involved)', () => {
    const shares = shellLeafShares({ sidebar: 0.2, main: 0.7 }, { sidebarCollapsed: false, agentOpen: true })
    expect(shares[SHELL_SIDEBAR_LEAF]).toBeCloseTo(0.2, 10)
    expect(shares[SHELL_CENTER_LEAF]).toBeCloseTo(0.8 * 0.7, 10)
    expect(shares[SHELL_AGENT_LEAF]).toBeCloseTo(0.8 * 0.3, 10)
    const total = Object.values(shares).reduce((sum, value) => sum + value, 0)
    expect(total).toBeCloseTo(1, 10)
  })

  it('gives the collapsed sidebar zero and hands its share back to the center/agent layer', () => {
    const shares = shellLeafShares({ sidebar: 0.2, main: 0.7 }, { sidebarCollapsed: true, agentOpen: true })
    expect(shares[SHELL_SIDEBAR_LEAF]).toBe(0)
    expect(shares[SHELL_CENTER_LEAF]).toBeCloseTo(0.7, 10)
    expect(shares[SHELL_AGENT_LEAF]).toBeCloseTo(0.3, 10)
  })

  it('gives the closed agent zero so the center takes the rest', () => {
    const shares = shellLeafShares({ sidebar: 0.2, main: 0.7 }, { sidebarCollapsed: false, agentOpen: false })
    expect(shares[SHELL_AGENT_LEAF]).toBe(0)
    expect(shares[SHELL_CENTER_LEAF]).toBeCloseTo(0.8, 10)
  })
})

describe('ratio bounds come from minimum widths, not px caps', () => {
  it('has no 260px sidebar cap: the upper bound is a readable-center bound in a ratio ceiling, not a px cap', () => {
    const width = SHELL_REFERENCE_WIDTH
    const max = sidebarMaxRatio(width, false)
    const proportional = 1 - (SHELL_MIN_WIDTHS.center + SHELL_RESIZER_WIDTH * 2) / width
    // 1440 宽下比例上界取“留 360px 中央”与 60% 比例安全界里更严的那个。
    expect(max).toBeCloseTo(Math.min(proportional, SHELL_RATIO_LIMITS.sidebar.max), 10)
    // 两种情形都远超旧的 260px 经验上限。
    expect(pxFromRatio(max, width)).toBeGreaterThan(260)
    expect(pxFromRatio(proportional, width)).toBeGreaterThan(260)
  })

  it('turns a pixel allowance into a growing ratio as the shell shrinks', () => {
    // 窄窗口下比例上界由“给中央留 360px”决定（比例随窗口变窄而变小，px 也随之变小），
    // 宽窗口才触到比例安全界。两者都是比例造成的，不是写死的 px。
    const narrow = sidebarMaxRatio(700, false)
    const wide = sidebarMaxRatio(1440, false)
    expect(narrow).toBeLessThan(wide)
    expect(pxFromRatio(narrow, 700)).toBe(700 - SHELL_MIN_WIDTHS.center - SHELL_RESIZER_WIDTH * 2)
    expect(pxFromRatio(wide, 1440)).toBeGreaterThan(pxFromRatio(narrow, 700))
  })

  it('lowers the sidebar upper bound when the agent panel is open', () => {
    expect(sidebarMaxRatio(1440, true)).toBeLessThan(sidebarMaxRatio(1440, false))
  })

  it('uses 48px / 360px / 240px as the only width floors', () => {
    expect(pxFromRatio(sidebarMinRatio(1440), 1440)).toBe(SHELL_MIN_WIDTHS.sidebar)
    const bounds = mainRatioBounds(1440, SIDEBAR_DEFAULT_RATIO, true)
    const second = 1440 * (1 - SIDEBAR_DEFAULT_RATIO)
    expect(Math.round(bounds.min * second)).toBe(SHELL_MIN_WIDTHS.center)
    expect(Math.round((1 - bounds.max) * second)).toBe(SHELL_MIN_WIDTHS.agent)
    // 没有 480px 上限：390px 宽的面板也算合法比例。
    expect(Math.round((1 - bounds.max) * second)).toBeLessThan(480)
  })

  it('clamps stored ratios to a writable range so hand-edited storage cannot break layout', () => {
    expect(clampSidebarRatio(-1)).toBe(SHELL_RATIO_LIMITS.sidebar.min)
    expect(clampSidebarRatio(99)).toBe(SHELL_RATIO_LIMITS.sidebar.max)
    expect(clampSidebarRatio(SHELL_RATIO_LIMITS.sidebar.max)).toBe(SHELL_RATIO_LIMITS.sidebar.max)
    expect(clampMainRatio(Number.NaN)).toBe(clampMainRatio(SHELL_RATIO_LIMITS.main.min))
  })
})

describe('pointer delta is converted through the span the ratio covers', () => {
  it('turns a pixel delta into a ratio delta using the given span', () => {
    expect(ratioDelta(144, 1440)).toBeCloseTo(0.1, 10)
    expect(pxFromRatio(ratioDelta(144, 1440), 1440)).toBe(144)
    // 跨度不同，同样的手势落在不同比例上——比例才是持久化的那个值。
    expect(ratioDelta(144, 2880)).toBeCloseTo(0.05, 10)
  })

  it('falls back to the reference width when nothing is measurable (jsdom, first paint)', () => {
    expect(resolveShellWidth(0, 0)).toBe(SHELL_REFERENCE_WIDTH)
    expect(resolveShellWidth(null, null)).toBe(SHELL_REFERENCE_WIDTH)
    expect(resolveShellWidth(0, 1280)).toBe(1280)
    expect(resolveShellWidth(900, 1280)).toBe(900)
  })
})

describe('resizer geometry: each handle spans its own split, not the whole shell', () => {
  const ratios = { sidebar: 0.12, main: 0.75 }
  const open = { sidebarCollapsed: false, agentOpen: true }
  const closed = { sidebarCollapsed: false, agentOpen: false }

  it('uses the whole usable width for the root split and excludes resizer widths', () => {
    const geometry = shellHandleGeometries(1440, ratios, closed)
    expect(geometry.sidebar.extent).toBe(1440 - SHELL_RESIZER_WIDTH)
    expect(geometry.sidebar.first).toBeCloseTo((1440 - SHELL_RESIZER_WIDTH) * ratios.sidebar, 10)

    // Agent 打开时多一条分隔线，两根共同的可用宽度都少 7px。
    const withAgent = shellHandleGeometries(1440, ratios, open)
    expect(withAgent.sidebar.extent).toBe(1440 - SHELL_RESIZER_WIDTH * 2)
  })

  it('spans only the center+agent layer for the agent handle', () => {
    const geometry = shellHandleGeometries(1440, ratios, open)
    const usable = 1440 - SHELL_RESIZER_WIDTH * 2
    const secondLayer = usable * (1 - ratios.sidebar)
    expect(geometry.agent.extent).toBeCloseTo(secondLayer - SHELL_RESIZER_WIDTH, 10)
    expect(geometry.agent.first).toBeCloseTo(geometry.agent.extent * ratios.main, 10)
    // 拿整壳宽度当跨度会少算这里的差值。
    expect(geometry.agent.extent).toBeLessThan(1440 - SHELL_RESIZER_WIDTH * 2)
  })

  it('makes the divider track the pointer 1:1 in pixels', () => {
    for (const visibility of [open, closed]) {
      const geometry = shellHandleGeometries(1280, ratios, visibility)
      for (const dx of [-137, -7, 0, 41, 260]) {
        const start = geometry.agent.first / geometry.agent.extent
        const next = start + ratioDelta(dx, geometry.agent.extent)
        expect(next * geometry.agent.extent - geometry.agent.first).toBeCloseTo(dx, 6)
      }
    }
  })

  it('starts from the rendered rail width while collapsed, so dragging back reacts immediately', () => {
    const geometry = shellHandleGeometries(1440, ratios, { sidebarCollapsed: true, agentOpen: false })
    expect(geometry.sidebar.first).toBe(SHELL_MIN_WIDTHS.sidebar)
    // 起点比例 = 48 ÷ 跨度，而不是存下的 0.12：拖动第一步就会改变宽度。
    expect(geometry.sidebar.first / geometry.sidebar.extent).toBeLessThan(ratios.sidebar)
    expect(geometry.sidebar.first / geometry.sidebar.extent).toBeCloseTo(sidebarMinRatio(1440 - SHELL_RESIZER_WIDTH), 10)
  })
})

describe('legacy px preferences migrate into ratios', () => {
  it('converts the old sidebarWidth / agentWidth instead of resetting the user layout', () => {
    const migrated = sanitizeChromeLayout({ sidebarWidth: 260, agentWidth: 480, agentOpen: true })
    expect(migrated.sidebarRatio).toBeCloseTo(260 / SHELL_REFERENCE_WIDTH, 10)
    const second = 1 - 260 / SHELL_REFERENCE_WIDTH
    expect(migrated.agentRatio).toBeCloseTo(1 - 480 / SHELL_REFERENCE_WIDTH / second, 10)
    // 开合标记不是 px，原样保留。
    expect(migrated.agentOpen).toBe(true)
    expect(migrated.sidebarCollapsed).toBe(false)
  })

  it('keeps a legacy width above the old 260px cap instead of clipping it', () => {
    const migrated = sanitizeChromeLayout({ sidebarWidth: 400 })
    expect(pxFromRatio(migrated.sidebarRatio, SHELL_REFERENCE_WIDTH)).toBe(400)
  })

  it('prefers the new ratio fields when both shapes are present', () => {
    const migrated = sanitizeChromeLayout({ sidebarWidth: 200, sidebarRatio: 0.3, agentRatio: 0.5 })
    expect(migrated.sidebarRatio).toBe(0.3)
    expect(migrated.agentRatio).toBe(0.5)
  })

  it('falls back to defaults for unreadable storage', () => {
    expect(sanitizeChromeLayout(null)).toEqual(DEFAULT_CHROME_LAYOUT)
    expect(sanitizeChromeLayout({ sidebarRatio: 'wide', agentRatio: Number.POSITIVE_INFINITY })).toEqual(
      DEFAULT_CHROME_LAYOUT,
    )
  })

  it('round-trips a migrated layout: writing ratios back is idempotent', () => {
    const migrated = sanitizeChromeLayout({ sidebarWidth: 200, agentWidth: 300 })
    expect(sanitizeChromeLayout(migrated)).toEqual(migrated)
    expect(migrated.agentRatio).toBeGreaterThan(AGENT_DEFAULT_RATIO)
  })
})
