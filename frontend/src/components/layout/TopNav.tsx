import { useLocation } from 'react-router-dom'

import { MobileNavigation } from '@/components/layout/MobileNavigation'
import { hidesTopNav, pageTitleForPath } from '@/lib/routes'
import { APP_DISPLAY_VERSION } from '@/lib/version'

interface TopNavProps {
  onNavigationClose?: (restoreFocus: () => void) => void
}

export function TopNav({ onNavigationClose }: TopNavProps) {
  const location = useLocation()
  if (hidesTopNav(location.pathname)) return null

  return (
    <header className="sticky top-0 z-10 flex min-h-16 items-center gap-2 border-b border-[var(--border)] bg-[var(--panel-bg)] px-3 md:px-6">
      <MobileNavigation onNavigationClose={onNavigationClose} />
      <div className="min-w-0 flex-1"><p className="truncate text-sm font-semibold">{pageTitleForPath(location.pathname)}</p></div>
      <span className="hidden shrink-0 text-xs text-[var(--secondary)] sm:block">{APP_DISPLAY_VERSION} 本地版</span>
    </header>
  )
}
