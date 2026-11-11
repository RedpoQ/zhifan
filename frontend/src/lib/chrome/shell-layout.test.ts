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
  SHELL_MAX_WIDTHS,
  SHELL_MIN_WIDTHS,
  SHELL_RATIO_LIMITS,
  SHELL_REFERENCE_WIDTH,
  SHELL_RESIZER_WIDTH,
  SHELL_ROOT_SPLIT,
  SHELL_SIDEBAR_LEAF,
  buildShellTree,
  clampMainRatio,
  clampShellRatiosToWidth,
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
  type ShellRatios,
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

describe('ratio bounds come from width intervals, not the old 260/480 px caps', () => {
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
    // 窄窗口下比例上界由“给中央留 360px”决定；换算按**可用宽**（已减分隔线），
    // 所以侧栏恰好停在 usable - 360。宽窗口才触到 60% / 864px 的限。
    const narrow = sidebarMaxRatio(700, false)
    const wide = sidebarMaxRatio(1440, false)
    const narrowUsable = 700 - SHELL_RESIZER_WIDTH
    expect(narrow).toBeLessThan(wide)
    expect(Math.round(narrow * narrowUsable)).toBe(narrowUsable - SHELL_MIN_WIDTHS.center)
    expect(pxFromRatio(wide, 1440)).toBeGreaterThan(pxFromRatio(narrow, 700))
  })

  it('lowers the sidebar upper bound when the agent panel is open', () => {
    expect(sidebarMaxRatio(1440, true)).toBeLessThan(sidebarMaxRatio(1440, false))
  })

  it('uses 48px / 360px / 240px as the only width floors', () => {
    expect(pxFromRatio(sidebarMinRatio(1440), 1440)).toBe(SHELL_MIN_WIDTHS.sidebar)
    const bounds = mainRatioBounds(1440, SIDEBAR_DEFAULT_RATIO, true)
    // 第二层宽度 = 可用宽（整壳 - 两条分隔线）- 侧栏；px 区间按它换算。
    const usable = 1440 - SHELL_RESIZER_WIDTH * 2
    const second = usable - usable * SIDEBAR_DEFAULT_RATIO
    expect(Math.round(bounds.min * second)).toBe(SHELL_MIN_WIDTHS.center)
    expect(Math.round((1 - bounds.max) * second)).toBe(SHELL_MIN_WIDTHS.agent)
    // 没有旧的 480px 上限：960px 的 Agent 上限由“两个中央最小栏 + 它自己”推出。
    expect(Math.round((1 - bounds.max) * second)).toBeLessThan(SHELL_MAX_WIDTHS.agent)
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
    expect(geometry.sidebar.first / geometry.sidebar.extent).toBeCloseTo(sidebarMinRatio(1440), 10)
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

/**
 * 窄窗口夹取：比例必须始终落在「px 区间」里，而不只是受比例安全界约束。
 *
 * 这里用独立的像素换算（`usable = 整壳 - 可见分隔线`）复核结果，避免用被测函数
 * 自己证明自己。
 */
describe('narrow-window clamp turns ratios into px intervals', () => {
  const WIDTHS = [1024, 1200, 1440, 2000]
  const visibility = (agentOpen: boolean) => ({ sidebarCollapsed: false, agentOpen })

  function columns(ratios: ShellRatios, width: number, agentOpen: boolean) {
    const usable = width - SHELL_RESIZER_WIDTH * (agentOpen ? 2 : 1)
    const sidebar = usable * ratios.sidebar
    const second = usable - sidebar
    return {
      sidebar,
      center: agentOpen ? second * ratios.main : second,
      agent: agentOpen ? second * (1 - ratios.main) : 0,
    }
  }

  it('keeps center >= 360px and each side column inside its px interval at 1024/1200/1440/2000', () => {
    // 两种对抗输入：侧栏过宽（挤中央）、侧栏过窄（把 Agent 顶到 px 上限）。
    const inputs: ShellRatios[] = [
      { sidebar: 0.9, main: 0.02 },
      { sidebar: 0.02, main: 0.1 },
    ]

    for (const width of WIDTHS) {
      for (const agentOpen of [false, true]) {
        for (const input of inputs) {
          const { ratios } = clampShellRatiosToWidth(input, width, visibility(agentOpen))
          const px = columns(ratios, width, agentOpen)

          expect(px.center).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.center - 1e-6)
          expect(px.sidebar).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.sidebar - 1e-6)
          expect(px.sidebar).toBeLessThanOrEqual(SHELL_MAX_WIDTHS.sidebar + 1e-6)
          if (agentOpen) {
            expect(px.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent - 1e-6)
            expect(px.agent).toBeLessThanOrEqual(SHELL_MAX_WIDTHS.agent + 1e-6)
          }
        }
      }
    }
  })

  it('is idempotent: a second clamp is a no-op at every width', () => {
    for (const width of WIDTHS) {
      for (const agentOpen of [false, true]) {
        const first = clampShellRatiosToWidth({ sidebar: 0.9, main: 0.02 }, width, visibility(agentOpen))
        const second = clampShellRatiosToWidth(first.ratios, width, visibility(agentOpen))

        expect(first.changed).toBe(true)
        expect(second.changed).toBe(false)
        expect(second.ratios).toEqual(first.ratios)
      }
    }
  })

  it('leaves the user-visible defaults untouched on wide windows (no write-back)', () => {
    for (const width of WIDTHS) {
      const closed = clampShellRatiosToWidth(
        { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
        width,
        visibility(false),
      )
      expect(closed.changed).toBe(false)
      expect(closed.ratios).toEqual({ sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO })
    }

    // Agent 打开时，1024 宽下的默认 25% Agent 只有 ~222px（< 240），是唯一需要夹的宽度。
    for (const width of [1200, 1440, 2000]) {
      const open = clampShellRatiosToWidth(
        { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
        width,
        visibility(true),
      )
      expect(open.changed).toBe(false)
      expect(open.ratios).toEqual({ sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO })
    }
  })

  it('writes back at 1024 when the default agent share would drop below its 240px floor', () => {
    const narrow = clampShellRatiosToWidth(
      { sidebar: SIDEBAR_DEFAULT_RATIO, main: AGENT_DEFAULT_RATIO },
      1024,
      visibility(true),
    )

    expect(narrow.changed).toBe(true)
    expect(columns(narrow.ratios, 1024, true).agent).toBeCloseTo(SHELL_MIN_WIDTHS.agent, 6)
  })
})
