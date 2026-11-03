import type { MouseEvent } from 'react'
import { BookOpenText, Compass, History, Library, PanelLeftClose, PanelLeftOpen, Settings } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { isDocumentHistoryPath, isHomePath, isLearningMapPath, isSettingsPath } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: (event: MouseEvent<HTMLAnchorElement>) => void
  mobile?: boolean
}

export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false }: SidebarProps) {
  const { pathname } = useLocation()
  const documentId = useCurrentDocumentId()
  const analysisTo = documentId ? `/analysis/${documentId}` : '/analysis'
  const items = [
    { label: '资料中心', icon: Library, to: '/', active: isHomePath(pathname) },
    { label: '学习地图', icon: BookOpenText, to: analysisTo, active: isLearningMapPath(pathname) },
    ...(documentId ? [{ label: '本资料学习历史', icon: History, to: `/history/${documentId}`, active: isDocumentHistoryPath(pathname) }] : []),
  ]
  const linkClass = (active: boolean) => cn('shell-nav-link flex min-h-11 items-center gap-3 rounded-xl px-3 py-3 text-sm transition-colors', collapsed && 'justify-center', active ? 'bg-[var(--accent)] font-semibold text-[var(--primary)]' : 'text-[var(--secondary)] hover:bg-[var(--state-hover)]')

  return (
    <aside className={cn('shell-sidebar flex shrink-0 flex-col overflow-y-auto border-r border-[var(--border)] bg-[var(--panel-bg)]', mobile ? 'min-h-0 w-full flex-1' : cn('sticky top-0 hidden h-dvh md:flex', collapsed ? 'w-20' : 'w-60'))} aria-label="应用导航">
      <div className={cn('flex shrink-0 items-center gap-2 p-3', collapsed && 'flex-col')}>
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <Compass aria-hidden="true" className="h-7 w-7 shrink-0 text-[var(--primary)]" />
          {collapsed ? <span className="sr-only">知返</span> : <div className="min-w-0"><p className="font-bold">知返</p><p className="truncate text-xs text-[var(--secondary)]" title="个人主动学习工作台">个人主动学习工作台</p></div>}
        </div>
        {onToggle && <Button variant="ghost" onClick={onToggle} aria-label={collapsed ? '展开侧栏' : '收起侧栏'} title={collapsed ? '展开侧栏' : '收起侧栏'} aria-expanded={!collapsed} aria-controls="desktop-navigation" className="h-10 w-10 shrink-0 p-0">
          {collapsed ? <PanelLeftOpen aria-hidden="true" className="h-5 w-5" /> : <PanelLeftClose aria-hidden="true" className="h-5 w-5" />}
        </Button>}
      </div>
      <nav id={mobile ? 'mobile-navigation' : 'desktop-navigation'} aria-label={mobile ? '窄屏主导航' : '主导航'} className="flex min-h-14 flex-col gap-1 overflow-y-auto px-3 pb-3">
        {items.map(({ label, icon: Icon, to, active }) => <Link key={label} to={to} onClick={onNavigate} aria-current={active ? 'page' : false} title={collapsed ? label : undefined} className={linkClass(active)}>
          <Icon aria-hidden="true" className="h-5 w-5 shrink-0" /><span className={collapsed ? 'sr-only' : undefined}>{label}</span>
        </Link>)}
      </nav>
      <footer className="mt-auto shrink-0 border-t border-[var(--border)] bg-[var(--panel-bg)] px-3 py-3">
        <Link to="/settings" onClick={onNavigate} aria-current={isSettingsPath(pathname) ? 'page' : false} title={collapsed ? '设置' : undefined} className={linkClass(isSettingsPath(pathname))}>
          <Settings aria-hidden="true" className="h-5 w-5 shrink-0" /><span className={collapsed ? 'sr-only' : undefined}>设置</span>
        </Link>
        <div className="pt-2 text-center text-xs text-[var(--secondary)]">{collapsed ? <span className="break-all" title={`${APP_DISPLAY_VERSION} 本地版`}>{APP_DISPLAY_VERSION}</span> : `${APP_DISPLAY_VERSION} 本地版`}</div>
      </footer>
    </aside>
  )
}
