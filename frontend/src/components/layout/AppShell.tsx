import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { Search, X } from 'lucide-react'
import { Outlet, useLocation } from 'react-router-dom'

import { ErrorBoundary } from '@/components/ErrorBoundary'
import { Button } from '@/components/ui/button'
import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { CommandPalette } from '@/components/layout/CommandPalette'
import { PaneResizer } from '@/components/layout/PaneResizer'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'
import { TopNavSlotContext } from '@/components/layout/TopNavSlotContext'
import { WorkspaceArea } from '@/components/layout/WorkspaceArea'
import { SettingsLayout } from '@/components/settings/layout/SettingsLayout'
import { TabStrip } from '@/components/workspace-host/TabStrip'
import { hoistsTabStrip } from '@/lib/chrome/topbar-tabs'
import { noteShellRouteFamily } from '@/lib/chrome/shell-route'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'
import {
  SIDEBAR_DEFAULT_WIDTH,
  resetAgentWidth,
  setAgentOpen,
  setAgentWidth,
  setSidebarCollapsed,
  useChromeLayout,
} from '@/lib/chrome/layout-preferences'
import { useRouteScrollReset } from '@/lib/chrome/scroll-reset'
import { clampToRange } from '@/lib/chrome/separator-geometry'
import {
  SHELL_COLLAPSE_THRESHOLDS,
  SHELL_CENTER_MIN_WIDTH_CSS,
  SHELL_DRAG_FLOORS,
  SHELL_MIN_WIDTHS,
  commandPaletteShortcutLabel,
  fitShellColumns,
  resolveShellWidth,
  shellAgentCenterRatio,
  shellAgentKeyboardMinRatio,
  shellAgentLayerWidth,
  shellAgentRatioBounds,
  shellHandleGeometries,
} from '@/lib/chrome/shell-layout'
import { isSettingsPath, isWorkspacePath } from '@/lib/routes'
import { createServerSnapshotPort } from '@/lib/workspace/server-snapshot-port'
import {
  createWorkspacePersistence,
  type WorkspacePersistence,
  type WorkspacePersistenceStatus,
} from '@/lib/workspace/workspace-persistence'
import { useWindowTitle } from '@/lib/window-title'
import { cn } from '@/lib/utils'

/**
 * 统一应用壳：四入口导航 + 紧凑顶栏 + 中央工作区 + 右侧 Agent。
 *
 * 三个常驻元素：
 * - `Sidebar`（可收成 48px 图标轨、可拖动改宽度）与 `AgentDock` 共用一套外壳，
 *   模块切换只替换中央内容，不重建两侧；
 * - `WorkspaceArea`（内含 `WorkspaceHost`）只挂载一次。不在 `/learning` 时整块
 *   隐藏而不是卸载，所以切导航后标签、分屏与草稿仍在 `workspaceStore` 里；
 * - Agent 面板关闭时不挂载面板内容，因此不会为了“预读状态”发请求；输入草稿在
 *   `AgentDock` 里，关闭/重开不丢。
 *
 * 宽度是 **px 模型**（2026-11-13 布局 P0）：左栏与 Agent 的宽度是用户在
 * `lib/chrome/layout-preferences.ts` 里选定的绝对像素，窗口变宽时多出来的宽度
 * 全部归中央工作区。之前存比例，窗口变宽两侧会自己变胖。
 *
 * 两个入口，各管一件事：
 * - **渲染**：`fitShellColumns` 把存下的 px 夹成这一帧真的画得出来的三栏
 *   （侧栏 48px 图标轨或 ≥160px / 中央 ≥ min(360, 40vw) / Agent ≥ 240px，
 *   两侧 + 中央 + 分隔线 = 外壳宽），并把结果写成 CSS 变量
 *   （`--shell-sidebar-width` / `--shell-agent-width`）。它是纯函数、不写存储，
 *   所以窄窗口只夹渲染，**不改写用户偏好**；窗口再宽回来，用户拖过的 px 恢复。
 * - **存储**：只有用户主动拖动/键盘调整才提交一次。拖动期间直接改 CSS 变量，
 *   不每帧写 React 状态——这是 P0 的流畅性要求，也是「松手才落盘」的语义。
 *
 * 折叠不是比例 0，而是 48px 产品图标轨：四个导航入口、图标、顺序、路由都还在
 * （文字层由 `Sidebar` 的 container query 按 130px 自行隐藏）。折叠/展开不改写
 * 用户存下的展开宽度，展开回到上次的值。
 *
 * 唯一的布局例外：兼容工作台 `/study` 自带一行全宽顶栏（含进度与提交操作），
 * 那里没有位置放顶栏恢复图标，所以 Agent 开关留在右侧窄栏；它仍是同一个面板、
 * 同一份偏好，只是入口位置不同。
 *
 * 内容标签的位置（顶部标签切片）：`/learning` 且工作区**只有一个分区**时，标签条画
 * 进中央顶栏这一行（左端移动导航、中间标签 + 「打开内容」、右端 Agent 恢复入口），
 * 分区卡片里不再画第二条——同一份判定在 `lib/chrome/topbar-tabs.ts`，这里算一次，
 * 结果同时给顶栏插槽与 `WorkspaceArea`，两处不会算出不同结论。分屏 ≥2 个分区时
 * 谓词为假：顶栏不拿标签，每个分区保留自己的标签条与内容边界。
 *
 * 滚动所有权（`.logs/AUDIT_UX_20261112.md` F4）只有一个：中央列
 * `main#main-content`。外壳高度固定（`h-dvh` + `overflow-hidden`），文档不滚动，
 * 左右两侧栏也不随内容滚；页面自己不写 `100dvh` 高度、不开整页 `overflow`。
 * 路由切换只复位中央列的 `scrollTop`（`lib/chrome/scroll-reset.ts`），不碰 `window`。
 */
const NARROW_BREAKPOINT_PX = 768

export function AppShell() {
  const location = useLocation()
  const { pathname } = location
  const layout = useChromeLayout()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [topNavSlot, setTopNavSlot] = useState<HTMLDivElement | null>(null)
  const pendingNavigationFocus = useRef<(() => void) | null>(null)
  const agentToggleRef = useRef<HTMLButtonElement>(null)
  const agentWasOpen = useRef(layout.agentOpen)
  const shellRef = useRef<HTMLDivElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const shellWidth = useShellWidth(shellRef)
  const isNarrow = shellWidth < NARROW_BREAKPOINT_PX
  const wasNarrowRef = useRef<boolean | null>(null)
  const suppressNextAgentCloseFocusRef = useRef(false)

  /**
   * 设置页是**同一个壳的另一种布局**，不是壳外的新页面：
   * - 学习侧栏与右侧 Agent 面板不渲染（导航卸载，不是 CSS 隐藏）；
   * - `main#main-content`、滚动所有权、原生标题、窄屏导航抽屉仍归这里；
   * - 路由注册不变（`/settings` 仍是 `'/'` 的子路由），所以深链与历史行为不变。
   */
  const settingsMode = isSettingsPath(pathname)
  /**
   * 在**渲染期**记下当前布局族。时机是对的而不是凑巧：React 先完成新树的 render，
   * 再进入 commit 的删除阶段，所以被卸载的 `AgentDock` 的清理一定读到本帧的族。
   * 它决定了导航卸载时 Agent 是否继续被跟踪（见 `lib/agent/session-store`）。
   */
  noteShellRouteFamily(settingsMode ? 'settings' : 'workspace', pathname)

  // 路由切换复位中央列（唯一滚动所有者）的位置；文档级滚动不存在，所以不碰 window。
  useRouteScrollReset(mainRef, pathname)
  // 桌面壳的原生标题跟随页面；浏览器里是静默 no-op（见 lib/window-title.ts）。
  useWindowTitle(pathname)

  /** 上一次是不是设置模式：用来只在“刚进入设置”时做一次焦点迁移。 */
  const wasSettings = useRef(settingsMode)
  useEffect(() => {
    if (settingsMode && !wasSettings.current) {
      // 进来时被点中的那个导航项（学习侧栏或 Agent 面板的关闭键）已经不在 DOM 里，
      // 浏览器的焦点落到 body。这里把焦点交给新的主内容，不让键盘用户从页首重新 Tab。
      const active = document.activeElement
      if (!active || active === document.body) mainRef.current?.focus()
    }
    wasSettings.current = settingsMode
  }, [settingsMode])

  function onNavigationClose(restoreFocus: () => void) {
    pendingNavigationFocus.current = restoreFocus
  }

  useLayoutEffect(() => {
    // Router may commit after loaders resolve and replace the workbench trigger.
    const restoreFocus = pendingNavigationFocus.current
    pendingNavigationFocus.current = null
    restoreFocus?.()
  }, [location])

  // 切到窄屏（或窄屏首屏挂载）时自动收起教练面板，避免未触发操作就挡住半边正文。
  useEffect(() => {
    const enteredNarrow = isNarrow && wasNarrowRef.current !== true
    wasNarrowRef.current = isNarrow
    if (enteredNarrow && layout.agentOpen) {
      suppressNextAgentCloseFocusRef.current = true
      setAgentOpen(false)
    }
  }, [isNarrow, layout.agentOpen])

  // 关闭 Agent 后把焦点还给它自己的恢复入口；首次渲染或切窄屏自动收起时不抢焦点。
  useEffect(() => {
    if (agentWasOpen.current && !layout.agentOpen) {
      if (suppressNextAgentCloseFocusRef.current) {
        suppressNextAgentCloseFocusRef.current = false
      } else {
        agentToggleRef.current?.focus()
      }
    }
    agentWasOpen.current = layout.agentOpen
  }, [layout.agentOpen])

  const isStudy = /^\/study(\/|$)/.test(pathname)
  const showsWorkspace = isWorkspacePath(pathname)
  // 标签条是否上移到顶栏：判定的唯一实现在 `lib/chrome/topbar-tabs.ts`。
  // 这里算一次，结果既给顶栏插槽也给 `WorkspaceArea`（它再逐层传给分区）。
  const workspaceState = useWorkspaceState(workspaceStore)
  /**
   * 工作区布局的加载与保存（接线）：`lib/workspace/*` 早已写完的编排在这里被
   * **实例化一次**，生命周期跟着壳走。
   */
  const workspaceSync = useWorkspaceSync()
  const hoistTabs = showsWorkspace && hoistsTabStrip(workspaceState.layout)
  const topbarPane = hoistTabs
    ? (workspaceState.layout.panes[workspaceState.focusedPaneId] ?? null)
    : null
  // Full-width pages own their spacing; /study must not cancel Shell padding with negative margins.
  const isThreadHome = pathname === '/' || pathname === '/threads'
  const isThreadDetail = pathname.startsWith('/threads/')
  const isFullWidthPage =
    isStudy || showsWorkspace || isThreadDetail || pathname.startsWith('/analysis') || pathname.startsWith('/weakness')
  const collapsed = layout.sidebarCollapsed

  // /study 在 Agent 关闭时多一块固定 44px 的恢复入口窄栏（`AgentDock` 的 rail）。
  // 线程入口页 `/` 与 `/threads` 保持极简单主栏，不显示右侧 AgentDock；
  // 线程详情页 `/threads/:threadId` 复用右侧 AgentDock 作为就地 AI 教练。
  const effectiveAgentOpen = isThreadHome ? false : layout.agentOpen

  // 窄屏打开教练抽屉时支持按 Escape 收起（即使焦点未落在面板内部）。
  useEffect(() => {
    if (!isNarrow || !effectiveAgentOpen) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape') return
      if (paletteOpen || document.querySelector('dialog[open]')) return
      event.preventDefault()
      setAgentOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [effectiveAgentOpen, isNarrow, paletteOpen])

  const agentRail = isStudy
  const visibility = {
    sidebarCollapsed: collapsed,
    agentOpen: effectiveAgentOpen,
    sidebarResizable: false,
    agentRail,
  }

  // 渲染路径的唯一夹取入口：左栏只在「展开 220px / 折叠 48px」两档之间切换，
  // 右侧 Agent 保留用户拖出的 px 偏好。
  const fit = fitShellColumns(
    { sidebar: SIDEBAR_DEFAULT_WIDTH, agent: layout.agentWidth },
    shellWidth,
    visibility,
  )
  const agentExtent = shellAgentLayerWidth(fit)
  const agentRatio = shellAgentCenterRatio(fit)
  const agentBounds = shellAgentRatioBounds(fit)
  const agentKeyboardMin = shellAgentKeyboardMinRatio(fit)
  const geometries = shellHandleGeometries(fit)

  /**
   * 拖动中的实时宽度：只写 ref 与 CSS 变量，不 setState、不落盘。
   */
  const dragPreview = useRef<{ px: number } | null>(null)

  function writeAgentCss(px: number) {
    shellRef.current?.style.setProperty('--shell-agent-width', `${Math.round(px * 100) / 100}px`)
  }

  /** 把 CSS 变量复位到这一帧的渲染宽度（取消拖动/结束后没有新提交时用）。 */
  function restoreRenderedWidths() {
    writeAgentCss(fit.widths.agent)
  }

  function onAgentDragPreview(ratio: number) {
    const px = Math.round(clampToRange((1 - ratio) * agentExtent, SHELL_DRAG_FLOORS.agent, fit.bounds.agent.max))
    dragPreview.current = { px }
    writeAgentCss(px)
  }

  /**
   * Agent 松手：低于 200px 收起面板（恢复入口在顶栏/窄栏，不丢）；
   * 200–240px 之间吸附到 240px 最小可用宽度；否则提交拖动宽度。
   */
  function commitAgentDrag() {
    const live = dragPreview.current
    dragPreview.current = null
    if (!live) {
      restoreRenderedWidths()
      return
    }
    if (live.px < SHELL_COLLAPSE_THRESHOLDS.agent) {
      setAgentOpen(false)
      restoreRenderedWidths()
      return
    }
    const width = Math.max(live.px, SHELL_MIN_WIDTHS.agent)
    // 归一化后等于旧偏好时不会重渲染，必须在这里同步 DOM。
    writeAgentCss(width)
    setAgentWidth(width)
  }

  /** 指针取消：丢弃这次拖动，不提交、不落盘。 */
  function cancelDrag() {
    dragPreview.current = null
    restoreRenderedWidths()
  }

  /** 键盘调整 Agent：比例是中央份额，Agent 宽度 = 第二层 - 中央。 */
  function onAgentKeyboardChange(ratio: number) {
    const width = Math.round(
      clampToRange((1 - ratio) * agentExtent, SHELL_MIN_WIDTHS.agent, fit.bounds.agent.max),
    )
    setAgentOpen(true)
    setAgentWidth(width)
  }

  /**
   * 折叠/展开的**唯一入口**：侧栏上的收起/展开按钮与命令面板都走这里。
   */
  function toggleSidebarCollapsed() {
    setSidebarCollapsed(!collapsed)
  }

  /**
   * Agent 折叠入口：拖到阈值以下松手与键盘 `End` 共用。面板关闭后分隔线消失，
   * 恢复入口仍在（顶栏的 `AgentToggle`，`/study` 上是右侧窄栏）。
   */
  function collapseAgent() {
    if (!layout.agentOpen) return
    setAgentOpen(false)
  }

  const narrowAgentWidth = Math.min(360, Math.max(SHELL_MIN_WIDTHS.agent, shellWidth - 48))

  const shellStyle = {
    // 左栏、Agent 的宽度只有这一个来源：`fitShellColumns` 的渲染结果（窄屏打开抽屉时按窄屏视口限制）。
    // /study 的固定底栏也读 `--shell-sidebar-width`，所以拖动期间它会同步移动。
    '--shell-sidebar-width': `${Math.round(fit.widths.sidebar * 100) / 100}px`,
    '--shell-agent-width': `${Math.round((isNarrow && effectiveAgentOpen ? narrowAgentWidth : fit.widths.agent) * 100) / 100}px`,
  } as CSSProperties

  return (
    <div
      ref={shellRef}
      className="app-shell flex h-dvh overflow-hidden bg-[var(--app-bg)] text-[var(--on-surface)] antialiased"
      data-sidebar={collapsed ? 'collapsed' : 'expanded'}
      data-agent={effectiveAgentOpen ? 'open' : 'closed'}
      data-study={isStudy}
      data-settings={settingsMode || undefined}
      data-shell-split="horizontal"
      style={shellStyle}
    >
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      {settingsMode ? (
        <SettingsLayout mainRef={mainRef} />
      ) : (
        <>
          <Sidebar collapsed={collapsed} onToggle={toggleSidebarCollapsed} />
          <div
            className="flex min-w-0 flex-col"
            data-shell-leaf="center"
            // 中央是唯一吃剩余宽度的一栏；两侧是 `flex: 0 0 auto` 的固定 px。
            style={{ flex: '1 1 0', minWidth: SHELL_CENTER_MIN_WIDTH_CSS }}
          >
            <TopNav
              ref={setTopNavSlot}
              onNavigationClose={onNavigationClose}
              tabs={
                topbarPane ? (
                  <TabStrip
                    variant="topbar"
                    paneId={workspaceState.focusedPaneId}
                    pane={topbarPane}
                    store={workspaceStore}
                    focused
                  />
                ) : undefined
              }
              // 开关只有一个：关闭时在顶栏右端，打开时移到面板标题右端；左侧附带全局快速跳转。
              actions={
                <>
                  <Button
                    type="button"
                    variant="ghost"
                    aria-label="快速跳转"
                    title={`快速跳转（${commandPaletteShortcutLabel()}）`}
                    className="h-8 min-h-8 gap-1.5 border border-[var(--border)] bg-[var(--surface)] px-2 text-xs text-[var(--secondary)] hover:border-[var(--border-strong)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
                    onClick={() => setPaletteOpen(true)}
                  >
                    <Search aria-hidden="true" className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">跳转</span>
                    <kbd
                      data-testid="command-palette-shortcut"
                      className="hidden rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-1 text-xs font-normal text-[var(--outline)] sm:inline"
                    >
                      {commandPaletteShortcutLabel()}
                    </kbd>
                  </Button>
                  {isStudy || isThreadHome || effectiveAgentOpen ? null : (
                    <AgentToggle buttonRef={agentToggleRef} />
                  )}
                </>
              }
            />
            <TopNavSlotContext.Provider value={topNavSlot}>
              <main
                id="main-content"
                ref={mainRef}
                tabIndex={-1}
                /* 唯一滚动所有者：`flex-1` 吃掉顶栏之外的高度，`overflow-y-auto` 只在这里滚。 */
                className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
              >
                {isFullWidthPage ? <Outlet /> : <div className="mx-auto w-full max-w-[1360px] px-6 pb-12 pt-7 lg:px-10"><Outlet /></div>}
                {/* `hidden` 属性只负责语义；display 由类决定，避免 display:flex 覆盖 UA 的 [hidden] 规则。 */}
                <div
                  hidden={!showsWorkspace}
                  className={showsWorkspace ? 'flex min-h-0 min-w-0 flex-1 flex-col' : 'hidden'}
                  data-testid="workspace-shell"
                >
                  <WorkspaceArea
                    hoistTabs={hoistTabs}
                    syncStatus={workspaceSync.status}
                    onKeepLocalLayout={workspaceSync.keepLocal}
                    onUseRemoteLayout={workspaceSync.useRemote}
                    onRetrySave={workspaceSync.retry}
                  />
                </div>
              </main>
            </TopNavSlotContext.Provider>
          </div>
          {effectiveAgentOpen ? (
            <PaneResizer
              label="调整 Agent 宽度"
              ratio={agentRatio}
              min={agentBounds.min}
              max={agentBounds.max}
              keyboardMin={agentBounds.min}
              keyboardMax={agentKeyboardMin}
              geometry={geometries.agent}
              onDragPreview={onAgentDragPreview}
              onChange={onAgentKeyboardChange}
              onRelease={commitAgentDrag}
              onCancel={cancelDrag}
              onReset={resetAgentWidth}
              onCollapseToggle={collapseAgent}
              className="hidden md:block"
            />
          ) : null}
          {isNarrow && effectiveAgentOpen && !isThreadHome ? (
            <div
              data-testid="agent-dock-backdrop"
              aria-hidden="true"
              onClick={collapseAgent}
              className="fixed inset-0 z-30 bg-[rgb(20_27_43_/_45%)] backdrop-blur-[1px] md:hidden"
            />
          ) : null}
          {isThreadHome ? null : (
            <ErrorBoundary fallback={(_error, reset) => (
              <aside
                id="agent-dock"
                data-shell-leaf="agent"
                aria-label="Agent"
                hidden={!layout.agentOpen}
                style={{ flex: '0 0 auto', width: 'var(--shell-agent-width)', minWidth: 0, contain: 'layout style' }}
                className={cn(
                  layout.agentOpen
                    ? 'flex flex-col overflow-hidden border-l border-[var(--border)] bg-[var(--panel-bg)] shadow-panel'
                    : 'hidden',
                  'max-md:fixed max-md:inset-y-0 max-md:right-0 max-md:z-40 md:sticky md:top-0 md:h-dvh',
                )}
              >
                <div className="flex h-9 shrink-0 items-center gap-2 border-b border-[var(--border)] bg-[var(--surface)] px-3">
                  <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">知返 Agent</p>
                  <Button
                    variant="ghost"
                    aria-label="关闭 Agent"
                    title="关闭 Agent"
                    className="h-8 min-h-0 w-8 shrink-0 p-0"
                    onClick={() => setAgentOpen(false)}
                  >
                    <X aria-hidden="true" className="h-4 w-4" />
                  </Button>
                </div>
                <div role="status" className="flex min-h-0 flex-1 flex-col items-start gap-3 px-4 py-4 text-sm text-[var(--foreground)]">
                  <p>这块内容暂时无法显示。如果刚才有运行，它仍会继续；重新加载面板后可以恢复跟踪。</p>
                  <Button variant="secondary" onClick={reset}>重新加载这块</Button>
                </div>
              </aside>
            )}>
              <AgentDock rail={isStudy} toggleRef={agentToggleRef} />
            </ErrorBoundary>
          )}
        </>
      )}
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  )
}

/**
 * 工作区布局持久化的接线器（本文件只负责**实例化与生命周期**）。
 *
 * `lib/workspace/workspace-persistence.ts` 持有全部编排语义，这里不重写任何一条：
 * - 挂载时读一次服务端快照：成功就用服务端 revision 当基线，坏快照只重置布局；
 * - store 的结构变化由控制器自己 `subscribe` 后去抖（`DEFAULT_SAVE_DEBOUNCE_MS`），
 *   本文件不画定时器；
 * - 冲突不自动覆盖、失败不清空待保存状态、`unavailable` 静默降级为纯本地——
 *   这三条都在控制器里，这里只把状态转给界面上那一处控件；
 * - 卸载时 `dispose()`：定时器与 store 订阅一起拆掉，不会往已卸载的壳里写状态。
 *
 * `workspaceId` 由后端拥有：没有 id 时传 store 里的占位（`WORKSPACE_DEFAULT_ID`），
 * 已有真实 id 时原样沿用；客户端不自造第二套标识。
 */
type WorkspaceSync = {
  status: WorkspacePersistenceStatus | null
  keepLocal(): void
  useRemote(): void
  retry(): void
}

function useWorkspaceSync(): WorkspaceSync {
  const controllerRef = useRef<WorkspacePersistence | null>(null)
  const [status, setStatus] = useState<WorkspacePersistenceStatus | null>(null)

  useEffect(() => {
    const controller = createWorkspacePersistence({
      port: createServerSnapshotPort({ workspaceId: workspaceStore.getSnapshot().workspaceId }),
      store: workspaceStore,
    })
    controllerRef.current = controller

    const publish = () => setStatus(controller.getStatus())
    const unsubscribe = controller.subscribe(publish)
    publish()
    void controller.start()

    return () => {
      unsubscribe()
      controller.dispose()
      controllerRef.current = null
    }
  }, [])

  return {
    status,
    keepLocal() {
      void controllerRef.current?.keepLocal()
    },
    useRemote() {
      void controllerRef.current?.useRemote()
    },
    retry() {
      void controllerRef.current?.retry()
    },
  }
}

/**
 * 外壳的真实宽度（px）：px 模型不再做比例换算，但首帧 / jsdom 没有真实布局时
 * 仍要有一个确定的除数与夹取跨度。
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
