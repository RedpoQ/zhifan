import { forwardRef, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { hidesTopNav } from '@/lib/routes'

interface TopNavProps {
  onNavigationClose?: (restoreFocus: () => void) => void
  /** 顶栏右端的壳层动作（Agent 恢复入口）。中央内容自己的操作留在内容里。 */
  actions?: ReactNode
  /**
   * 中央内容槽：当前是工作区的内容标签条（单分区时由 `AppShell` 传入）。
   * 没有它时中间仍然是纯伸缩空间——顶栏不自己决定画什么。
   */
  tabs?: ReactNode
  /** 半屏（760px–1000px）收紧间距，为中央标签条留足宽度。 */
  compact?: boolean
}

/** 普通页使用与画布相连的 48px 顶栏，工作区标签和学习舞台保持紧凑高度。 */
export const TopNav = forwardRef<HTMLDivElement, TopNavProps>(function TopNav(
  { onNavigationClose, actions, tabs, compact = false },
  slotRef,
) {
  const location = useLocation()
  const calm = ['/', '/materials', '/practice', '/notes'].includes(location.pathname) || location.pathname.startsWith('/review/due/')
  if (hidesTopNav(location.pathname)) return null

  return (
    <header
      data-testid="shell-topbar"
      data-compact={compact ? 'true' : undefined}
      className={calm
        ? 'shell-drag shell-titlebar shell-titlebar-inset flex h-12 shrink-0 items-center gap-2 pl-4'
        : compact
          ? 'shell-drag shell-titlebar shell-titlebar-inset-compact flex min-h-11 shrink-0 items-center gap-1 border-b border-[var(--border-soft)] bg-[var(--app-bg)]/85 pl-2 backdrop-blur-sm md:h-9 md:min-h-9 md:pl-3'
          : 'shell-drag shell-titlebar shell-titlebar-inset flex min-h-11 shrink-0 items-center gap-2 border-b border-[var(--border-soft)] bg-[var(--app-bg)]/85 pl-3 backdrop-blur-sm md:h-9 md:min-h-9 md:pl-4'
      }
    >
      <MobileNavigation onNavigationClose={onNavigationClose} />
      {/*
        中央只有两层可能：内容标签条（有），或纯伸缩空间 / 路由页面 portal（没有）。
        两者都不写冗余页名，顶栏也不抢第二行高度。
      */}
      <div
        ref={tabs ? undefined : slotRef}
        className={tabs ? 'flex min-w-0 flex-1 items-center' : 'flex min-w-0 flex-1 items-center'}
        data-testid={tabs ? 'shell-topbar-tabs' : 'shell-topbar-slot'}
      >
        {tabs ?? null}
      </div>
      {actions ? (
        <div className={compact ? 'shell-no-drag flex shrink-0 items-center gap-1' : 'shell-no-drag flex shrink-0 items-center gap-2'}>
          {actions}
        </div>
      ) : null}
    </header>
  )
})
