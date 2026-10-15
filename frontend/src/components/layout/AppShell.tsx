import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Outlet, useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'
import { Button } from '@/components/ui/button'

interface AppShellProps {
  onBackToLauncher?: () => void
}

export function AppShell({ onBackToLauncher }: AppShellProps) {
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
  // Full-width pages own their spacing; /study must not cancel Shell padding with negative margins.
  const isFullWidthPage = isStudy || pathname.startsWith('/analysis') || pathname.startsWith('/weakness')

  return (
    <div className="app-shell flex min-h-screen bg-[var(--app-bg)] text-[var(--on-surface)] antialiased" data-sidebar={collapsed ? 'collapsed' : 'expanded'} data-study={isStudy} style={{ '--shell-sidebar-width': collapsed ? '5rem' : '15rem' } as CSSProperties}>
      <a href="#main-content" className="shell-skip-link">跳到主要内容</a>
      <Sidebar collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
      <div className="min-w-0 flex-1">
        <TopNav onBackToLauncher={onBackToLauncher} onNavigationClose={onNavigationClose} />
        {isStudy && <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 py-1 md:hidden"><MobileNavigation onNavigationClose={onNavigationClose} /><span className="flex-1 text-sm font-semibold">兼容工作台</span>{onBackToLauncher && <Button variant="secondary" onClick={onBackToLauncher} className="text-xs">返回启动器</Button>}</div>}
        <main id="main-content" tabIndex={-1} className="flex min-h-0 min-w-0 flex-col">
          {isFullWidthPage ? <Outlet /> : <div className="w-full px-4 pb-8 pt-6 lg:px-6 xl:px-8"><Outlet /></div>}
        </main>
      </div>
    </div>
  )
}
