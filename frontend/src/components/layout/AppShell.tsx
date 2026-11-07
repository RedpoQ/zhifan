import { useEffect, useLayoutEffect, useRef, type CSSProperties } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { AgentDock } from '@/components/layout/AgentDock'
import { AgentToggle } from '@/components/layout/AgentToggle'
import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { PaneResizer } from '@/components/layout/PaneResizer'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'
import { WorkspaceArea } from '@/components/layout/WorkspaceArea'
import {
  resetSidebarWidth,
  setSidebarWidth,
  toggleSidebar,
  useChromeLayout,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
} from '@/lib/chrome/layout-preferences'
import { isWorkspacePath } from '@/lib/routes'

/**
 * 统一应用壳：四入口导航 + 紧凑顶栏 + 中央工作区 + 右侧 Agent。
 *
 * 三个常驻元素：
 * - `Sidebar`（可收成图标栏、可拖动改宽）与 `AgentDock` 共用一套外壳，模块切换
 *   只替换中央内容，不重建两侧；
 * - `WorkspaceArea`（内含 `WorkspaceHost`）只挂载一次。不在 `/learning` 时整块
 *   隐藏而不是卸载，所以切导航后标签、分屏与草稿仍在 `workspaceStore` 里；
 * - Agent 面板关闭时不挂载面板内容，因此不会为了“预读状态”发请求；输入草稿在
 *   `AgentDock` 里，关闭/重开不丢。
 *
 * 布局偏好（左右栏宽度、开合）来自 `lib/chrome/layout-preferences.ts`，与内容
 * 状态分开存放。两个侧栏是 `flex-shrink:1` 的固定宽度项，中央列带最小可读宽度
 * （`min(24rem, 40vw)`）：窗口不够时先压缩栏位，不裁正文，也不产生外壳横向溢出。
 *
 * 唯一的布局例外：兼容工作台 `/study` 自带一行全宽顶栏（含进度与提交操作），
 * 那里没有位置放顶栏恢复图标，所以 Agent 开关留在右侧窄栏；它仍是同一个面板、
 * 同一份偏好，只是入口位置不同。
 */
export function AppShell() {
  const location = useLocation()
  const { pathname } = location
  const layout = useChromeLayout()
  const pendingNavigationFocus = useRef<(() => void) | null>(null)
  const agentToggleRef = useRef<HTMLButtonElement>(null)
  const agentWasOpen = useRef(layout.agentOpen)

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

  const sidebarWidth = collapsed ? '4rem' : `${layout.sidebarWidth}px`
  const shellStyle = {
    '--shell-sidebar-width': sidebarWidth,
    '--shell-agent-width': `${layout.agentWidth}px`,
    '--shell-topbar-height': '2.25rem',
  } as CSSProperties

  return (
    <div
      className="app-shell flex min-h-screen bg-[var(--app-bg)] text-[var(--on-surface)] antialiased"
      data-sidebar={collapsed ? 'collapsed' : 'expanded'}
      data-agent={layout.agentOpen ? 'open' : 'closed'}
      data-study={isStudy}
      style={shellStyle}
    >
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      <Sidebar collapsed={collapsed} onToggle={toggleSidebar} />
      {collapsed ? null : (
        <PaneResizer
          label="调整侧栏宽度"
          value={layout.sidebarWidth}
          min={SIDEBAR_MIN_WIDTH}
          max={SIDEBAR_MAX_WIDTH}
          onChange={setSidebarWidth}
          onReset={resetSidebarWidth}
          className="sticky top-0 hidden h-dvh md:block"
        />
      )}
      <div className="flex min-w-0 flex-1 flex-col" style={{ minWidth: 'min(24rem, 40vw)' }}>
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
        <main id="main-content" tabIndex={-1} className="flex min-h-0 min-w-0 flex-col">
          {isFullWidthPage ? <Outlet /> : <div className="w-full px-4 pb-8 pt-4 lg:px-6 xl:px-8"><Outlet /></div>}
          {/* `hidden` 属性只负责语义；display 由类决定，避免 display:flex 覆盖 UA 的 [hidden] 规则。 */}
          <div
            hidden={!showsWorkspace}
            className={showsWorkspace ? 'flex min-h-[calc(100dvh-var(--shell-topbar-height))] min-w-0 flex-1 flex-col' : 'hidden'}
            data-testid="workspace-shell"
          >
            <WorkspaceArea />
          </div>
        </main>
      </div>
      <AgentDock rail={isStudy} toggleRef={agentToggleRef} />
    </div>
  )
}
