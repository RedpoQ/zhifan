import type { MouseEvent } from 'react'
import { Compass, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { isNavItemActive, PRIMARY_NAV, SETTINGS_NAV } from '@/lib/routes'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: (event: MouseEvent<HTMLAnchorElement>) => void
  mobile?: boolean
}

/**
 * 五个一级导航 + 底部设置。
 *
 * 每一项都来自 `lib/routes.ts` 的 manifest：名称、路径、图标同源，组件不再自己
 * 决定“这个分区叫什么”。旧路由（学习地图、阅读、回忆、历史、旧复习队列、
 * 资料中心）通过 manifest 的 `legacyPrefixes` 继续点亮对应导航，而不是再往
 * 一级导航里塞第二个入口。
 */
export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false }: SidebarProps) {
  const { pathname } = useLocation()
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
        {PRIMARY_NAV.map(({ id, label, icon: Icon, to, legacyPrefixes }) => {
          const active = isNavItemActive({ id, label, icon: Icon, to, legacyPrefixes }, pathname)
          return <Link key={id} to={to} onClick={onNavigate} aria-current={active ? 'page' : false} title={collapsed ? label : undefined} className={linkClass(active)} data-nav-id={id}>
            <Icon aria-hidden="true" className="h-5 w-5 shrink-0" /><span className={collapsed ? 'sr-only' : undefined}>{label}</span>
          </Link>
        })}
      </nav>
      <footer className="mt-auto shrink-0 border-t border-[var(--border)] bg-[var(--panel-bg)] px-3 py-3">
        <Link to={SETTINGS_NAV.to} onClick={onNavigate} aria-current={isNavItemActive(SETTINGS_NAV, pathname) ? 'page' : false} title={collapsed ? SETTINGS_NAV.label : undefined} className={linkClass(isNavItemActive(SETTINGS_NAV, pathname))}>
          <SETTINGS_NAV.icon aria-hidden="true" className="h-5 w-5 shrink-0" /><span className={collapsed ? 'sr-only' : undefined}>{SETTINGS_NAV.label}</span>
        </Link>
        <div className="pt-2 text-center text-xs text-[var(--secondary)]">{collapsed ? <span className="break-all" title={`${APP_DISPLAY_VERSION} 本地版`}>{APP_DISPLAY_VERSION}</span> : `${APP_DISPLAY_VERSION} 本地版`}</div>
      </footer>
    </aside>
  )
}
