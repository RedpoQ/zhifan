/**
 * 外壳三栏的 split tree（纯函数层）。
 *
 * 外壳根节点就是一层 split tree，三个常驻栏位都是 leaf：
 *
 * ```
 * root = split(horizontal, ratio=R1)          // 侧栏 vs 其余
 *          ├─ leaf(sidebar)                   // 左导航
 *          └─ split(horizontal, ratio=R2)     // 中央 vs Agent
 *                ├─ leaf(center)              // 中央（内部仍是 workspace tree）
 *                └─ leaf(agent)               // Agent 面板
 * ```
 *
 * 复用 `lib/workspace/layout.ts` 的节点类型（`LayoutNode`），但**不复用**它的
 * 比例钳制：内容分屏把比例钳到 [0.1, 0.9] 以保证每个 pane 都可读；外壳允许
 * 折叠成 0，并且上下界由三栏的 px 最小宽度决定，所以比例钳制在这里单独实现。
 *
 * 节点语义（与内容分屏一致）：`split.ratio` 是 **first 子树分到的比例**，
 * 渲染时 first 的 flex-grow 就是 `ratio`，second 是 `1 - ratio`。
 * 折叠就是「比例 → 0」：不销毁节点，`sidebar` / `agent` 只是 grow 变 0，
 * 视觉宽度由各自的 `min-width` 决定（侧栏图标栏 48px）。
 */

import type { LayoutNode } from '@/lib/workspace/layout'

/** 外壳三个 leaf 的 id：同时是 split tree 里的节点标识与渲染分派键。 */
export const SHELL_SIDEBAR_LEAF = 'shell.sidebar'
export const SHELL_CENTER_LEAF = 'shell.center'
export const SHELL_AGENT_LEAF = 'shell.agent'
export const SHELL_ROOT_SPLIT = 'shell.root'
export const SHELL_MAIN_SPLIT = 'shell.main'

/** 三栏最小可读宽度（px）。比例只受它们约束，没有 260/480 这类硬上限。 */
export const SHELL_MIN_WIDTHS = {
  sidebar: 48,
  center: 360,
  agent: 240,
} as const

/** 两条分隔线各自占用的宽度（px），与 `PaneResizer` 的 `w-[7px]` 一致。 */
export const SHELL_RESIZER_WIDTH = 7

/**
 * 测不到真实宽度时的兜底（jsdom、首帧、隐私模式下 `clientWidth === 0`）。
 * 旧 px 设置换算成比例时也用这个参考宽度。
 */
export const SHELL_REFERENCE_WIDTH = 1440

/**
 * 比例的硬边界：拖动与持久化**共用**这一份，所以存下来的一定拖得出来，不会刷新后被改写。
 *
 * 它们不是 px 上限（旧的 260 / 480）：上限取舍是「最小宽度优先」，即窗口够宽就能一直拖宽；
 * 这两个比例只防手改存储值或极端窗口下把某一栏拖成整屏。侧栏 60% 已经超过屏宽一半，
 * 中央 95% ≈ Agent 折到最窄。
 */
export const SHELL_RATIO_LIMITS = {
  sidebar: { min: 0.03, max: 0.6 },
  main: { min: 0.1, max: 0.95 },
} as const

export type ShellRatios = {
  /** R1：侧栏占整个外壳的比例。 */
  sidebar: number
  /** R2：中央在「中央 + Agent」这一层里占的比例。 */
  main: number
}

export type ShellVisibility = {
  sidebarCollapsed: boolean
  agentOpen: boolean
}

export function clampToRange(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(Math.max(value, min), max)
}

export function clampSidebarRatio(ratio: number): number {
  return clampToRange(ratio, SHELL_RATIO_LIMITS.sidebar.min, SHELL_RATIO_LIMITS.sidebar.max)
}

export function clampMainRatio(ratio: number): number {
  return clampToRange(ratio, SHELL_RATIO_LIMITS.main.min, SHELL_RATIO_LIMITS.main.max)
}

export function clampShellRatios(ratios: ShellRatios): ShellRatios {
  return {
    sidebar: clampSidebarRatio(ratios.sidebar),
    main: clampMainRatio(ratios.main),
  }
}

/** 折叠状态只改渲染比例，不改用户存下的比例：展开时回到上次的值。 */
export function effectiveShellRatios(ratios: ShellRatios, visibility: ShellVisibility): ShellRatios {
  return {
    sidebar: visibility.sidebarCollapsed ? 0 : clampSidebarRatio(ratios.sidebar),
    main: visibility.agentOpen ? clampMainRatio(ratios.main) : 1,
  }
}

/**
 * 外壳的 split tree。`ratio` 是 first 子树的比例；折叠与关闭都表达成 0/1，
 * 节点本身不消失（Agent 面板也仍然挂载，只是隐藏）。
 */
export function buildShellTree(ratios: ShellRatios, visibility: ShellVisibility): LayoutNode {
  const effective = effectiveShellRatios(ratios, visibility)
  return {
    kind: 'split',
    splitId: SHELL_ROOT_SPLIT,
    axis: 'horizontal',
    ratio: effective.sidebar,
    first: { kind: 'pane', paneId: SHELL_SIDEBAR_LEAF },
    second: {
      kind: 'split',
      splitId: SHELL_MAIN_SPLIT,
      axis: 'horizontal',
      ratio: effective.main,
      first: { kind: 'pane', paneId: SHELL_CENTER_LEAF },
      second: { kind: 'pane', paneId: SHELL_AGENT_LEAF },
    },
  }
}

/**
 * 每个 leaf 的 flex-grow 份额：从 root 一路乘下来。
 *
 * 单层 flex 行 + `flex-basis: 0` 时，剩余空间严格按 grow 因子分配，所以
 * 「sidebar = R1、center = (1-R1)·R2、agent = (1-R1)·(1-R2)」与嵌套 split 容器
 * 的结果完全一致；这样外壳保留扁平 DOM（侧栏的 sticky / 移动端抽屉行为不变），
 * 比例仍然只有一个所有者：上面这棵树。
 */
export function shellLeafShares(ratios: ShellRatios, visibility: ShellVisibility): Record<string, number> {
  const shares: Record<string, number> = {}
  const visit = (node: LayoutNode, share: number) => {
    if (node.kind === 'pane') {
      shares[node.paneId] = share
      return
    }
    visit(node.first, share * node.ratio)
    visit(node.second, share * (1 - node.ratio))
  }
  visit(buildShellTree(ratios, visibility), 1)
  return shares
}

/**
 * 外壳宽度：先看真实 clientWidth，再看窗口宽度，最后回落到参考宽度。
 * jsdom 与首帧都走兜底，保证比例换算永远有确定的除数。
 */
export function resolveShellWidth(clientWidth?: number | null, windowWidth?: number | null): number {
  for (const candidate of [clientWidth, windowWidth]) {
    if (typeof candidate === 'number' && Number.isFinite(candidate) && candidate > 0) return candidate
  }
  return SHELL_REFERENCE_WIDTH
}

/** 侧栏宽度的比例下界：图标栏本身（48px）就是最小可读宽度。 */
export function sidebarMinRatio(shellWidth: number): number {
  return SHELL_MIN_WIDTHS.sidebar / resolveShellWidth(shellWidth)
}

/**
 * 侧栏比例上界：给中央（以及打开时的 Agent）留下最小可读宽度。
 * 这里没有 260px 之类的经验上限——窗口够宽就能一直拖宽。
 */
export function sidebarMaxRatio(shellWidth: number, agentOpen: boolean): number {
  const width = resolveShellWidth(shellWidth)
  const reserved =
    SHELL_MIN_WIDTHS.center +
    (agentOpen ? SHELL_MIN_WIDTHS.agent : 0) +
    SHELL_RESIZER_WIDTH * 2
  const proportional = (width - reserved) / width
  return clampToRange(Math.min(proportional, SHELL_RATIO_LIMITS.sidebar.max), SHELL_RATIO_LIMITS.sidebar.min, SHELL_RATIO_LIMITS.sidebar.max)
}

/** 中央比例的上下界：两端都要给相邻栏位留出最小可读宽度。 */
export function mainRatioBounds(shellWidth: number, sidebarRatio: number, agentOpen: boolean): { min: number; max: number } {
  const width = resolveShellWidth(shellWidth)
  const second = Math.max(width * (1 - sidebarRatio), SHELL_MIN_WIDTHS.center + SHELL_RESIZER_WIDTH)
  const min = SHELL_MIN_WIDTHS.center / second
  const max = agentOpen ? (second - SHELL_MIN_WIDTHS.agent) / second : 1
  return {
    min: clampToRange(min, 0, 1),
    max: clampToRange(Math.max(max, min), 0, 1),
  }
}

/**
 * 指针位移（px）换成比例位移。拖拽用比例累加（起点比例 + 位移 ÷ 跨度），
 * 不做 px 累加，所以窗口换尺寸后同样的手势仍然落在同一比例上。
 *
 * `extent` 是**这条比例覆盖的像素跨度**（{@link shellHandleGeometries}），不是整壳宽度：
 * 第二层（中央 | Agent）只覆盖侧栏右边那一段，拿整壳宽度去除会让分隔线跟不上指针。
 */
export function ratioDelta(deltaX: number, extent: number): number {
  return deltaX / resolveShellWidth(extent)
}

/** 分隔线拖动需要的几何：比例覆盖的总跨度，以及拖拽起点对应的像素宽度。 */
export type DragGeometry = {
  /** 这条比例覆盖的跨度（px）。拖动 x 像素 = 比例变化 x ÷ extent。 */
  extent: number
  /** 折叠/展开后第一栏当前的实际宽度（px）；起点比例 = first ÷ extent。 */
  first: number
}

/**
 * 两条分隔线各自的拖动几何。
 *
 * 外壳是扁平 flex 行（`flex-basis: 0` + flex-grow = leaf 份额），所以每栏宽度严格
 * 等于「份额 × 可用跨度」。分隔线自身占 7px，且 Agent 关闭时不存在，可用跨度是
 * `width - 可见分隔线 × 7`；第二层再减掉侧栏与它自己的分隔线。
 *
 * `first` 用**实际渲染出来的宽度**而不是存下的比例：侧栏折叠后存的比例仍是上次的
 * 展开值，但实际宽度是 48px 图标栏；从实际宽度起算，拖回来才立刻有反馈。
 */
export function shellHandleGeometries(
  shellWidth: number,
  ratios: ShellRatios,
  visibility: ShellVisibility,
): { sidebar: DragGeometry; agent: DragGeometry } {
  const width = resolveShellWidth(shellWidth)
  const effective = effectiveShellRatios(ratios, visibility)
  const visibleResizers = visibility.agentOpen ? 2 : 1
  const usable = Math.max(width - SHELL_RESIZER_WIDTH * visibleResizers, SHELL_RESIZER_WIDTH)

  const sidebarWidth = visibility.sidebarCollapsed
    ? Math.max(SHELL_MIN_WIDTHS.sidebar, usable * effective.sidebar)
    : usable * effective.sidebar
  const secondLayer = Math.max(usable - sidebarWidth, 0)
  const secondUsable = Math.max(secondLayer - (visibility.agentOpen ? SHELL_RESIZER_WIDTH : 0), 1)

  return {
    sidebar: { extent: usable, first: sidebarWidth },
    agent: { extent: secondUsable, first: secondUsable * effective.main },
  }
}

/** 比例对应的大致像素宽度（仅用于 a11y 文案与测试断言，布局本身用 flex-grow）。 */
export function pxFromRatio(ratio: number, shellWidth: number): number {
  return Math.round(ratio * resolveShellWidth(shellWidth))
}
