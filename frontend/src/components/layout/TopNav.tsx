import { useLocation } from 'react-router-dom'

import { APP_DISPLAY_VERSION } from '@/lib/version'

interface TopNavProps {
  onBackToLauncher?: () => void
}

function getPageLabel(pathname: string) {
  if (pathname === '/') return '资料中心'
  if (pathname.startsWith('/analysis')) return '学习地图'
  if (pathname.startsWith('/weakness')) return '复习队列'
  if (pathname.startsWith('/settings')) return '设置'
  return '知返'
}

export function TopNav({ onBackToLauncher }: TopNavProps) {
  const location = useLocation()

  if (location.pathname === '/study' || location.pathname.startsWith('/study/')) {
    return null
  }

  return (
    <header className="fixed inset-x-0 top-0 z-10 flex h-16 items-center justify-between border-b border-[var(--border-default)] bg-[var(--surface)] px-8 md:ml-60">
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium text-[var(--on-surface)]">
          {getPageLabel(location.pathname)}
        </p>
      </div>

      <div className="flex items-center gap-4 text-[var(--on-surface-variant)]">
        {onBackToLauncher && (
          <button
            type="button"
            onClick={onBackToLauncher}
            className="rounded-xl border border-[var(--border-default)] px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--surface-container)]"
          >
            返回启动器
          </button>
        )}
        <div className="text-xs font-medium text-[var(--secondary)]">
          {APP_DISPLAY_VERSION} 本地版
        </div>
      </div>
    </header>
  )
}
