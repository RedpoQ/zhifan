import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { AgentDock } from '@/components/layout/AgentDock'
import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'
import { WorkspaceArea } from '@/components/layout/WorkspaceArea'
import { isWorkspacePath } from '@/lib/routes'

/**
 * 统一应用壳：五导航 + 顶部上下文 + 中央工作区 + 右侧 Agent。
 *
 * 两个常驻元素：
 * - `WorkspaceArea`（内含 `WorkspaceHost`）只挂载一次。不在 `/learning` 时整块
 *   隐藏而不是卸载，所以切导航后标签、分屏与草稿仍在 `workspaceStore` 里；
 * - `AgentDock` 的抽屉关闭时不挂载面板，不产生模型请求。
 */
export function AppShell() {
  const location = useLocation()
  const { pathname } = location
  const [collapsed, setCollapsed] = useState(false)
  const pendingNavigationFocus = useRef<(() => void) | null>(null)
  function onNavigationClose(restoreFocus: () => void) {
    pendingNavigationFocus.current = restoreFocus
  }
  useLayoutEffect(() => {
    // Router may commit after loaders resolve and replace the workbench trigger.
    const restoreFocus = pendingNavigationFocus.current
    pendingNavigationFocus.current = null
    restoreFocus?.()
  }, [location])
  const isStudy = /^\/study(\/|$)/.test(pathname)
  const showsWorkspace = isWorkspacePath(pathname)
  // Full-width pages own their spacing; /study must not cancel Shell padding with negative margins.
  const isFullWidthPage = isStudy || showsWorkspace || pathname.startsWith('/analysis') || pathname.startsWith('/weakness')

  return (
    <div className="app-shell flex min-h-screen bg-[var(--app-bg)] text-[var(--on-surface)] antialiased" data-sidebar={collapsed ? 'collapsed' : 'expanded'} data-study={isStudy} style={{ '--shell-sidebar-width': collapsed ? '5rem' : '15rem' } as CSSProperties}>
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      <Sidebar collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
      <div className="min-w-0 flex-1">
        <TopNav onNavigationClose={onNavigationClose} />
        {isStudy && <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 md:hidden"><MobileNavigation onNavigationClose={onNavigationClose} /><span className="flex-1 text-sm font-semibold">兼容工作台</span></div>}
        <main id="main-content" tabIndex={-1} className="flex min-h-0 min-w-0 flex-col">
          {isFullWidthPage ? <Outlet /> : <div className="w-full px-4 pb-8 pt-6 lg:px-6 xl:px-8"><Outlet /></div>}
          {/* `hidden` 属性只负责语义；display 由类决定，避免 display:flex 覆盖 UA 的 [hidden] 规则。 */}
          <div
            hidden={!showsWorkspace}
            className={showsWorkspace ? 'flex min-h-[calc(100dvh-4rem)] min-w-0 flex-1 flex-col' : 'hidden'}
            data-testid="workspace-shell"
          >
            <WorkspaceArea />
          </div>
        </main>
      </div>
      <AgentDock />
    </div>
  )
}
