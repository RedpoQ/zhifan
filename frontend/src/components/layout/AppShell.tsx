import { Outlet, useLocation } from 'react-router-dom'

import { Sidebar } from '@/components/layout/Sidebar'
import { TopNav } from '@/components/layout/TopNav'

interface AppShellProps {
  onBackToLauncher?: () => void
}

export function AppShell({ onBackToLauncher }: AppShellProps) {
  const location = useLocation()
  const isFullWidthPage =
    location.pathname.startsWith('/analysis') ||
    location.pathname.startsWith('/weakness')

  return (
    <div className="flex min-h-screen flex-row overflow-hidden bg-[var(--app-bg)] text-[var(--on-surface)] antialiased">
      <Sidebar />
      <TopNav onBackToLauncher={onBackToLauncher} />
      <main className="mt-16 flex min-h-0 flex-1 flex-col">
        {isFullWidthPage ? (
          <Outlet />
        ) : (
          <div className="w-full px-4 pb-8 pt-6 lg:px-6 xl:px-8">
            <Outlet />
          </div>
        )}
      </main>
    </div>
  )
}
