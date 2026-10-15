import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { Button } from '@/components/ui/button'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface TopNavProps {
  onBackToLauncher?: () => void
  onNavigationClose?: (restoreFocus: () => void) => void
}

function getPageLabel(pathname: string) {
  if (pathname === '/') return '资料中心'
  if (pathname.startsWith('/analysis')) return '学习地图'
  if (pathname.startsWith('/read/')) return '阅读'
  if (pathname.startsWith('/recall/')) return '主动回忆'
  if (pathname.startsWith('/history/')) return '本资料学习历史'
  if (pathname.startsWith('/weakness')) return '旧复习队列'
  if (pathname.startsWith('/settings')) return '设置'
  return '知返'
}

export function TopNav({ onBackToLauncher, onNavigationClose }: TopNavProps) {
  const location = useLocation()
  if (location.pathname === '/study' || location.pathname.startsWith('/study/')) return null

  return (
    <header className="sticky top-0 z-10 flex min-h-16 items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 md:px-6">
      <MobileNavigation onNavigationClose={onNavigationClose} />
      <div className="min-w-0 flex-1"><p className="truncate text-sm font-semibold">{getPageLabel(location.pathname)}</p></div>
      {onBackToLauncher && <Button variant="secondary" onClick={onBackToLauncher} className="shrink-0 px-3 text-xs">返回启动器</Button>}
      <span className="hidden shrink-0 text-xs text-[var(--secondary)] sm:block">{APP_DISPLAY_VERSION} 本地版</span>
    </header>
  )
}
