import { BookMarked } from 'lucide-react'
import { NavLink, useLocation } from 'react-router-dom'

const topNavItems = [
  { to: '/workspace/processing', label: '工作区', disabled: false },
  { to: '/wrong-questions', label: '错题本', disabled: true },
  { to: '/settings', label: '设置', disabled: true },
]

function isActive(target: string, pathname: string) {
  if (target === '/workspace/processing') {
    return pathname.startsWith('/workspace')
  }

  if (target === '/wrong-questions') {
    return pathname.startsWith('/wrong-questions')
  }

  return pathname === target
}

export function TopNav() {
  const location = useLocation()

  return (
    <header className="fixed inset-x-0 top-0 z-30 border-b border-[var(--border)] bg-[rgba(250,249,246,0.94)] backdrop-blur">
      <div className="mx-auto flex h-16 w-full max-w-[1600px] items-center justify-between px-4 lg:px-6 xl:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-[var(--border-strong)] bg-white text-[var(--primary-dark)] shadow-sm">
            <BookMarked className="h-5 w-5" />
          </div>
          <p className="text-lg font-semibold tracking-[0.14em] text-[var(--primary-dark)]">知返</p>
        </div>
        <nav className="flex items-center gap-1 rounded-full border border-[var(--border)] bg-white/88 p-1.5 shadow-sm">
          {topNavItems.map((item) => {
            if (item.disabled) {
              return (
                <span
                  key={item.to}
                  className="cursor-not-allowed rounded-full px-4 py-2 text-sm font-medium text-[var(--muted)] opacity-60"
                >
                  {item.label}
                  <span className="ml-1.5 text-xs">即将开放</span>
                </span>
              )
            }

            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isPending }) =>
                  [
                    'rounded-full px-4 py-2 text-sm font-medium transition-colors',
                    isPending ? 'opacity-70' : '',
                    isActive(item.to, location.pathname)
                      ? 'bg-[var(--primary)] text-white shadow-[0_8px_18px_rgba(15,118,110,0.22)]'
                      : 'text-[var(--secondary)] hover:bg-[var(--surface-soft)]',
                  ].join(' ')
                }
              >
                {item.label}
              </NavLink>
            )
          })}
        </nav>
      </div>
    </header>
  )
}
