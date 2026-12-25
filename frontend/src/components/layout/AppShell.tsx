import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { Search, X } from 'lucide-react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'

import { ErrorBoundary } from '@/components/ErrorBoundary'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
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
import { bindEntryReadScope, unbindEntryReadScope } from '@/lib/clients/thread-read-seed'
import { DEFAULT_SHELL_THREAD_LIMIT, getStudyThreadBootstrap, getStudyThreadEntryExtras } from '@/lib/clients/study-threads'
import { hoistsTabStrip } from '@/lib/chrome/topbar-tabs'
import { noteShellRouteFamily } from '@/lib/chrome/shell-route'
import { studyThreadIdFromPath } from '@/lib/routes'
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
  SHELL_AUTO_COLLAPSE_SIDEBAR_PX,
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
  registerActiveWorkspacePersistence,
  type WorkspacePersistence,
  type WorkspacePersistenceStatus,
} from '@/lib/workspace/workspace-persistence'
import { useWindowTitle } from '@/lib/window-title'
import { cn } from '@/lib/utils'

/**
 * 统一应用壳：主学习入口 + 紧凑顶栏 + 中央工作区 + 右侧教练面板。
 *
 * 三个常驻元素：
 * - `Sidebar`（可收成 48px 图标轨，768–959px 半屏自动收折）与 `AgentDock` 共用一套外壳，
 *   模块切换只替换中央内容，不重建两侧；
 * - `WorkspaceArea`（内含 `WorkspaceHost`）只挂载一次；
 * - Agent 面板关闭时不挂载面板内容，输入草稿保存在 `AgentDock` / session-store 中。
 */
const NARROW_BREAKPOINT_PX = 768
const THREE_COLUMN_AUTO_COLLAPSE_PX = 1280

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
}

export function AppShell() {
  const location = useLocation()
  const navigate = useNavigate()
  const { pathname } = location
  const layout = useChromeLayout()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [topNavSlot, setTopNavSlot] = useState<HTMLDivElement | null>(null)
  const [sidebarOverride, setSidebarOverride] = useState<'none' | 'half-screen' | 'three-column'>('none')
  const pendingNavigationFocus = useRef<(() => void) | null>(null)
  const agentToggleRef = useRef<HTMLButtonElement>(null)
  const agentWasOpen = useRef(layout.agentOpen)
  const shellRef = useRef<HTMLDivElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const shellWidth = useShellWidth(shellRef, (nextWidth) => {
    const nextHalfScreen =
      nextWidth >= NARROW_BREAKPOINT_PX && nextWidth < SHELL_AUTO_COLLAPSE_SIDEBAR_PX
    const nextThreeColumnRange =
      nextWidth >= SHELL_AUTO_COLLAPSE_SIDEBAR_PX && nextWidth <= THREE_COLUMN_AUTO_COLLAPSE_PX
    if (!nextHalfScreen && !nextThreeColumnRange) {
      setSidebarOverride('none')
    }
  })
  const windowFocused = useWindowFocused()
  const isNarrow = shellWidth < NARROW_BREAKPOINT_PX
  const isHalfScreen = !isNarrow && shellWidth < SHELL_AUTO_COLLAPSE_SIDEBAR_PX
  const wasNarrowRef = useRef<boolean | null>(null)
  const suppressNextAgentCloseFocusRef = useRef(false)

  const settingsMode = isSettingsPath(pathname)
  noteShellRouteFamily(settingsMode ? 'settings' : 'workspace', pathname)

  /**
   * Declare this navigation's thread before any reader can ask for its data (#1226).
   *
   * The declaring happens here, in the shell, rather than on the thread page:
   * the sidebar's thread list and the workspace snapshot are read by the shell
   * itself, and a lazily loaded page binds only after its chunk arrives - by
   * then those reads are already in flight. The shell renders on every
   * navigation, so binding here is what makes the current navigation, not the
   * page chunk's timing, decide which projection a reader waits on.
   *
   * It runs during render on purpose: child effects run before the shell's own
   * effects, so an effect here would still lose the race it exists to remove.
   */
  const routeThreadId = studyThreadIdFromPath(pathname)
  if (routeThreadId) {
    bindEntryReadScope({
      threadId: routeThreadId,
      deferUntilPaint: true,
      threadLimit: DEFAULT_SHELL_THREAD_LIMIT,
      ensureExtras: () =>
        getStudyThreadEntryExtras(routeThreadId, { threadLimit: DEFAULT_SHELL_THREAD_LIMIT }),
    })
  }

  // Releasing belongs to an effect: it only has to run before the next page's
  // readers ask, and the binding itself already replaced one thread with another.
  useEffect(() => {
    if (!routeThreadId) {
      unbindEntryReadScope()
      return
    }
    // Start the page's single-flight read while its route chunk loads.
    void getStudyThreadBootstrap(routeThreadId).catch(() => {})
  }, [routeThreadId])

  useRouteScrollReset(mainRef, pathname)
  useWindowTitle(pathname)

  const wasSettings = useRef(settingsMode)
  useEffect(() => {
    if (settingsMode && !wasSettings.current) {
      const active = document.activeElement
      if (!active || active === document.body) mainRef.current?.focus()
    }
    wasSettings.current = settingsMode
  }, [settingsMode])

  function onNavigationClose(restoreFocus: () => void) {
    pendingNavigationFocus.current = restoreFocus
  }

  useLayoutEffect(() => {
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
  const workspaceState = useWorkspaceState(workspaceStore)
  const workspaceSync = useWorkspaceSync()
  const hoistTabs = showsWorkspace && hoistsTabStrip(workspaceState.layout)
  const topbarPane = hoistTabs
    ? (workspaceState.layout.panes[workspaceState.focusedPaneId] ?? null)
    : null
  const isThreadDetail = pathname.startsWith('/threads/')
  const collection = ['/', '/materials', '/practice', '/notes'].includes(pathname)
  const isFullWidthPage =
    isStudy || showsWorkspace || isThreadDetail || pathname.startsWith('/analysis') || pathname.startsWith('/weakness')
  const agentOpen = !settingsMode && layout.agentOpen
  const [prevAgentOpen, setPrevAgentOpen] = useState(agentOpen)
  if (prevAgentOpen !== agentOpen) {
    setPrevAgentOpen(agentOpen)
    if (!agentOpen && sidebarOverride === 'three-column') {
      setSidebarOverride('none')
    }
  }
  const isThreeColumnCompact =
    !isNarrow && !isHalfScreen && agentOpen && shellWidth <= THREE_COLUMN_AUTO_COLLAPSE_PX
  const activeAutoCollapseMode = isHalfScreen
    ? 'half-screen'
    : isThreeColumnCompact
      ? 'three-column'
      : null
  const collapsed =
    layout.sidebarCollapsed ||
    (activeAutoCollapseMode !== null && sidebarOverride !== activeAutoCollapseMode)

  /**
   * 折叠/展开的唯一入口：侧栏按钮、命令面板与 ⌘B/Ctrl+B 共用。
   * 半屏或 1280px 三栏紧凑态下仅切换本次覆盖态，不改写用户已保存的偏好。
   */
  function toggleSidebarCollapsed() {
    if (activeAutoCollapseMode !== null) {
      if (collapsed) {
        setSidebarOverride(activeAutoCollapseMode)
        if (layout.sidebarCollapsed) setSidebarCollapsed(false)
      } else {
        setSidebarOverride('none')
      }
      return
    }
    setSidebarCollapsed(!layout.sidebarCollapsed)
  }

  // 桌面高频快捷键：⌘B/Ctrl+B 侧栏、⌘\/Ctrl+\ 教练、⌘,/Ctrl+, 设置、Esc 逐层关闭。
  useEffect(() => {
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.isComposing) return

      const hasModalOpen =
        paletteOpen || Boolean(document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]'))

      if (event.key === 'Escape') {
        if (event.defaultPrevented || hasModalOpen) return
        if (isNarrow && agentOpen) {
          event.preventDefault()
          setAgentOpen(false)
        }
        return
      }

      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return
      if (hasModalOpen) return

      const lowerKey = event.key.toLowerCase()

      if (lowerKey === 'b') {
        if (settingsMode || isEditableElement(event.target)) return
        event.preventDefault()
        if (activeAutoCollapseMode !== null) {
          if (collapsed) {
            setSidebarOverride(activeAutoCollapseMode)
            if (layout.sidebarCollapsed) setSidebarCollapsed(false)
          } else {
            setSidebarOverride('none')
          }
        } else {
          setSidebarCollapsed(!layout.sidebarCollapsed)
        }
        return
      }

      if (event.key === '\\' || event.code === 'Backslash') {
        if (settingsMode) return
        event.preventDefault()
        setAgentOpen(!layout.agentOpen)
        return
      }

      if (event.key === ',' || event.code === 'Comma') {
        event.preventDefault()
        if (!settingsMode) {
          navigate('/settings')
        }
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [
    activeAutoCollapseMode,
    collapsed,
    agentOpen,
    isNarrow,
    layout.agentOpen,
    layout.sidebarCollapsed,
    navigate,
    paletteOpen,
    settingsMode,
  ])

  const agentRail = isStudy
  const visibility = {
    sidebarCollapsed: collapsed,
    agentOpen,
    sidebarResizable: false,
    agentRail,
  }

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

  const dragPreview = useRef<{ px: number } | null>(null)

  function writeAgentCss(px: number) {
    shellRef.current?.style.setProperty('--shell-agent-width', `${Math.round(px * 100) / 100}px`)
  }

  function restoreRenderedWidths() {
    writeAgentCss(fit.widths.agent)
  }

  function onAgentDragPreview(ratio: number) {
    const px = Math.round(clampToRange((1 - ratio) * agentExtent, SHELL_DRAG_FLOORS.agent, fit.bounds.agent.max))
    dragPreview.current = { px }
    writeAgentCss(px)
  }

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
    writeAgentCss(width)
    setAgentWidth(width)
  }

  function cancelDrag() {
    dragPreview.current = null
    restoreRenderedWidths()
  }

  function onAgentKeyboardChange(ratio: number) {
    const width = Math.round(
      clampToRange((1 - ratio) * agentExtent, SHELL_MIN_WIDTHS.agent, fit.bounds.agent.max),
    )
    setAgentOpen(true)
    setAgentWidth(width)
  }

  function collapseAgent() {
    if (!layout.agentOpen) return
    setAgentOpen(false)
  }

  const narrowAgentWidth = Math.min(360, Math.max(SHELL_MIN_WIDTHS.agent, shellWidth - 48))

  const shellStyle = {
    '--shell-sidebar-width': `${Math.round(fit.widths.sidebar * 100) / 100}px`,
    '--shell-agent-width': `${Math.round((isNarrow && agentOpen ? narrowAgentWidth : fit.widths.agent) * 100) / 100}px`,
  } as CSSProperties

  return (
    <div
      ref={shellRef}
      className="app-shell flex h-dvh overflow-hidden bg-[var(--desk-canvas,var(--app-bg))] text-[var(--on-surface)] antialiased"
      data-sidebar={collapsed ? 'collapsed' : 'expanded'}
      data-agent={agentOpen ? 'open' : 'closed'}
      data-study={isStudy}
      data-settings={settingsMode || undefined}
      data-half-screen={isHalfScreen ? 'true' : undefined}
      data-window-focused={windowFocused ? 'true' : 'false'}
      data-shell-split="horizontal"
      style={shellStyle}
    >
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      {settingsMode ? (
        <SettingsLayout mainRef={mainRef} />
      ) : (
        <>
          {!isNarrow && <Sidebar collapsed={collapsed} onToggle={toggleSidebarCollapsed} />}
          <div
            className="flex min-w-0 flex-col"
            data-shell-leaf="center"
            style={{ flex: '1 1 0', minWidth: SHELL_CENTER_MIN_WIDTH_CSS }}
          >
            <TopNav
              ref={setTopNavSlot}
              onNavigationClose={onNavigationClose}
              compact={isHalfScreen || isThreeColumnCompact}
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
              actions={
                <>
                  <Button
                    type="button"
                    variant="ghost"
                    aria-label="快速跳转"
                    title={`快速跳转（${commandPaletteShortcutLabel()}）`}
                    className="h-8 min-h-8 gap-2 px-2 text-xs font-normal text-[var(--secondary)]"
                    onClick={() => setPaletteOpen(true)}
                  >
                    <Icon icon={Search} className="size-4" iconClassName="size-4" />
                    <kbd
                      data-testid="command-palette-shortcut"
                      className="hidden text-xs font-normal text-[var(--secondary)] sm:inline"
                    >
                      {commandPaletteShortcutLabel()}
                    </kbd>
                  </Button>
                  {isStudy || agentOpen ? null : (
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
                className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
              >
                {isFullWidthPage ? <Outlet /> : <div className={collection
                  ? 'mx-auto w-full max-w-[800px] px-5 pt-3 pb-16 md:px-8'
                  : 'mx-auto w-full max-w-[1360px] px-6 pb-12 pt-8 lg:px-10'}><Outlet /></div>}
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
          {agentOpen ? (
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
          {isNarrow && agentOpen ? (
            <div
              data-testid="agent-dock-backdrop"
              aria-hidden="true"
              onClick={collapseAgent}
              className="fixed inset-0 z-30 bg-[var(--on-surface)]/35 md:hidden"
            />
          ) : null}
          <ErrorBoundary fallback={(_error, reset) => (
            <aside
              id="agent-dock"
              data-shell-leaf="agent"
              aria-label="Agent"
              hidden={!agentOpen}
              style={{ flex: '0 0 auto', width: 'var(--shell-agent-width)', minWidth: 0, contain: 'layout style' }}
              className={cn(
                agentOpen
                  ? 'flex flex-col overflow-hidden border-l border-[var(--border)] bg-[var(--panel-bg)] shadow-panel'
                  : 'hidden',
                'max-md:fixed max-md:inset-y-0 max-md:right-0 max-md:z-40 md:sticky md:top-0 md:h-dvh',
              )}
            >
              <div className="shell-titlebar shell-titlebar-inset flex h-9 shrink-0 items-center gap-2 border-b border-[var(--border)] bg-[var(--surface)] pl-3">
                <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--ink)]">知返 Agent</p>
                <Button
                  variant="ghost"
                  aria-label="关闭 Agent"
                  title="关闭 Agent"
                  className="h-8 min-h-0 w-8 shrink-0 p-0"
                  onClick={() => setAgentOpen(false)}
                >
                  <Icon icon={X} />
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
        </>
      )}
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </div>
  )
}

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
    const unregisterActive = registerActiveWorkspacePersistence(controller)

    let started = false
    const publish = () => setStatus(controller.getStatus())
    const unsubscribe = controller.subscribe(publish)
    publish()
    void controller.start().then(() => {
      started = true
    })

    const flushOnLeave = () => {
      if (started) void controller.flush()
    }
    const flushOnHide = () => {
      if (started && document.visibilityState === 'hidden') {
        void controller.flush()
      }
    }
    window.addEventListener('pagehide', flushOnLeave)
    document.addEventListener('visibilitychange', flushOnHide)

    return () => {
      window.removeEventListener('pagehide', flushOnLeave)
      document.removeEventListener('visibilitychange', flushOnHide)
      unsubscribe()
      unregisterActive()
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

function useWindowFocused(): boolean {
  const [focused, setFocused] = useState(() => {
    if (typeof document === 'undefined') return true
    return typeof document.hasFocus === 'function' ? document.hasFocus() : true
  })

  useEffect(() => {
    function onFocus() {
      setFocused(true)
    }
    function onBlur() {
      setFocused(false)
    }
    function onVisibilityChange() {
      if (document.visibilityState === 'hidden') {
        setFocused(false)
      } else if (typeof document.hasFocus === 'function') {
        setFocused(document.hasFocus())
      }
    }

    window.addEventListener('focus', onFocus)
    window.addEventListener('blur', onBlur)
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('blur', onBlur)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [])

  return focused
}

function useShellWidth(
  ref: RefObject<HTMLDivElement | null>,
  onWidthChange?: (width: number) => void,
): number {
  const [width, setWidth] = useState(() => resolveShellWidth(null, typeof window === 'undefined' ? null : window.innerWidth))
  const onWidthChangeRef = useRef(onWidthChange)

  useEffect(() => {
    onWidthChangeRef.current = onWidthChange
  }, [onWidthChange])

  useEffect(() => {
    const element = ref.current
    const measured = () => {
      const next = resolveShellWidth(element?.clientWidth ?? null, window.innerWidth)
      setWidth(next)
      onWidthChangeRef.current?.(next)
    }
    measured()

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
