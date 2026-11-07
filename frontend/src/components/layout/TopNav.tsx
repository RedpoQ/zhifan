import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { hidesTopNav, pageTitleForPath } from '@/lib/routes'

interface TopNavProps {
  onNavigationClose?: (restoreFocus: () => void) => void
  /** 顶栏右端的壳层动作（Agent 恢复入口）。中央内容自己的操作留在内容里。 */
  actions?: ReactNode
}

/**
 * 内容顶栏：**一层**，紧凑档高度（36px 级）。
 *
 * 只保留“当前内容是什么”和壳层动作。版本号、预览/验收工具、常驻说明条都不在
 * 这里：版本号在侧栏底部低频区（`Sidebar` 的 footer），开发工具不进产品界面。
 * 高度与左右窗格顶部对齐（`AgentDock` 标题行同为 36px）。
 */
export function TopNav({ onNavigationClose, actions }: TopNavProps) {
  const location = useLocation()
  if (hidesTopNav(location.pathname)) return null

  return (
    <header
      data-testid="shell-topbar"
      className="sticky top-0 z-10 flex min-h-11 shrink-0 items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-2 md:h-9 md:min-h-9 md:px-4"
    >
      <MobileNavigation onNavigationClose={onNavigationClose} />
      <div className="min-w-0 flex-1">
        <p data-testid="shell-topbar-title" className="truncate text-sm font-semibold leading-none">{pageTitleForPath(location.pathname)}</p>
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-1">{actions}</div> : null}
    </header>
  )
}
