import { useEffect, type MouseEvent } from 'react'
import { CircleDashed, PanelLeft } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'

import { BrandLogo } from '@/components/ui/BrandLogo'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { useActiveNavId } from '@/lib/chrome/nav-selection'
import { publishRecentThreads, useRecentThreadsForPalette, useReviewCount } from '@/lib/chrome/palette-recent-cache'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import { listStudyThreads, subscribeStudyThreadsChanged } from '@/lib/clients/study-threads'
import { PRIMARY_NAV, SETTINGS_NAV, studyThreadPath } from '@/lib/routes'
import { cn } from '@/lib/utils'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface SidebarProps {
  collapsed?: boolean
  onToggle?: () => void
  onNavigate?: (event?: MouseEvent<HTMLAnchorElement>) => void
  mobile?: boolean
  pending?: boolean
}

function RecentStudy({ onNavigate }: Pick<SidebarProps, 'onNavigate'>) {
  const threads = useRecentThreadsForPalette()
  const { pathname } = useLocation()
  const home = pathname === '/'
  useEffect(() => {
    // 首页读取后同时供应侧栏和命令面板，直接打开深链时才需要自行读取。
    if (home) return
    let cancelled = false
    function refresh() {
      void listStudyThreads({ limit: 20 }).then(({ threads }) => {
        if (!cancelled) publishRecentThreads(threads)
      }).catch(() => {
        if (!cancelled) publishRecentThreads([])
      })
    }
    refresh()
    const unsubscribe = subscribeStudyThreadsChanged(refresh)
    return () => { cancelled = true; unsubscribe() }
  }, [home])
  if (!threads.length) return null
  return (
    <section aria-label="最近在学" className="mt-5 min-h-0 overflow-y-auto px-3">
      <h2 className="px-3 pb-2 text-xs font-medium text-[var(--muted)]">最近在学</h2>
      {threads.slice(0, 3).map((thread) => {
        const threadPath = studyThreadPath(thread.id)
        const isCurrent = pathname === threadPath
        return (
          <Link
            key={thread.id}
            to={threadPath}
            aria-current={isCurrent ? 'page' : undefined}
            onClick={(event) => {
              if (event.detail > 0) event.currentTarget.blur()
              onNavigate?.(event)
            }}
            title={thread.title}
            className={cn(
              'flex min-h-9 items-center gap-2 rounded-control px-3 text-detail transition-colors focus:outline-none focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
              isCurrent
                ? 'bg-[var(--panel-bg)] font-medium text-[var(--ink)] shadow-sm ring-1 ring-[var(--border-soft)]'
                : 'bg-transparent text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]',
            )}
          >
            {thread.due ? (
              <span aria-label="待复习" className="mx-1 size-1.5 shrink-0 rounded-full bg-[var(--review-dot,var(--warning-text))]" />
            ) : (
              <Icon icon={CircleDashed} label="学习中" className="size-2.5 text-[var(--muted)]" iconClassName="size-2.5" />
            )}
            <span className="truncate">{thread.title}</span>
          </Link>
        )
      })}
    </section>
  )
}

export function Sidebar({ collapsed = false, onToggle, onNavigate, mobile = false, pending = false }: SidebarProps) {
  const { pathname } = useLocation()
  const activeId = useActiveNavId(pathname)
  const isThreadRoute = pathname === '/threads' || pathname.startsWith('/threads/')
  const primaryActiveId = isThreadRoute ? null : activeId
  const count = useReviewCount()
  const rail = collapsed && !mobile
  const itemClass = cn(
    'shell-nav-link flex min-h-9 items-center rounded-control text-sm text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus:outline-none focus-visible:outline-2 focus-visible:outline-[var(--ring)]',
    rail ? 'mx-auto h-9 w-9 justify-center px-0' : 'gap-3 px-3',
  )
  return (
    <aside
      className={cn(
        'shell-sidebar @container flex flex-col overflow-x-hidden border-r border-[var(--border-soft)] bg-[var(--desk-sidebar,var(--surface))]',
        mobile ? 'min-h-0 w-full flex-1' : 'hidden md:flex',
      )}
      style={mobile ? undefined : { flex: '0 0 auto', width: 'var(--shell-sidebar-width)', contain: 'layout style' }}
      data-shell-leaf="sidebar" aria-label="应用导航"
    >
      <div className={cn(!mobile && 'shell-drag', 'flex h-[60px] shrink-0 items-center', rail ? 'justify-center' : 'justify-between pl-5 pr-4')}>
        {!rail && <div className="flex items-center gap-2">
          <BrandLogo size="sm" /><p className="text-sm font-semibold">知返</p>
        </div>}
        {onToggle && (
          <Button variant="ghost" onClick={onToggle} aria-label={rail ? '展开侧栏' : '收起侧栏'}
            title={`${rail ? '展开侧栏' : '收起侧栏'}（${formatPlatformShortcut('B')}）`}
            aria-expanded={!rail} aria-controls="desktop-navigation"
            className="size-8 min-h-0 p-0 text-[var(--secondary)]">
            <Icon icon={PanelLeft} />
          </Button>
        )}
      </div>
      <nav id={mobile ? 'mobile-navigation' : 'desktop-navigation'} aria-label={mobile ? '窄屏主导航' : '主导航'}
        className={cn('flex shrink-0 flex-col gap-1', !rail && 'px-3')}>
        {PRIMARY_NAV.map((item) => {
          const active = primaryActiveId === item.id
          return (
            <Link key={item.id} to={item.to} replace={item.to === pathname}
              onClick={(event) => {
                if (event.detail > 0) event.currentTarget.blur()
                onNavigate?.(event)
              }}
              aria-current={active ? 'page' : false} aria-label={item.label} title={item.label} data-nav-id={item.id}
              className={cn(
                itemClass,
                active
                  ? 'bg-[var(--panel-bg)] hover:bg-[var(--panel-bg)] font-semibold text-[var(--ink)] shadow-sm ring-1 ring-[var(--border-soft)]'
                  : 'bg-transparent',
              )}>
              <Icon icon={item.icon} className={cn('size-5', active && 'text-[var(--primary)]')} />
              {!rail && <span className="truncate">{item.label}</span>}
              {item.id === 'threads' && !rail && !pending && count !== null && count > 0 && (
                <span data-testid="sidebar-due-count" className="ml-auto text-xs font-semibold tabular-nums text-[var(--warning-text)]">{count}</span>
              )}
            </Link>
          )
        })}
      </nav>
      {pending && !rail && (
        <p data-testid="sidebar-pending-hint" className="px-6 py-4 text-xs text-[var(--muted)]">
          本地服务启动中，导入与新建暂不可用。
        </p>
      )}
      {!rail && !pending && <RecentStudy onNavigate={onNavigate} />}
      <footer className={cn('mt-auto shrink-0 py-4', !rail && 'px-3')}>
        <Link
          to={SETTINGS_NAV.to}
          onClick={(event) => {
            if (event.detail > 0) event.currentTarget.blur()
            onNavigate?.(event)
          }}
          aria-label={SETTINGS_NAV.label}
          title={SETTINGS_NAV.label}
          aria-current={pathname.startsWith('/settings') ? 'page' : undefined}
          className={cn(
            itemClass,
            pathname.startsWith('/settings')
              ? 'bg-[var(--panel-bg)] font-semibold text-[var(--ink)]'
              : 'bg-transparent',
          )}
          data-nav-id={SETTINGS_NAV.id}
        >
          <Icon icon={SETTINGS_NAV.icon} className="size-5" />
          {!rail && <>
            <span className="min-w-0 flex-1 truncate text-detail">{SETTINGS_NAV.label}</span>
            <kbd aria-hidden="true" className="text-xs font-normal text-[var(--muted)]">{formatPlatformShortcut(',')}</kbd>
          </>}
        </Link>
        <span className="sr-only">{APP_DISPLAY_VERSION} 本地版</span>
      </footer>
    </aside>
  )
}
