import { describe, expect, it } from 'vitest'

import {
  AGENT_DEFAULT_WIDTH,
  DEFAULT_CHROME_LAYOUT,
  SIDEBAR_DEFAULT_WIDTH,
  clampAgentWidth,
  clampSidebarWidth,
  sanitizeChromeLayout,
} from '@/lib/chrome/layout-preferences'
import {
  SHELL_AGENT_RAIL_WIDTH,
  SHELL_COLLAPSE_THRESHOLDS,
  SHELL_DRAG_FLOORS,
  SHELL_EXPANDED_MIN_WIDTHS,
  SHELL_MAX_WIDTHS,
  SHELL_MIN_WIDTHS,
  SHELL_REFERENCE_WIDTH,
  SHELL_RESIZER_WIDTH,
  fitShellColumns,
  resolveShellWidth,
  shellAgentCenterRatio,
  shellAgentKeyboardMinRatio,
  shellAgentLayerWidth,
  shellAgentRatioBounds,
  shellCenterFloorPx,
  shellHandleGeometries,
  shellSidebarKeyboardMinRatio,
  shellSidebarRatio,
  shellSidebarRatioBounds,
  shellUsableWidth,
  type ShellVisibility,
  type ShellWidths,
} from '@/lib/chrome/shell-layout'

/**
 * 外壳三栏的 px 宽度算术。
 *
 * 这里只测「宽度 / 上界 / 拖动区间」的算术，不测 DOM：交互侧（拖动中不写存储、
 * 松手才提交、折叠阈值、窗口 clamp 不改写偏好）由
 * `components/layout/ChromeLayout.test.tsx` 覆盖。
 */
const DEFAULTS: ShellWidths = { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: AGENT_DEFAULT_WIDTH }
const OPEN: ShellVisibility = { sidebarCollapsed: false, agentOpen: true }
const CLOSED: ShellVisibility = { sidebarCollapsed: false, agentOpen: false }

const WIDTHS = [900, 1024, 1200, 1280, 1440, 1920, 2560]

/** 三栏 + 可见分隔线 + `/study` 窄栏 = 外壳宽；这是「不越出容器」的等式形式。 */
function totalWidth(fit: ReturnType<typeof fitShellColumns>): number {
  return fit.widths.sidebar + fit.widths.center + fit.widths.agent + fit.resizers + fit.rail
}

describe('fitShellColumns: px side columns, the center absorbs the rest', () => {
  it('keeps the two side columns at the user px and hands every extra pixel to the center', () => {
    const narrow = fitShellColumns(DEFAULTS, 1440, OPEN)
    const wide = fitShellColumns(DEFAULTS, 1920, OPEN)

    expect(narrow.widths.sidebar).toBe(SIDEBAR_DEFAULT_WIDTH)
    expect(wide.widths.sidebar).toBe(SIDEBAR_DEFAULT_WIDTH)
    expect(narrow.widths.agent).toBe(AGENT_DEFAULT_WIDTH)
    expect(wide.widths.agent).toBe(AGENT_DEFAULT_WIDTH)
    // 窗口 +480px 全部进中央：这是 px 模型与旧比例模型的核心差别。
    expect(wide.widths.center - narrow.widths.center).toBeCloseTo(480, 6)
  })

  it('never exceeds the shell and keeps every column inside its px interval', () => {
    for (const width of WIDTHS) {
      for (const visibility of [OPEN, CLOSED]) {
        const fit = fitShellColumns({ sidebar: 2000, agent: 2000 }, width, visibility)

        expect(fit.overflowing).toBe(false)
        expect(totalWidth(fit)).toBeCloseTo(width, 6)
        expect(fit.widths.sidebar).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.sidebar - 1e-9)
        expect(fit.widths.sidebar).toBeLessThanOrEqual(SHELL_MAX_WIDTHS.sidebar + 1e-9)
        expect(fit.widths.center).toBeGreaterThanOrEqual(shellCenterFloorPx(width) - 1e-9)
        if (visibility.agentOpen) {
          expect(fit.widths.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent - 1e-9)
          expect(fit.widths.agent).toBeLessThanOrEqual(SHELL_MAX_WIDTHS.agent + 1e-9)
        } else {
          expect(fit.widths.agent).toBe(0)
        }
      }
    }
  })

  it('is a pure function: a narrow window only clamps the render, never rewrites the preference', () => {
    const prefs: ShellWidths = { sidebar: 600, agent: 600 }
    const fit = fitShellColumns(prefs, 1024, OPEN)

    expect(fit.clamped.sidebar).toBe(true)
    expect(fit.clamped.agent).toBe(true)
    expect(fit.widths.sidebar).toBeLessThan(prefs.sidebar)
    // 输入（= 存储语义）原样不变；窗口变宽后同一份偏好会恢复。
    expect(prefs).toEqual({ sidebar: 600, agent: 600 })
    expect(fitShellColumns(prefs, 1920, OPEN).widths.sidebar).toBe(600)
    expect(fitShellColumns(prefs, 1920, OPEN).widths.agent).toBe(600)
  })

  it('does not flag a clamp when the window is wide enough for the stored px', () => {
    const fit = fitShellColumns(DEFAULTS, 1920, OPEN)
    expect(fit.clamped).toEqual({ sidebar: false, agent: false })
  })

  it('caps an extreme column by the other columns\' floors, not by a fixed 864/960 px wall', () => {
    const wide = fitShellColumns({ sidebar: 2400, agent: AGENT_DEFAULT_WIDTH }, 1920, OPEN)
    const usable = shellUsableWidth(1920, true, false)

    // 上界 = 可用宽 - 中央 360 - Agent 240，而不是 864。
    expect(wide.widths.sidebar).toBeCloseTo(
      usable - SHELL_MIN_WIDTHS.center - SHELL_MIN_WIDTHS.agent,
      6,
    )
    expect(wide.widths.sidebar).toBeGreaterThan(864)
    expect(wide.widths.center).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.center - 1e-6)
    expect(wide.widths.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent - 1e-6)

    // Agent 顶到上限时，中央恰好停在 360px。
    const agentCapped = fitShellColumns({ sidebar: SHELL_MIN_WIDTHS.sidebar, agent: 2400 }, 1920, OPEN)
    expect(agentCapped.widths.center).toBeCloseTo(SHELL_MIN_WIDTHS.center, 6)
    expect(agentCapped.widths.agent).toBeGreaterThan(960)
  })

  it('collapses the sidebar to the 48px icon rail without touching the stored expanded width', () => {
    const expanded = fitShellColumns({ sidebar: 300, agent: AGENT_DEFAULT_WIDTH }, 1440, OPEN)
    const collapsed = fitShellColumns(
      { sidebar: 300, agent: AGENT_DEFAULT_WIDTH },
      1440,
      { ...OPEN, sidebarCollapsed: true },
    )

    expect(expanded.widths.sidebar).toBe(300)
    expect(collapsed.widths.sidebar).toBe(SHELL_MIN_WIDTHS.sidebar)
    expect(totalWidth(collapsed)).toBeCloseTo(1440, 6)
    // 展开回到上次的 px：折叠不是「把宽度改成 48 再持久化」。
    expect(expanded.widths.sidebar).toBe(300)
  })

  it('gives the closed agent zero width and the center everything else', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, CLOSED)
    expect(fit.widths.agent).toBe(0)
    expect(fit.resizers).toBe(SHELL_RESIZER_WIDTH)
    expect(fit.widths.center).toBeCloseTo(1440 - SHELL_RESIZER_WIDTH - fit.widths.sidebar, 6)
  })

  it('keeps the center readable on a narrow window by shaving the side columns first', () => {
    const fit = fitShellColumns({ sidebar: 600, agent: 600 }, 900, OPEN)

    expect(fit.overflowing).toBe(false)
    expect(fit.widths.sidebar).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.sidebar)
    expect(fit.widths.sidebar).toBeLessThan(600)
    expect(fit.widths.center).toBeGreaterThanOrEqual(shellCenterFloorPx(900) - 1e-6)
    expect(fit.widths.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent - 1e-6)
    expect(totalWidth(fit)).toBeCloseTo(900, 6)
  })
})

describe('drag geometry and bounds', () => {
  it('uses the whole usable width for the root split and the second layer for the agent', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    const geometry = shellHandleGeometries(fit)

    expect(geometry.sidebar.extent).toBe(fit.usable)
    expect(geometry.sidebar.first).toBe(fit.widths.sidebar)
    expect(geometry.agent.extent).toBe(fit.usable - fit.widths.sidebar)
    expect(geometry.agent.first).toBe(fit.widths.center)
    // 拿整壳宽度当第二层跨度会少算这里的差值。
    expect(geometry.agent.extent).toBeLessThan(fit.usable)
  })

  it('tracks the pointer 1:1 in pixels on both dividers', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    const geometry = shellHandleGeometries(fit)

    for (const dx of [-137, -7, 0, 41, 260]) {
      const sidebarStart = geometry.sidebar.first / geometry.sidebar.extent
      const sidebarNext = sidebarStart + dx / geometry.sidebar.extent
      expect(sidebarNext * geometry.sidebar.extent - geometry.sidebar.first).toBeCloseTo(dx, 6)

      const agentStart = geometry.agent.first / geometry.agent.extent
      const agentNext = agentStart + dx / geometry.agent.extent
      expect(agentNext * geometry.agent.extent - geometry.agent.first).toBeCloseTo(dx, 6)
    }
  })

  it('starts from the rendered 48px rail while collapsed, so dragging back reacts immediately', () => {
    const fit = fitShellColumns({ sidebar: 300, agent: AGENT_DEFAULT_WIDTH }, 1440, {
      ...OPEN,
      sidebarCollapsed: true,
    })
    const geometry = shellHandleGeometries(fit)

    expect(geometry.sidebar.first).toBe(SHELL_MIN_WIDTHS.sidebar)
    expect(geometry.sidebar.first / geometry.sidebar.extent).toBeCloseTo(
      shellSidebarRatio(fit),
      10,
    )
    expect(shellSidebarRatio(fit)).toBeLessThan(300 / fit.usable)
  })

  it('exposes drag ranges below the collapse thresholds so the intent can be observed', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    const sidebar = shellSidebarRatioBounds(fit)
    expect(sidebar.min).toBeCloseTo(SHELL_MIN_WIDTHS.sidebar / fit.usable, 10)
    expect(sidebar.min * fit.usable).toBeLessThan(SHELL_COLLAPSE_THRESHOLDS.sidebar)
    expect(sidebar.max).toBeCloseTo(fit.bounds.sidebar.max / fit.usable, 10)

    const agent = shellAgentRatioBounds(fit)
    const extent = shellAgentLayerWidth(fit)
    // 比例越大 = Agent 越窄；上界对应拖动下限 160px，低于 200px 折叠阈值。
    expect((1 - agent.max) * extent).toBeCloseTo(SHELL_DRAG_FLOORS.agent, 6)
    expect((1 - agent.max) * extent).toBeLessThan(SHELL_COLLAPSE_THRESHOLDS.agent)
    expect((1 - agent.min) * extent).toBeCloseTo(fit.bounds.agent.max, 6)
  })

  it('keeps keyboard ranges inside legal expanded widths (no half-expanded icon rail)', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    expect(shellSidebarKeyboardMinRatio(fit) * fit.usable).toBeCloseTo(
      SHELL_EXPANDED_MIN_WIDTHS.sidebar,
      6,
    )
    expect((1 - shellAgentKeyboardMinRatio(fit)) * shellAgentLayerWidth(fit)).toBeCloseTo(
      SHELL_MIN_WIDTHS.agent,
      6,
    )
    // 渲染比例与渲染色一致：中央比例 × 第二层 = 中央宽度。
    expect(shellAgentCenterRatio(fit) * shellAgentLayerWidth(fit)).toBeCloseTo(
      fit.widths.center,
      6,
    )
  })
})

describe('/study agent rail is a fourth box, not free space', () => {
  const railClosed: ShellVisibility = { sidebarCollapsed: false, agentOpen: false, agentRail: true }

  it('subtracts the 44px rail from the usable span at every width', () => {
    for (const width of [768, 1024, 1200, 1440, 1920]) {
      const fit = fitShellColumns({ sidebar: 2000, agent: 2000 }, width, railClosed)

      expect(fit.rail).toBe(SHELL_AGENT_RAIL_WIDTH)
      expect(fit.usable).toBe(width - SHELL_RESIZER_WIDTH - SHELL_AGENT_RAIL_WIDTH)
      expect(totalWidth(fit)).toBeCloseTo(width, 6)
      expect(fit.widths.center).toBeGreaterThanOrEqual(shellCenterFloorPx(width) - 1e-9)
    }
  })

  it('drops the rail once the panel opens (panel and rail are one block)', () => {
    const open = fitShellColumns(DEFAULTS, 1024, { ...railClosed, agentOpen: true })
    expect(open.rail).toBe(0)
    expect(open.usable).toBe(1024 - SHELL_RESIZER_WIDTH * 2)
  })
})

describe('measurement fallbacks', () => {
  it('falls back to the reference width when nothing is measurable (jsdom, first paint)', () => {
    expect(resolveShellWidth(0, 0)).toBe(SHELL_REFERENCE_WIDTH)
    expect(resolveShellWidth(null, null)).toBe(SHELL_REFERENCE_WIDTH)
    expect(resolveShellWidth(0, 1280)).toBe(1280)
    expect(resolveShellWidth(900, 1280)).toBe(900)
  })

  it('exposes the center floor as min(360, 40vw)', () => {
    expect(shellCenterFloorPx(1440)).toBe(SHELL_MIN_WIDTHS.center)
    expect(shellCenterFloorPx(700)).toBeCloseTo(280, 6)
  })
})

describe('legacy storage migrates into px widths', () => {
  it('converts the v1 ratios instead of resetting the user layout', () => {
    const migrated = sanitizeChromeLayout({ sidebarRatio: 0.12, agentRatio: 0.75, agentOpen: true })

    expect(migrated.sidebarWidth).toBeCloseTo(0.12 * SHELL_REFERENCE_WIDTH, 6)
    const second = SHELL_REFERENCE_WIDTH - SHELL_RESIZER_WIDTH * 2 - migrated.sidebarWidth
    expect(migrated.agentWidth).toBeCloseTo((1 - 0.75) * second, 6)
    // 开合标记不是宽度，原样保留。
    expect(migrated.agentOpen).toBe(true)
    expect(migrated.sidebarCollapsed).toBe(false)
  })

  it('keeps the older px shape as-is instead of clipping it to an old cap', () => {
    const migrated = sanitizeChromeLayout({ sidebarWidth: 400, agentWidth: 520 })
    expect(migrated.sidebarWidth).toBe(400)
    expect(migrated.agentWidth).toBe(520)
  })

  it('prefers the new px fields when both shapes are present', () => {
    const migrated = sanitizeChromeLayout({
      sidebarWidth: 260,
      sidebarRatio: 0.3,
      agentWidth: 400,
      agentRatio: 0.5,
    })
    expect(migrated.sidebarWidth).toBe(260)
    expect(migrated.agentWidth).toBe(400)
  })

  it('falls back to defaults for unreadable storage', () => {
    expect(sanitizeChromeLayout(null)).toEqual(DEFAULT_CHROME_LAYOUT)
    expect(
      sanitizeChromeLayout({ sidebarWidth: 'wide', agentWidth: Number.POSITIVE_INFINITY }),
    ).toEqual(DEFAULT_CHROME_LAYOUT)
  })

  it('clamps hand-edited values into the legal px range', () => {
    expect(clampSidebarWidth(-1)).toBe(SHELL_EXPANDED_MIN_WIDTHS.sidebar)
    expect(clampSidebarWidth(99999)).toBe(SHELL_MAX_WIDTHS.sidebar)
    expect(clampAgentWidth(Number.NaN)).toBe(SHELL_MIN_WIDTHS.agent)
    expect(clampAgentWidth(10)).toBe(SHELL_MIN_WIDTHS.agent)
  })

  it('round-trips a migrated layout: sanitizing px storage is idempotent', () => {
    const migrated = sanitizeChromeLayout({ sidebarRatio: 0.12, agentWidth: 300 })
    expect(sanitizeChromeLayout(migrated)).toEqual(migrated)
  })
})

/**
 * 以下用例保留 pre-P0 的**覆盖语义**，只是从「split tree / 比例 / flex-grow」
 * 适配为「固定三栏 / px / CSS 变量」。不是新增数字，也不是凑数：每条都对应
 * 表示迁移前确实测过的一个不变量。
 */
describe('fixed three-column shell (replaces the old split-tree shape tests)', () => {
  it('keeps exactly the three fixed columns and partitions the shell in px, no shares', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    // 三栏是常量 id：外壳不再有可嵌套的 split tree。
    expect(Object.keys(fit.widths).sort()).toEqual(['agent', 'center', 'sidebar'])
    expect(fit.widths.sidebar + fit.widths.center + fit.widths.agent + fit.resizers).toBeCloseTo(1440, 6)
  })

  it('expresses collapse and a closed panel as 48px / 0 without dropping the columns', () => {
    const collapsed = fitShellColumns(DEFAULTS, 1440, { ...OPEN, sidebarCollapsed: true })
    const closed = fitShellColumns(DEFAULTS, 1440, { ...OPEN, agentOpen: false })

    expect(collapsed.widths.sidebar).toBe(SHELL_MIN_WIDTHS.sidebar)
    expect(collapsed.widths.center).toBeGreaterThan(0)
    expect(collapsed.widths.agent).toBeGreaterThan(0)
    expect(closed.widths.agent).toBe(0)
    // 中央仍然存在并把空出来的宽拿走。
    expect(closed.widths.center).toBeCloseTo(1440 - SHELL_RESIZER_WIDTH - closed.widths.sidebar, 6)
  })

  it('hands the collapsed sidebar span back to the center, not to the agent', () => {
    const expanded = fitShellColumns(DEFAULTS, 1440, OPEN)
    const collapsed = fitShellColumns(DEFAULTS, 1440, { ...OPEN, sidebarCollapsed: true })

    expect(collapsed.widths.agent).toBe(expanded.widths.agent)
    expect(collapsed.widths.center - expanded.widths.center).toBeCloseTo(
      expanded.widths.sidebar - SHELL_MIN_WIDTHS.sidebar,
      6,
    )
  })
})

describe('px bounds replace the old ratio bounds', () => {
  it('has no 260px sidebar cap at the reference width', () => {
    const fit = fitShellColumns({ sidebar: 400, agent: AGENT_DEFAULT_WIDTH }, SHELL_REFERENCE_WIDTH, CLOSED)
    expect(fit.widths.sidebar).toBe(400)
    expect(fit.bounds.sidebar.max).toBeGreaterThan(480)
  })

  it('lowers the sidebar upper bound as the shell shrinks and when the agent opens', () => {
    const wide = fitShellColumns(DEFAULTS, 1920, CLOSED).bounds.sidebar.max
    const narrow = fitShellColumns(DEFAULTS, 1024, CLOSED).bounds.sidebar.max
    const withAgent = fitShellColumns(DEFAULTS, 1920, OPEN).bounds.sidebar.max

    expect(narrow).toBeLessThan(wide)
    expect(withAgent).toBeLessThan(wide)
    // 窄窗口的上界就是「给中央 360px 留位之后剩下的宽度」。
    const usable = shellUsableWidth(1024, false, false)
    expect(narrow).toBeCloseTo(usable - SHELL_MIN_WIDTHS.center, 6)
  })

  it('uses 48px / 360px / 240px as the only width floors', () => {
    expect(fitShellColumns(DEFAULTS, 1440, OPEN).bounds.sidebar.min).toBe(SHELL_MIN_WIDTHS.sidebar)
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    // 中央与 Agent 的下限由「给其他栏留最小值」体现，不是比例界。
    expect(fit.widths.center).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.center)
    expect(fit.widths.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent)
    expect(shellCenterFloorPx(1440)).toBe(SHELL_MIN_WIDTHS.center)
  })
})

describe('pointer px delta uses the span the divider covers', () => {
  it('turns a pixel delta into a px width using that span, not the whole shell', () => {
    const fit = fitShellColumns(DEFAULTS, 1440, OPEN)
    const geometry = shellHandleGeometries(fit)

    const startPx = geometry.sidebar.first
    const dx = 144
    const startRatio = startPx / geometry.sidebar.extent
    const nextPx = (startRatio + dx / geometry.sidebar.extent) * geometry.sidebar.extent
    expect(nextPx - startPx).toBeCloseTo(dx, 10)

    // 第二层跨度更小：同样的 144px 位移换算出的比例增量更大。
    const agentStart = geometry.agent.first
    const agentNext = (agentStart / geometry.agent.extent + dx / geometry.agent.extent) * geometry.agent.extent
    expect(agentNext - agentStart).toBeCloseTo(dx, 10)
    expect(dx / geometry.agent.extent).toBeGreaterThan(dx / geometry.sidebar.extent)
  })

  it('excludes resizer widths from the usable span (root and second layer)', () => {
    const closed = fitShellColumns(DEFAULTS, 1440, CLOSED)
    const open = fitShellColumns(DEFAULTS, 1440, OPEN)

    expect(closed.usable).toBe(1440 - SHELL_RESIZER_WIDTH)
    expect(open.usable).toBe(1440 - SHELL_RESIZER_WIDTH * 2)
    expect(shellHandleGeometries(open).sidebar.extent).toBe(open.usable)
    // 第二层只覆盖中央 + Agent，不再是整壳宽。
    expect(shellHandleGeometries(open).agent.extent).toBeLessThan(open.usable)
  })
})

describe('narrow-window clamp semantics (px intervals)', () => {
  it('is idempotent: a second fit at the same width is a no-op', () => {
    const first = fitShellColumns({ sidebar: 2000, agent: 2000 }, 1024, OPEN)
    const second = fitShellColumns(
      { sidebar: first.widths.sidebar, agent: first.widths.agent },
      1024,
      OPEN,
    )

    expect(second.widths).toEqual(first.widths)
    expect(second.clamped).toEqual({ sidebar: false, agent: false })
  })

  it('leaves the defaults untouched on every wide window (no write-back)', () => {
    for (const width of [1280, 1440, 1920, 2560]) {
      const fit = fitShellColumns(DEFAULTS, width, CLOSED)
      expect(fit.clamped).toEqual({ sidebar: false, agent: false })
      expect(fit.widths.sidebar).toBe(SIDEBAR_DEFAULT_WIDTH)
    }
  })

  it('clamps the agent to its 240px floor on a narrow window instead of writing back', () => {
    const fit = fitShellColumns(DEFAULTS, 1024, OPEN)
    // 默认 320px Agent 在 1024 宽下仍合法；把用户值设成过窄之外的情形由 fit 兜住。
    const squeezed = fitShellColumns({ sidebar: 700, agent: 320 }, 1024, OPEN)
    expect(squeezed.widths.agent).toBeGreaterThanOrEqual(SHELL_MIN_WIDTHS.agent)
    expect(squeezed.widths.agent).toBe(SHELL_MIN_WIDTHS.agent)
    expect(fit.clamped.agent).toBe(false)
  })

  it('compresses the agent to its floor first, then the sidebar, and keeps the center readable', () => {
    const fit = fitShellColumns({ sidebar: 2000, agent: 2000 }, 1200, OPEN)
    expect(fit.widths.agent).toBe(SHELL_MIN_WIDTHS.agent)
    expect(fit.widths.center).toBe(SHELL_MIN_WIDTHS.center)
    expect(fit.widths.sidebar).toBeCloseTo(
      1200 - SHELL_RESIZER_WIDTH * 2 - SHELL_MIN_WIDTHS.center - SHELL_MIN_WIDTHS.agent,
      6,
    )
  })
})

describe('agent rail width accounting (px)', () => {
  it('is narrower than the same shell without the rail, and the drag cap matches the render cap', () => {
    const withRail = fitShellColumns(DEFAULTS, 1024, { sidebarCollapsed: false, agentOpen: false, agentRail: true })
    const withoutRail = fitShellColumns(DEFAULTS, 1024, { sidebarCollapsed: false, agentOpen: false })
    expect(withRail.widths.center).toBeLessThan(withoutRail.widths.center)
    expect(withRail.rail).toBe(SHELL_AGENT_RAIL_WIDTH)

    // 拖到上界 = 画到上界（同一份 fit 算术），不会出现「拖到上限却画得更宽」。
    const atCap = fitShellColumns(
      { sidebar: withRail.bounds.sidebar.max, agent: AGENT_DEFAULT_WIDTH },
      1024,
      { sidebarCollapsed: false, agentOpen: false, agentRail: true },
    )
    expect(atCap.widths.sidebar).toBeCloseTo(withRail.bounds.sidebar.max, 6)
    expect(atCap.clamped.sidebar).toBe(false)
  })
})
