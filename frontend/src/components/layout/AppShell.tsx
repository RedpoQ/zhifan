import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { PaneResizer } from '@/components/layout/PaneResizer'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'
import { WorkspaceArea } from '@/components/layout/WorkspaceArea'
import {
  getChromeLayout,
  resetAgentRatio,
  resetSidebarRatio,
  setAgentOpen,
  setAgentRatio,
  setSidebarCollapsed,
  setSidebarRatio,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
import { useRouteScrollReset } from '@/lib/chrome/scroll-reset'
import {
  SHELL_AGENT_LEAF,
  SHELL_CENTER_LEAF,
  SHELL_MIN_WIDTHS,
  SHELL_SIDEBAR_LEAF,
  clampShellRatiosToWidth,
  clampToRange,
  mainRatioBounds,
  resolveShellWidth,
  shellHandleGeometries,
  shellLeafShares,
  sidebarMaxRatio,
  sidebarMinRatio,
} from '@/lib/chrome/shell-layout'
import { isWorkspacePath } from '@/lib/routes'
import { useWindowTitle } from '@/lib/window-title'

/**
 * 统一应用壳：四入口导航 + 紧凑顶栏 + 中央工作区 + 右侧 Agent。
 *
 * 三个常驻元素：
 * - `Sidebar`（可收成图标栏、可拖动改比例）与 `AgentDock` 共用一套外壳，模块切换
 *   只替换中央内容，不重建两侧；
 * - `WorkspaceArea`（内含 `WorkspaceHost`）只挂载一次。不在 `/learning` 时整块
 *   隐藏而不是卸载，所以切导航后标签、分屏与草稿仍在 `workspaceStore` 里；
 * - Agent 面板关闭时不挂载面板内容，因此不会为了“预读状态”发请求；输入草稿在
 *   `AgentDock` 里，关闭/重开不丢。
 *
 * 三栏进 split tree（2026-11-09 外壳切片）：外壳根节点是
 * `split(sidebar | split(center | agent))`（见 `lib/chrome/shell-layout.ts`），
 * 三个栏位都是 leaf，位置由**比例**决定（flex-grow，`flex-basis: 0`），宽度受
 * px 区间约束（侧栏 48–864 / 中央 ≥360 / Agent 240–960）。窗口变宽变窄时三栏按
 * 比例跟随，越界时由 `clampShellRatiosToWidth` 写回（`useEffect` 里，不在渲染中）。
 * 折叠就是比例 → 0：节点不销毁，展开回到上次比例。
 *
 * 唯一的布局例外：兼容工作台 `/study` 自带一行全宽顶栏（含进度与提交操作），
 * 那里没有位置放顶栏恢复图标，所以 Agent 开关留在右侧窄栏；它仍是同一个面板、
 * 同一份偏好，只是入口位置不同。
 *
 * 滚动所有权（`.logs/AUDIT_UX_20261112.md` F4）只有一个：中央列
 * `main#main-content`。外壳高度固定（`h-dvh` + `overflow-hidden`），文档不滚动，
 * 左右两侧栏也不随内容滚；页面自己不写 `100dvh` 高度、不开整页 `overflow`。
 * 路由切换只复位中央列的 `scrollTop`（`lib/chrome/scroll-reset.ts`），不碰 `window`。
 */
export function AppShell() {
  const location = useLocation()
  const { pathname } = location
  const layout = useChromeLayout()
  const pendingNavigationFocus = useRef<(() => void) | null>(null)
  const agentToggleRef = useRef<HTMLButtonElement>(null)
  const agentWasOpen = useRef(layout.agentOpen)
  const shellRef = useRef<HTMLDivElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const shellWidth = useShellWidth(shellRef)

  // 路由切换复位中央列（唯一滚动所有者）的位置；文档级滚动不存在，所以不碰 window。
  useRouteScrollReset(mainRef, pathname)
  // 桌面壳的原生标题跟随页面；浏览器里是静默 no-op（见 lib/window-title.ts）。
  useWindowTitle(pathname)

  function onNavigationClose(restoreFocus: () => void) {
    pendingNavigationFocus.current = restoreFocus
  }

  useLayoutEffect(() => {
    // Router may commit after loaders resolve and replace the workbench trigger.
    const restoreFocus = pendingNavigationFocus.current
    pendingNavigationFocus.current = null
    restoreFocus?.()
  }, [location])

  // 关闭 Agent 后把焦点还给它自己的恢复入口；首次渲染不抢焦点。
  useEffect(() => {
    if (agentWasOpen.current && !layout.agentOpen) agentToggleRef.current?.focus()
    agentWasOpen.current = layout.agentOpen
  }, [layout.agentOpen])

  const isStudy = /^\/study(\/|$)/.test(pathname)
  const showsWorkspace = isWorkspacePath(pathname)
  // Full-width pages own their spacing; /study must not cancel Shell padding with negative margins.
  const isFullWidthPage = isStudy || showsWorkspace || pathname.startsWith('/analysis') || pathname.startsWith('/weakness')
  const collapsed = layout.sidebarCollapsed

  // 窗口变窄不会自动改写比例，中央就会被压到最小宽度以下才横向溢出（审计 I5 / H3-H4）。
  // 每次外壳宽度变化都过一遍纯函数；**只有越界才写回**，所以宽窗口下的默认比例
  // 不会产生 localStorage 写入（避免每帧写盘）。折叠不改写用户比例，夹取按展开后
  // 的第二层宽度计算，展开时不会再溢出。
  useEffect(() => {
    const clamped = clampShellRatiosToWidth(
      { sidebar: layout.sidebarRatio, main: layout.agentRatio },
      shellWidth,
      { sidebarCollapsed: collapsed, agentOpen: layout.agentOpen },
    )
    if (!clamped.changed) return
    if (clamped.ratios.sidebar !== layout.sidebarRatio) setSidebarRatio(clamped.ratios.sidebar)
    if (layout.agentOpen && clamped.ratios.main !== layout.agentRatio) setAgentRatio(clamped.ratios.main)
  }, [collapsed, layout.agentOpen, layout.agentRatio, layout.sidebarRatio, shellWidth])

  const shares = shellLeafShares(
    { sidebar: layout.sidebarRatio, main: layout.agentRatio },
    { sidebarCollapsed: collapsed, agentOpen: layout.agentOpen },
  )
  const sidebarShare = shares[SHELL_SIDEBAR_LEAF] ?? 0
  const centerShare = shares[SHELL_CENTER_LEAF] ?? 1
  const agentShare = shares[SHELL_AGENT_LEAF] ?? 0

  const sidebarMin = sidebarMinRatio(shellWidth)
  const sidebarMax = sidebarMaxRatio(shellWidth, layout.agentOpen)
  const agentBounds = mainRatioBounds(shellWidth, collapsed ? 0 : layout.sidebarRatio, true)
  // Agent 最窄时的中央比例：拖到它并松手 = 折叠（比例 → 1）。
  const agentCollapseRatio = Math.max(agentBounds.max, agentBounds.min)
  // 两条分隔线各自的拖动跨度：第二层只覆盖侧栏右边那一段，不能拿整壳宽度除。
  const geometries = shellHandleGeometries(
    shellWidth,
    { sidebar: layout.sidebarRatio, main: layout.agentRatio },
    { sidebarCollapsed: collapsed, agentOpen: layout.agentOpen },
  )

  // 折叠不改写用户比例：拖到最窄再松手时，把上一次“真的展开”的比例留着，
  // 这样展开/重开回到的是上次的比例，而不是贴边的最小值。
  const lastSidebarRatio = useRef(layout.sidebarRatio)
  const lastAgentRatio = useRef(layout.agentRatio)

  /** 拖动中只改比例；拖到最窄仍然可以拖回来，松手时才决定是否折叠。 */
  function onSidebarRatioChange(next: number) {
    const clamped = clampToRange(next, sidebarMin, sidebarMax)
    if (clamped > sidebarMin + 0.005) lastSidebarRatio.current = clamped
    setSidebarCollapsed(false)
    setSidebarRatio(clamped)
  }

  /**
   * 折叠/展开的**唯一入口**：指针拖到最小松手、键盘 `End`、侧栏上的收起/展开
   * 按钮都走这里。折叠不改写用户比例（展开时回到上次的值），所以“拖到最小再
   * 松手”和“按 End”看到的不是两套状态机。
   */
  function toggleSidebarCollapsed() {
    const current = getChromeLayout()
    if (current.sidebarCollapsed) {
      setSidebarCollapsed(false)
      return
    }
    if (current.sidebarRatio > sidebarMin + 0.005) lastSidebarRatio.current = current.sidebarRatio
    // 折叠 = 比例 → 0；存下的比例回到上次真的展开时的值。
    setSidebarCollapsed(true)
    setSidebarRatio(lastSidebarRatio.current)
  }

  function onSidebarRelease() {
    if (getChromeLayout().sidebarRatio > sidebarMin + 0.005) return
    toggleSidebarCollapsed()
  }

  /** 中央比例变大 = Agent 变窄；比例来自拖动，界线由三栏最小宽度决定。 */
  function onAgentRatioChange(next: number) {
    const clamped = clampToRange(next, agentBounds.min, agentCollapseRatio)
    if (clamped < agentCollapseRatio - 0.005) lastAgentRatio.current = clamped
    setAgentOpen(true)
    setAgentRatio(clamped)
  }

  /**
   * Agent 面板的折叠入口：拖到最小松手与键盘 `End` 共用。面板关闭时分隔线不
   * 存在，所以这里只有「折叠」一个方向；展开由 `AgentToggle` 负责。
   */
  function collapseAgent() {
    if (!getChromeLayout().agentOpen) return
    setAgentOpen(false)
    setAgentRatio(lastAgentRatio.current)
  }

  function onAgentRelease() {
    if (getChromeLayout().agentRatio < agentCollapseRatio - 0.005) return
    collapseAgent()
  }

  const shellStyle = {
    // 兼容 /study 的固定底栏：比例按整壳宽度折算（分隔线 7px 未计入，误差 < 2px），
    // 下界是图标栏本身，避免折叠或极窄窗口时底栏压到导航下面。
    '--shell-sidebar-width': collapsed
      ? `${SHELL_MIN_WIDTHS.sidebar}px`
      : `max(${SHELL_MIN_WIDTHS.sidebar}px, calc(${layout.sidebarRatio} * 100%))`,
  } as CSSProperties

  return (
    <div
      ref={shellRef}
      className="app-shell flex h-dvh overflow-hidden bg-[var(--app-bg)] text-[var(--on-surface)] antialiased"
      data-sidebar={collapsed ? 'collapsed' : 'expanded'}
      data-agent={layout.agentOpen ? 'open' : 'closed'}
      data-study={isStudy}
      data-shell-split="horizontal"
      style={shellStyle}
    >
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      <Sidebar collapsed={collapsed} grow={sidebarShare} onToggle={toggleSidebarCollapsed} />
      {/* 根分隔线常驻：折叠成图标栏后仍然可以把它拖回来（比例 0 → 恢复）。 */}
      <PaneResizer
        label="调整导航宽度"
        ratio={collapsed ? 0 : layout.sidebarRatio}
        min={sidebarMin}
        max={sidebarMax}
        geometry={geometries.sidebar}
        onChange={onSidebarRatioChange}
        onRelease={onSidebarRelease}
        onReset={resetSidebarRatio}
        onCollapseToggle={toggleSidebarCollapsed}
        className="hidden md:block"
      />
      <div
        className="flex min-w-0 flex-col"
        data-shell-leaf="center"
        style={{ flexGrow: centerShare, flexBasis: 0, minWidth: 'min(22.5rem, 40vw)' }}
      >
        <TopNav
          onNavigationClose={onNavigationClose}
          // 开关只有一个：关闭时在顶栏右端，打开时移到面板标题右端。
          actions={isStudy || layout.agentOpen ? undefined : <AgentToggle buttonRef={agentToggleRef} />}
        />
        {isStudy && (
          <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 md:hidden">
            <MobileNavigation onNavigationClose={onNavigationClose} />
            <span className="flex-1 text-sm font-semibold">兼容工作台</span>
          </div>
        )}
        <main
          id="main-content"
          ref={mainRef}
          tabIndex={-1}
          /* 唯一滚动所有者：`flex-1` 吃掉顶栏之外的高度，`overflow-y-auto` 只在这里滚。 */
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
        >
          {isFullWidthPage ? <Outlet /> : <div className="w-full px-4 pb-8 pt-4 lg:px-6 xl:px-8"><Outlet /></div>}
          {/* `hidden` 属性只负责语义；display 由类决定，避免 display:flex 覆盖 UA 的 [hidden] 规则。 */}
          <div
            hidden={!showsWorkspace}
            className={showsWorkspace ? 'flex min-h-0 min-w-0 flex-1 flex-col' : 'hidden'}
            data-testid="workspace-shell"
          >
            <WorkspaceArea />
          </div>
        </main>
      </div>
      {layout.agentOpen ? (
        <PaneResizer
          label="调整 Agent 宽度"
          invert
          ratio={layout.agentRatio}
          min={agentBounds.min}
          max={agentCollapseRatio}
          geometry={geometries.agent}
          onChange={onAgentRatioChange}
          onRelease={onAgentRelease}
          onReset={resetAgentRatio}
          onCollapseToggle={collapseAgent}
          className="hidden md:block"
        />
      ) : null}
      <AgentDock grow={agentShare} rail={isStudy} toggleRef={agentToggleRef} />
    </div>
  )
}

/**
 * 外壳的真实宽度（px）：比例 → 像素只有这一个入口。
 * 首帧 / jsdom 没有真实布局时回落到窗口宽度，再回落到参考宽度。
 */
function useShellWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(() => resolveShellWidth(null, typeof window === 'undefined' ? null : window.innerWidth))

  useEffect(() => {
    const element = ref.current
    const measured = () => setWidth(resolveShellWidth(element?.clientWidth ?? null, window.innerWidth))
    measured()

    // 外壳宽度会跟着窗口变，ResizeObserver 覆盖它；`resize` 监听保留给测不到
    // clientWidth 的环境（jsdom / 首帧），两者都只喂同一个 measured()。
    const observer =
      element && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measured) : null
    if (element && observer) observer.observe(element)
    window.addEventListener('resize', measured)

    return () => {
      observer?.disconnect()
      window.removeEventListener('resize', measured)
    }
  }, [ref])

  return width
}
