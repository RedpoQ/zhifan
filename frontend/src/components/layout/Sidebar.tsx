import { BookOpenText, Compass, History, LayoutDashboard, Library, PanelLeftClose, PanelLeftOpen, Repeat, Settings } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { getCurrentLearningUnit } from '@/lib/document-session'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: () => void
  mobile?: boolean
}

export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false }: SidebarProps) {
  const { pathname } = useLocation()
  const documentId = useCurrentDocumentId()
  const analysisTo = documentId ? `/analysis/${documentId}` : '/analysis'
  const studyTo = documentId
    ? getCurrentLearningUnit(documentId) ? `/study/${documentId}` : analysisTo
    : '/'
  const items = [
    { label: '资料中心', icon: Library, to: '/', active: pathname === '/' },
    { label: '学习地图', icon: BookOpenText, to: analysisTo, active: /^\/(analysis|read|recall)(\/|$)/.test(pathname) },
    { label: '兼容工作台', icon: LayoutDashboard, to: studyTo, active: /^\/study(\/|$)/.test(pathname) },
    ...(documentId ? [{ label: '本资料记录', icon: History, to: `/history/${documentId}`, active: pathname.startsWith('/history/') }] : []),
    { label: documentId ? '本资料旧复习' : '旧复习队列', icon: Repeat, to: documentId ? `/weakness/document/${documentId}` : '/weakness', active: pathname.startsWith('/weakness') },
    { label: '设置', icon: Settings, to: '/settings', active: pathname.startsWith('/settings') },
  ]

  return (
    <aside className={cn('shell-sidebar flex shrink-0 flex-col overflow-y-auto border-r border-[var(--border)] bg-[var(--panel-bg)]', mobile ? 'min-h-0 w-full flex-1' : cn('sticky top-0 hidden h-dvh md:flex', collapsed ? 'w-20' : 'w-60'))} aria-label="应用导航">
      <div className={cn('flex items-center gap-3 p-4', collapsed && 'justify-center')}>
        <Compass aria-hidden="true" className="h-7 w-7 shrink-0 text-[var(--primary)]" />
        {!collapsed && <div><p className="font-bold">知返</p><p className="text-xs text-[var(--secondary)]">个人主动学习工作台</p></div>}
      </div>
      {onToggle && <Button variant="ghost" onClick={onToggle} aria-label={collapsed ? '展开侧栏' : '收起侧栏'} aria-expanded={!collapsed} aria-controls="desktop-navigation" className="mx-3 mb-3">
        {collapsed ? <PanelLeftOpen aria-hidden="true" className="h-5 w-5" /> : <><PanelLeftClose aria-hidden="true" className="mr-2 h-5 w-5" />收起侧栏</>}
      </Button>}
      <nav id={mobile ? 'mobile-navigation' : 'desktop-navigation'} aria-label={mobile ? '窄屏主导航' : '主导航'} className="flex flex-col gap-1 px-3">
        {items.map(({ label, icon: Icon, to, active }) => <Link key={label} to={to} onClick={onNavigate} aria-current={active ? 'page' : false} title={collapsed ? label : undefined} className={cn('shell-nav-link flex min-h-11 items-center gap-3 rounded-xl px-3 py-3 text-sm transition-colors', collapsed && 'justify-center', active ? 'bg-[var(--accent)] font-semibold text-[var(--primary)]' : 'text-[var(--secondary)] hover:bg-[var(--state-hover)]')}>
          <Icon aria-hidden="true" className="h-5 w-5 shrink-0" /><span className={collapsed ? 'sr-only' : undefined}>{label}</span>
        </Link>)}
      </nav>
      {!collapsed && <p className="px-6 pt-4 text-xs text-[var(--secondary)]">旧复习仅保留既有队列，不代表全局复习或掌握状态。</p>}
      <div className="mt-auto p-4 text-center text-xs text-[var(--secondary)]">{collapsed ? <span title={`${APP_DISPLAY_VERSION} 本地版`}>{APP_DISPLAY_VERSION}</span> : `${APP_DISPLAY_VERSION} 本地版`}</div>
    </aside>
  )
}
