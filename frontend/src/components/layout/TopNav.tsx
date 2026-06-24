import { Search } from 'lucide-react'
import { useLocation } from 'react-router-dom'

interface TopNavProps {
  onBackToLauncher?: () => void
}

export function TopNav({ onBackToLauncher }: TopNavProps) {
  const location = useLocation()

  if (location.pathname === '/study' || location.pathname.startsWith('/study/')) {
    return null
  }

  return (
    <header className="fixed inset-x-0 top-0 z-10 flex h-16 items-center justify-between border-b border-[var(--border-default)] bg-[var(--surface)] px-8 md:ml-60">
      <div className="max-w-2xl flex-1">
        <div className="flex w-full max-w-md items-center gap-2 rounded-full border border-[var(--border-default)] bg-[var(--surface-container)] px-4 py-2 transition-colors hover:border-[var(--outline-variant)]">
          <Search className="h-4 w-4 text-[var(--secondary)]" />
          <input
            type="text"
            placeholder="搜索当前资料"
            className="w-full border-none bg-transparent p-0 text-sm text-[var(--on-surface)] outline-none placeholder:text-[var(--secondary)]"
          />
        </div>
      </div>

      <div className="flex items-center gap-4 text-[var(--on-surface-variant)]">
        {onBackToLauncher && (
          <button
            onClick={onBackToLauncher}
            className="rounded-xl border border-[var(--border-default)] px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--surface-container)]"
          >
            返回启动器
          </button>
        )}
        <div className="text-xs font-medium text-[var(--secondary)]">P1 本地版</div>
      </div>
    </header>
  )
}
