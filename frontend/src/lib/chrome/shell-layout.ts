/**
 * 外壳三栏的宽度算术（纯函数层）。
 *
 * 三栏是 **px 模型**，不是窗口比例模型（2026-11-13 布局 P0，机制对齐 Obsidian
 * 的 sidedock）：左导航与右 Agent 的宽度是用户选择的绝对像素，窗口变宽时多出来的
 * 宽度全部归中央工作区。之前存的是 0–1 比例，于是 1440 → 2560 时侧栏会从 173px
 * 自己长到 307px——用户从没要求它变宽。
 *
 * 布局本身（谁在左、谁在右、入口有哪些）不在这里：这里是**算术**，只有两个入口，
 * 各管一件事：
 * - {@link fitShellColumns}：**渲染**用（纯函数，不写存储）。输入是存下的 px 偏好
 *   与当前外壳宽，输出这一帧真的画得出来的三栏 px、各栏可拖动区间，以及「是否被
 *   窗口临时夹窄」。窗口变窄时它只夹渲染，**不改写用户偏好**；窗口再宽回来，
 *   用户拖过的 px 原样恢复。
 * - {@link sanitizeChromeLayout} 在 `layout-preferences.ts`：**存储**用。旧比例
 *   （`sidebarRatio` / `agentRatio`）在这里换算成 px 迁移，坏值回退默认值。
 *
 * 折叠不是比例 0，而是「48px 产品图标轨」：左栏的四个导航入口、图标、顺序、路由
 * 全部保留（文字层由 `Sidebar` 的 container query 按 130px 自行隐藏）。
 *
 * 拖动期间**不写 React 状态**：`AppShell` 用 `getChromeLayout` 之外的 ref + CSS
 * 变量（`--shell-sidebar-width` / `--shell-agent-width`）直接改 style，松手才提交
 * 一次。两侧面板用 `flex: 0 0 auto; width: var(...)`，中央用 `flex: 1 1 0` 吸收
 * 剩余宽度，所以拖动时布局引擎只重排必要的部分。
 */

import { clampToRange, type DragGeometry } from '@/lib/chrome/separator-geometry'

/** 分隔线拖动几何的服务实现只有一份（`separator-geometry.ts`），这里保留同名导出。 */
export type { DragGeometry }

/** 外壳三个栏位的 DOM 标识（`data-shell-leaf`）。 */
export const SHELL_SIDEBAR_LEAF = 'sidebar'
export const SHELL_CENTER_LEAF = 'center'
export const SHELL_AGENT_LEAF = 'agent'

/**
 * 三栏的绝对下限（px）：
 * - 侧栏 48px = 折叠后的产品图标轨（与 `Sidebar` 的图标栏同宽）；
 * - 中央 360px = 正文可读宽度（窗口更窄时按 `min(22.5rem, 40vw)` 跟着放宽）；
 * - Agent 240px = 聊天面板最低可用宽度。
 */
export const SHELL_MIN_WIDTHS = {
  sidebar: 48,
  center: 360,
  agent: 240,
} as const

/**
 * 「展开态」的最小宽度（px）：小于它就不再是文字栏，而是应当折叠成图标轨。
 * 侧栏 160px 是继承自 `09df6346` 的可读下限（再窄文字就只剩「概…」）。
 */
export const SHELL_EXPANDED_MIN_WIDTHS = {
  sidebar: 160,
  agent: 240,
} as const

/**
 * 折叠阈值（px）：**释放时**原始指针宽度小于它就折叠。阈值必须明显低于
 * {@link SHELL_EXPANDED_MIN_WIDTHS}，否则拖动会被展开态最小值先夹住，
 * 指针永远到不了阈值，折叠就永远不会发生（这是 P0 明确要求避开的问题）。
 *
 * 拖动下限（{@link SHELL_DRAG_FLOORS}）在阈值以下，所以「原始指针意图」可被观测。
 */
export const SHELL_COLLAPSE_THRESHOLDS = {
  sidebar: 140,
  agent: 200,
} as const

/**
 * 拖动时允许画到的最小 px：侧栏可以一路拖到图标轨；Agent 可以拖到阈值以下
 * （200 → 160）让「我打算收起」在松手前就可观察，但不会画成 0。
 */
export const SHELL_DRAG_FLOORS = {
  sidebar: SHELL_MIN_WIDTHS.sidebar,
  agent: SHELL_COLLAPSE_THRESHOLDS.agent - 40,
} as const

/** 两条分隔线各自占用的宽度（px），与 `PaneResizer` 的 `w-[7px]` 一致。 */
export const SHELL_RESIZER_WIDTH = 7

/** 半屏分屏自动收折侧栏阈值（px）：768–959px 时自动收折为 48px 图标轨，不覆盖用户存储偏好。 */
export const SHELL_AUTO_COLLAPSE_SIDEBAR_PX = 960

/**
 * 兼容工作台 `/study` 的 Agent 窄栏宽度（px）：Agent 关闭时它仍然渲染一个
 * 「打开 Agent」的竖条（`AgentDock` 的 `rail` 模式），`shrink-0` 且占真实布局宽度，
 * 所以它是**第四块**占位，必须从三栏的可用跨度里扣掉。
 *
 * 数值与 `AgentDock` 的 `w-11`（2.75rem = 44px）同源：那边直接用这个常量。
 */
export const SHELL_AGENT_RAIL_WIDTH = 44

/**
 * 测不到真实宽度时的兜底（jsdom、首帧、隐私模式下 `clientWidth === 0`）。
 * 旧比例偏好换算成 px 时也用这个参考宽度。
 */
export const SHELL_REFERENCE_WIDTH = 1440

/**
 * 防手改存储值/异常窗口把一栏拉到荒谬宽度的安全上界（px）。真正的功能上界是
 * 「可用宽 - 其他栏最小值」，见 {@link fitShellColumns}；不是 864/960 这类硬墙。
 */
export const SHELL_MAX_WIDTHS = {
  sidebar: 2400,
  agent: 2400,
} as const

export type ShellWidths = {
  /** 侧栏展开时的宽度（px）。折叠时不改动它，展开回到这个值。 */
  sidebar: number
  /** Agent 面板展开时的宽度（px）。关闭时不改动它，重开回到这个值。 */
  agent: number
}

export type ShellVisibility = {
  sidebarCollapsed: boolean
  agentOpen: boolean
  /** 左导航栏是否有独立的分隔线可拖动（默认 true，外壳固定两档时传 false）。 */
  sidebarResizable?: boolean
  /**
   * Agent 关闭时右侧是否还留着 {@link SHELL_AGENT_RAIL_WIDTH} 的恢复入口窄栏
   * （只有 `/study` 用：它自己有全宽顶栏，没有地方放恢复图标）。省略 = 不留。
   */
  agentRail?: boolean
}

/**
 * 外壳宽度：先看真实 clientWidth，再看窗口宽度，最后回落到参考宽度。
 * jsdom 与首帧都走兜底，保证 px ↔ 逻辑换算永远有确定的除数。
 */
export function resolveShellWidth(clientWidth?: number | null, windowWidth?: number | null): number {
  for (const candidate of [clientWidth, windowWidth]) {
    if (typeof candidate === 'number' && Number.isFinite(candidate) && candidate > 0) return candidate
  }
  return SHELL_REFERENCE_WIDTH
}

/**
 * 可用宽度：flex 先给可见分隔线 7px，`/study` 的 Agent 窄栏开着时再给
 * {@link SHELL_AGENT_RAIL_WIDTH}，剩下的才分给三栏。
 */
export function shellUsableWidth(
  shellWidth?: number | null,
  agentOpen = false,
  agentRail = false,
): number {
  const resizers = SHELL_RESIZER_WIDTH * (agentOpen ? 2 : 1)
  const rail = shellAgentRailWidth(agentOpen, agentRail)
  return Math.max(resolveShellWidth(shellWidth) - resizers - rail, 1)
}

/**
 * 这一帧 Agent 窄栏实际占的宽度：只有「/study + Agent 关闭」时才有，
 * 面板一打开它就是面板本身（`AgentDock` 只渲染其中一块）。
 */
export function shellAgentRailWidth(agentOpen: boolean, agentRail = false): number {
  return agentRail && !agentOpen ? SHELL_AGENT_RAIL_WIDTH : 0
}

/**
 * 中央栏在 CSS 里的最小宽度：`min(22.5rem, 40vw)`。22.5rem = 360px =
 * {@link SHELL_MIN_WIDTHS.center}，40vw 让窗口窄到 900px 以下时下限跟着窗口缩，
 * 而不是把两侧栏挤到容器外。{@link shellCenterFloorPx} 是这个字符串的 px 版本，
 * 两处（`AppShell` 的 inline style 与 {@link fitShellColumns}）共用同一份定义。
 */
export const SHELL_CENTER_MIN_WIDTH_CSS = 'min(22.5rem, 40vw)'

/** `min(22.5rem, 40vw)` 里的 40vw。 */
export const SHELL_CENTER_MIN_VIEWPORT_FRACTION = 0.4

/** 中央栏当前的实际下限（px）：`min(360, 0.4 × 外壳宽)`。 */
export function shellCenterFloorPx(shellWidth?: number | null): number {
  return Math.min(
    SHELL_MIN_WIDTHS.center,
    SHELL_CENTER_MIN_VIEWPORT_FRACTION * resolveShellWidth(shellWidth),
  )
}

/** 一帧里三栏各占多少 px，以及各栏在当前窗口里可拖动的区间。 */
export type ShellFit = {
  /** 扣掉可见分隔线与 `/study` 窄栏后的可用跨度。 */
  usable: number
  /** 可见分隔线占用的总宽（7 / 14）。 */
  resizers: number
  /** `/study` 的 Agent 窄栏占宽（0 或 {@link SHELL_AGENT_RAIL_WIDTH}）。 */
  rail: number
  /** 这一帧中央栏的下限（{@link shellCenterFloorPx}）。 */
  centerFloor: number
  /** 三栏的实际渲染宽度（px）。Agent 关闭时为 0；侧栏折叠时为 48。 */
  widths: { sidebar: number; center: number; agent: number }
  /** 各栏在这一帧可拖到的 px 区间（侧栏下界就是 48px 图标轨）。 */
  bounds: {
    sidebar: { min: number; max: number }
    agent: { min: number; max: number }
  }
  /**
   * 渲染宽度与存下的偏好不同 = 这个窗口暂时夹住了它。存储**不会**被这个标记改写；
   * 用户主动拖动才会写回。
   */
  clamped: { sidebar: boolean; agent: boolean }
  /** 三栏下限之和已经超过可用宽：只有很窄的窗口才可能出现。 */
  overflowing: boolean
}

/**
 * 把「用户存下的 px 偏好」夹成「这一帧真的画得出来」的三栏宽度 + 拖动区间。
 *
 * 这是渲染路径**唯一**的夹取入口：`AppShell` 的 CSS 变量、两条分隔线的起点宽度、
 * 拖动区间都从这里取。它只看参数，不读窗口、不写存储，所以窄窗口/折叠/开关面板
 * 都不会改写用户存下的 px。
 *
 * 优先级（容器不够时按这个顺序让）：
 * 1. 中央保住 `min(360, 40vw)`（正文可读的下限）；
 * 2. Agent 先压到 240px 下限，再压侧栏；
 * 3. 上限由「可用宽 - 其他栏最小值」实时算出（不是 864/960 硬墙）。
 */
export function fitShellColumns(
  prefs: ShellWidths,
  shellWidth: number | null | undefined,
  visibility: ShellVisibility,
): ShellFit {
  const width = resolveShellWidth(shellWidth)
  const resizers =
    SHELL_RESIZER_WIDTH *
    (((visibility.sidebarResizable ?? true) ? 1 : 0) + (visibility.agentOpen ? 1 : 0))
  const rail = shellAgentRailWidth(visibility.agentOpen, visibility.agentRail)
  const usable = Math.max(width - resizers - rail, 1)
  const centerFloor = Math.min(shellCenterFloorPx(width), usable)
  const agentFloor = visibility.agentOpen ? SHELL_MIN_WIDTHS.agent : 0
  // `usable` 已经扣掉可见分隔线（两条各 7px），所以三栏宽度之和就是 usable。
  const overflowing = usable < SHELL_MIN_WIDTHS.sidebar + centerFloor + agentFloor

  // 侧栏：展开态不小于 160px（小于它就该折叠）；窗口不够时允许被临时压到图标轨
  // 与 160px 之间，入口本身始终还在。
  const sidebarCap = Math.max(
    SHELL_MIN_WIDTHS.sidebar,
    Math.min(SHELL_MAX_WIDTHS.sidebar, usable - centerFloor - agentFloor),
  )
  const sidebarPref = visibility.sidebarCollapsed
    ? SHELL_MIN_WIDTHS.sidebar
    : clampToRange(prefs.sidebar, SHELL_EXPANDED_MIN_WIDTHS.sidebar, SHELL_MAX_WIDTHS.sidebar)
  const sidebar = overflowing
    ? SHELL_MIN_WIDTHS.sidebar
    : clampToRange(sidebarPref, SHELL_MIN_WIDTHS.sidebar, sidebarCap)

  const second = Math.max(usable - sidebar, 1)
  // Agent 只在打开时占宽；上限同样由「给中央留最小宽」实时算出。
  const agentCap = visibility.agentOpen
    ? Math.max(SHELL_MIN_WIDTHS.agent, Math.min(SHELL_MAX_WIDTHS.agent, second - centerFloor))
    : 0
  const agentPref = clampToRange(prefs.agent, SHELL_MIN_WIDTHS.agent, SHELL_MAX_WIDTHS.agent)
  const agent = !visibility.agentOpen
    ? 0
    : overflowing
      ? SHELL_MIN_WIDTHS.agent
      : clampToRange(agentPref, SHELL_MIN_WIDTHS.agent, agentCap)
  const center = Math.max(second - agent, 0)

  return {
    usable,
    resizers,
    rail,
    centerFloor,
    widths: { sidebar, center, agent },
    bounds: {
      sidebar: { min: SHELL_MIN_WIDTHS.sidebar, max: sidebarCap },
      agent: { min: SHELL_MIN_WIDTHS.agent, max: agentCap },
    },
    clamped: {
      sidebar: sidebar !== prefs.sidebar && !visibility.sidebarCollapsed,
      agent: visibility.agentOpen && agent !== prefs.agent,
    },
    overflowing,
  }
}

/** 侧栏在 drag/键盘里使用的比例区间（比例口径 = px ÷ 可用跨度）。 */
export function shellSidebarRatioBounds(fit: ShellFit): { min: number; max: number } {
  return { min: fit.bounds.sidebar.min / fit.usable, max: fit.bounds.sidebar.max / fit.usable }
}

/** 侧栏渲染比例（折叠时就是 48px 图标轨的比例，不是 0）。 */
export function shellSidebarRatio(fit: ShellFit): number {
  return fit.widths.sidebar / fit.usable
}

/**
 * 第二层（中央 | Agent）的跨度：只覆盖侧栏右边那一段。Agent 分隔线的拖动与
 * 比例都以它为除数；拿整壳宽度去除会让分隔线跟不上指针。
 */
export function shellAgentLayerWidth(fit: ShellFit): number {
  return Math.max(fit.usable - fit.widths.sidebar, 1)
}

/** Agent 分隔线使用的比例（= 中央份额，始终是「左侧那一栏」的份额）。 */
export function shellAgentCenterRatio(fit: ShellFit): number {
  return fit.widths.center / shellAgentLayerWidth(fit)
}

/**
 * Agent 分隔线的拖动比例区间：比例是中央份额，所以「Agent 越宽 = 比例越小」。
 * 下界对应 Agent 的 px 上限，上界对应拖动下限 {@link SHELL_DRAG_FLOORS.agent}
 * （低于折叠阈值，折叠意图才可观测）。
 */
export function shellAgentRatioBounds(fit: ShellFit): { min: number; max: number } {
  const extent = shellAgentLayerWidth(fit)
  return {
    min: (extent - fit.bounds.agent.max) / extent,
    max: (extent - SHELL_DRAG_FLOORS.agent) / extent,
  }
}

/** 键盘 `End` 之外，方向键在展开态允许的最小比例（不会把栏位停在不合法宽度）。 */
export function shellSidebarKeyboardMinRatio(fit: ShellFit): number {
  return SHELL_EXPANDED_MIN_WIDTHS.sidebar / fit.usable
}

/** Agent 方向键允许的最小比例（对应 240px 面板，不会把它缩到折叠预览区）。 */
export function shellAgentKeyboardMinRatio(fit: ShellFit): number {
  return (shellAgentLayerWidth(fit) - SHELL_MIN_WIDTHS.agent) / shellAgentLayerWidth(fit)
}

/**
 * 两条分隔线各自的拖动几何。
 *
 * 外壳是 px 侧栏 + 中央吸收剩余宽度，所以每栏宽度就是 `fitShellColumns` 的结果。
 * `first` 用**实际渲染出来的宽度**而不是存下的偏好：侧栏折叠后存的是上次展开的
 * px，但实际宽度是 48px 图标轨；从实际宽度起算，拖回来才立刻有反馈。
 */
export function shellHandleGeometries(fit: ShellFit): {
  sidebar: DragGeometry
  agent: DragGeometry
} {
  return {
    sidebar: { extent: fit.usable, first: fit.widths.sidebar },
    agent: { extent: shellAgentLayerWidth(fit), first: fit.widths.center },
  }
}

/** 判断当前平台是否为 Apple（macOS / iOS），用于显示 ⌘ 或 Ctrl 快捷键提示。 */
export function isApplePlatform(platformHint?: string): boolean {
  const hint =
    platformHint ??
    (typeof navigator !== 'undefined'
      ? (
          (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData
            ?.platform ||
          navigator.platform ||
          navigator.userAgent ||
          ''
        )
      : '')
  return /mac|iphone|ipad|ipod/i.test(hint)
}

/** 按平台返回桌面快捷键文案（Apple 为 `⌘<key>`，其余为 `Ctrl+<key>`）。 */
export function formatPlatformShortcut(key: string, platformHint?: string): string {
  return isApplePlatform(platformHint) ? `⌘${key}` : `Ctrl+${key}`
}

/** 根据平台返回命令面板快捷键文案：Apple 平台展示 ⌘K，其余展示 Ctrl+K。 */
export function commandPaletteShortcutLabel(platformHint?: string): '⌘K' | 'Ctrl+K' {
  return isApplePlatform(platformHint) ? '⌘K' : 'Ctrl+K'
}
