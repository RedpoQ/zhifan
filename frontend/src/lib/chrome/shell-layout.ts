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
 *
 * 比例的**上下界都是 px 区间**：最小宽度（48 / 360 / 240）与 px 上限
 * （侧栏 864 / Agent 960，见 {@link SHELL_MAX_WIDTHS}）都换算成比例后参与钳制；
 * 窗口变窄时先压缩侧栏/Agent，中央始终保留 360px。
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
 * 它们不是 px 上限（旧的 260 / 480）；px 区间的端点见 {@link SHELL_MAX_WIDTHS} 与
 * {@link sidebarRatioBounds}。这两个比例只防手改存储值或极端窗口下把某一栏拖成整屏。
 * 侧栏 60% 已经超过屏宽一半，中央 95% ≈ Agent 折到最窄。
 */
export const SHELL_RATIO_LIMITS = {
  sidebar: { min: 0.03, max: 0.6 },
  main: { min: 0.1, max: 0.95 },
} as const

/**
 * 三栏的 px 上限。
 *
 * 之前只有最小宽度，没有上限：窗口越宽，一栏就能按比例一直变宽（审计 I5
 * 「只按比例、没有 px 上限保护」）。上限与最小值一样是 px 区间的端点，真正的
 * 上界还要和「给另外两栏留最小值」取更严的那个（见 {@link sidebarRatioBounds}、
 * {@link mainRatioBounds}），所以窄窗口由后两者决定，宽窗口才轮到这两个常量。
 *
 * 取值来源：
 * - 侧栏 864px = 60%（{@link SHELL_RATIO_LIMITS.sidebar.max}）× 1440（参考宽）：
 *   参考宽以内仍由比例界约束，超过参考宽后不再跟着窗口继续长；
 * - Agent 960px = 2×360（中央最小宽）+ 240（Agent 最小宽）：再宽就会挤掉两个
 *   最小中央栏，面板会比它要并排阅读的正文还宽。
 */
export const SHELL_MAX_WIDTHS = {
  sidebar: SHELL_REFERENCE_WIDTH * SHELL_RATIO_LIMITS.sidebar.max,
  agent: SHELL_MIN_WIDTHS.center * 2 + SHELL_MIN_WIDTHS.agent,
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

/**
 * 可用宽度：flex 先给可见分隔线 7px，再按比例分给三栏。
 * 所有 px 区间都以它为除数（和 `shellLeafShares` 的分配一致）。
 */
export function shellUsableWidth(shellWidth?: number | null, agentOpen = false): number {
  const resizers = SHELL_RESIZER_WIDTH * (agentOpen ? 2 : 1)
  return Math.max(resolveShellWidth(shellWidth) - resizers, 1)
}

export type RatioInterval = { min: number; max: number }

/**
 * 侧栏比例的 px 区间（换算回比例）：
 * - 下界 = 48px 图标栏（与 3% 比例安全界取更严的那个）；
 * - 上界 = min(864px, 可用宽 - 中央最小 - 打开时的 Agent 最小)，
 *   再与比例安全界取交集，保证存下来的值既有物理上限也拖得出来。
 */
export function sidebarRatioBounds(
  shellWidth: number | null | undefined,
  agentOpen: boolean,
): RatioInterval {
  const usable = shellUsableWidth(shellWidth, agentOpen)
  const reserved = SHELL_MIN_WIDTHS.center + (agentOpen ? SHELL_MIN_WIDTHS.agent : 0)
  const maxPx = Math.min(
    SHELL_MAX_WIDTHS.sidebar,
    Math.max(SHELL_MIN_WIDTHS.sidebar, usable - reserved),
  )
  const min = clampToRange(
    SHELL_MIN_WIDTHS.sidebar / usable,
    SHELL_RATIO_LIMITS.sidebar.min,
    SHELL_RATIO_LIMITS.sidebar.max,
  )
  const max = clampToRange(maxPx / usable, min, SHELL_RATIO_LIMITS.sidebar.max)
  return { min, max }
}

/** 侧栏宽度的比例下界：图标栏本身（48px）就是最小可读宽度。 */
export function sidebarMinRatio(shellWidth: number): number {
  return sidebarRatioBounds(shellWidth, false).min
}

/**
 * 侧栏比例上界：给中央（以及打开时的 Agent）留下最小可读宽度，并封顶在
 * {@link SHELL_MAX_WIDTHS.sidebar}。不再随窗口无限变宽。
 */
export function sidebarMaxRatio(shellWidth: number, agentOpen: boolean): number {
  return sidebarRatioBounds(shellWidth, agentOpen).max
}

/**
 * 中央比例的上下界：
 * - 下界 = max(360px 中央 / 第二层, 1 - 960px Agent 上限 / 第二层)，
 *   即中央不小于 360px，同时 Agent 不超过它的 px 上限；
 * - 上界 = 1 - 240px Agent 最小 / 第二层（Agent 打开时），否则 1。
 *
 * `second` 用**第二层真实可用宽度**（整壳 - 分隔线 - 侧栏），不再是按整壳近似，
 * 这样 px 区间的端点在 1024 这类窄窗口上也是准确的。
 */
export function mainRatioBounds(
  shellWidth: number | null | undefined,
  sidebarRatio: number,
  agentOpen: boolean,
): RatioInterval {
  const usable = shellUsableWidth(shellWidth, agentOpen)
  const sidebarBounds = sidebarRatioBounds(shellWidth, agentOpen)
  const sidebarPx = usable * clampToRange(sidebarRatio, sidebarBounds.min, sidebarBounds.max)
  const second = Math.max(usable - sidebarPx, 1)

  const centerFloor = SHELL_MIN_WIDTHS.center / second
  const agentCapFloor = agentOpen ? 1 - SHELL_MAX_WIDTHS.agent / second : 0
  const agentFloorCeiling = agentOpen ? 1 - SHELL_MIN_WIDTHS.agent / second : 1
  const max = clampToRange(Math.max(agentFloorCeiling, centerFloor), 0, 1)
  const min = clampToRange(Math.max(centerFloor, agentCapFloor), 0, max)
  return { min, max }
}

export type ShellRatioClamp = {
  ratios: ShellRatios
  /** 只有越界才为 true：调用方据此决定是否写回（宽窗口下默认比例不会产生写回）。 */
  changed: boolean
}

/**
 * 把存下来的比例夹到当前窗口的**像素区间**里，返回是否发生了越界。
 *
 * 这是「窗口尺寸变化时重算」的唯一入口（{@link AppShell 的 resize effect}）：
 * - 侧栏：48px ≤ 宽 ≤ min(864px, 给中央/Agent 留出最小值)；
 * - Agent：240px ≤ 宽 ≤ 960px（Agent 打开时）；
 * - 中央：永远 ≥ 360px。
 *
 * 折叠不是永久状态（展开会回到存下的比例），所以这里不区分 `sidebarCollapsed`，
 * 按展开后的第二层宽度夹取，避免在折叠时把比例改成展开就溢出的值。
 * Agent 关闭时主比例不参与渲染，保留用户值；重新打开时同一条路径会再夹一次。
 */
export function clampShellRatiosToWidth(
  ratios: ShellRatios,
  shellWidth: number | null | undefined,
  visibility: ShellVisibility,
): ShellRatioClamp {
  const sidebarBounds = sidebarRatioBounds(shellWidth, visibility.agentOpen)
  const sidebar = clampToRange(ratios.sidebar, sidebarBounds.min, sidebarBounds.max)

  let main = ratios.main
  if (visibility.agentOpen) {
    const bounds = mainRatioBounds(shellWidth, sidebar, true)
    main = clampToRange(ratios.main, bounds.min, bounds.max)
  }

  return {
    ratios: { sidebar, main },
    changed: sidebar !== ratios.sidebar || main !== ratios.main,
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
