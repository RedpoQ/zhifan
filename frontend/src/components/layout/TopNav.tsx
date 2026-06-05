import { NavLink, useLocation } from 'react-router-dom'

const topNavItems = [
  { to: '/workspace/processing', label: '工作区' },
  { to: '/wrong-questions', label: '错题本' },
  { to: '/settings', label: '设置' },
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
    <header className="sticky top-0 z-20 border-b border-[var(--border)] bg-[rgba(250,249,246,0.92)] backdrop-blur">
      <div className="mx-auto flex h-16 w-full max-w-[1600px] items-center justify-between px-6 lg:px-8">
        <div>
          <p className="text-lg font-semibold tracking-[0.18em] text-[var(--primary-dark)]">
            知返
          </p>
          <p className="text-xs text-[var(--muted)]">Local Knowledge Studio v0.1-alpha</p>
        </div>
        <nav className="flex items-center gap-2 rounded-full border border-[var(--border)] bg-white/80 p-1">
          {topNavItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isPending }) =>
                [
                  'rounded-full px-4 py-2 text-sm transition-colors',
                  isPending ? 'opacity-70' : '',
                  isActive(item.to, location.pathname)
                    ? 'bg-[var(--primary)] text-white'
                    : 'text-[var(--secondary)] hover:bg-[var(--surface-muted)]',
                ].join(' ')
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
      </div>
    </header>
  )
}
